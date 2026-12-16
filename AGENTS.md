# AGENTS.md — Document Manager

Project instructions for AI agents and contributors working in this repository.

## Standing rule: version every change and push it

At the end of **every** user request in this repository:

1. **Bump the version** (Semantic Versioning, `MAJOR.MINOR.PATCH`):
   - `PATCH` — bug fixes, small UI/text tweaks, docs or tooling changes.
   - `MINOR` — new features or endpoints, backwards compatible.
   - `MAJOR` — breaking changes: rebrands, data/schema or API incompatibilities.
2. **Update every place the version appears** (they must match):
   - `backend/config.py` → `VERSION` (single source of truth; shown in the UI
     badge and in `GET /api/health`).
   - `Dockerfile` → `ARG APP_VERSION=<version>`.
   - `docker-compose.yml` → `image: document-manager:${APP_VERSION:-<version>}`.
3. **Add a `CHANGELOG.md` entry** under the new version with the date and a
   short `Added` / `Changed` / `Fixed` summary.
4. **Commit** the change together with the version bump, with a message that
   describes why the change was made.
5. **Tag and push**: create annotated tag `v<version>` and push both the branch
   and the tag to `origin` (`master`):

   ```bash
   git tag -a v<version> -m "Document Manager <version>"
   git push origin master
   git push origin v<version>
   ```

Do not leave a request committed but unpushed, or pushed without its version
bump and tag.

## Running the app

- Bundled local MongoDB (default): `docker compose up --build` starts the
  `mongo` service with the rest of the stack and the app connects to
  `mongodb://mongo:27017/cse` when `MONGO_URI` is not set. Stop everything with
  `docker compose down`.
- Cloud database: copy `.env.example` to `.env`, set `MONGO_URI` to the Atlas
  connection string (keep the `/cse` database name in the path), then
  `docker compose up --build` → http://localhost:5000. Percent-encode special
  characters in the password (`@` → `%40`) and quote the value, or an unquoted
  `&` in the query string breaks shell sourcing of `.env`.
- Optional default admin: `docker compose exec app python seed.py` (`admin` / `looklook`; the default password lives in `backend/config.py` as `DEFAULT_PASSWORD`)
- Version check: `curl http://localhost:5000/api/health` → `{"status":"ok","db":"connected","version":"..."}`

To move existing local data into a cloud database, keep the local stack up and
run the copy script (target from `MONGO_TARGET_URI` or `--target`):

```bash
docker compose up -d
docker compose exec app python copy_to_atlas.py --target "mongodb+srv://.../cse" --dry-run
docker compose exec app python copy_to_atlas.py --target "mongodb+srv://.../cse" --yes
```

It copies every collection and its indexes, refusing to overwrite a non-empty
target unless `--drop` (replace) or `--append` is passed. Uploaded files in
`backend/documents/` are not part of the copy.

To copy one collection from the cloud database to the local Docker MongoDB, run
it inside the `app` container (the local `mongo` service has no host port). Put
the cloud URI in `CLOUD`; the local `services` collection is replaced by the
cloud documents:

```bash
docker compose exec -T app python - <<'PY'
import pymongo

CLOUD = "mongodb+srv://<user>:<password>@cluster0.vhxrozb.mongodb.net/cse?retryWrites=true&w=majority"
src = pymongo.MongoClient(CLOUD)["cse"]["services"]
dst = pymongo.MongoClient("mongodb://mongo:27017")["cse"]["services"]

docs = list(src.find())
print("cloud services:", len(docs))
if docs:
    dst.drop()
    dst.insert_many(docs)
print("local services:", dst.count_documents({}))
PY
```

### Without Docker (Windows)

Use a local MongoDB on `localhost:27017` (Windows service `MongoDB`) and the
project venv. RabbitMQ is not needed: the relay and the notifications service
do not run, the rest of the app works.

In cmd, from `backend\`:

```cmd
..\venv\Scripts\activate.bat
python -m pip install -r ..\requirements.txt
set MONGO_URI=mongodb://localhost:27017/cse
python run.py
```

In PowerShell, from `backend\` (no activation needed):

```powershell
..\venv\Scripts\python.exe -m pip install -r ..\requirements.txt
$env:MONGO_URI = "mongodb://localhost:27017/cse"
..\venv\Scripts\python.exe run.py
```

Set `MONGO_URI` in every new window: it overrides `.env`, where `mongo:27017`
is a Docker name that does not resolve on Windows. To create the admin user,
run `python seed.py` (or `..\venv\Scripts\python.exe seed.py`) in a second
window with the same `MONGO_URI` (`admin` / `looklook`). Open
http://127.0.0.1:5000.

## Tests

Tests use pytest with an in-memory MongoDB (`mongomock`), so no database is
needed. Inside a running stack:

```bash
docker compose exec -T app sh -c "pip install -q -r requirements-dev.txt"
docker compose exec -T app python -m pytest -q tests
```

`requirements-dev.txt` holds the test-only dependencies and `tests/` is excluded
from the Docker build context.

## Multi-company model

The app is multi-tenant. Roles (`backend/app/tenancy.py`):

| Profile | Scope |
| --- | --- |
| `main_admin` | Platform: companies, all users of every company (local admins, employees, customers), global dashboard, audit logs |
| `local_admin` | One company: customers, services, documents, tasks, activities, employees, messaging, reports, notifications, requests |
| `local_employee` | One company: tasks, activities, documents, reports, messaging, notifications, requests |
| `customer` | Own affairs/activities; requests go to their own local admin |

Every tenant collection carries `company_id`; API queries must use
`company_scope()` from `app/tenancy.py` and mutations must stamp `company_id`
(via `tenant_fields()`), otherwise data leaks across companies.

Company data model (`backend/app/data_model.py`), each company owns its own
data:

```
company
  ├── customers  (users with role `customer` and `company_id`)
  ├── templates  (document templates, `/api/templates`)
  ├── services   (service catalogue, `/api/services`)
  └── tasks      (tasks, `/api/tasks`)
```

Customers, templates, services and tasks are always linked by `company_id`.
A service may only reference tasks of its own company, and a template may only
reference a service of its own company. Deleting a company deletes every
collection listed in `COMPANY_OWNED_COLLECTIONS` for that company.

Document templates are dual-language: Arabic/French (`ar-fr`) or
Arabic/English (`ar-en`), chosen with `language_pair`. A dual-language
template stores `name_i18n`, `description_i18n` and `content_i18n` maps that
must hold both languages of its pair; the base `name`/`description`/`content`
fields hold Arabic. Responses follow the request language
(`?lang=ar|fr|en` or the `lang` cookie) through `localize_template()`, with
Arabic as the fallback.

After upgrading an existing database run:

```bash
docker compose exec app python migrate_tenancy.py --main-admin admin
```

## Auth model

- The JWT session token is an `HttpOnly`, `SameSite=Lax` cookie; page scripts
  never see it, and API calls need no `Authorization` header.
- Every HTML page is wrapped in `login_required_page`; APIs use `@jwt_required()`.
- The first account registered at `/register` becomes the admin; later public
  registrations are always customers. Admins create staff via `/api/users`.
- Do not expose tokens to `localStorage` or inline JSON responses again.

## Event bus (Phase 0 of the microservices plan)

- `shared/docman_common/` holds the shared code every service will import:
  event envelope and routing keys (`events.py`), outbox helpers (`outbox.py`)
  and the RabbitMQ wrapper (`broker.py`, package `pika`).
- The monolith still serves every route. Routes call `publish_event()` from
  `backend/app/events.py`; that writes a row to the `outbox` collection of the
  same database. It never blocks on RabbitMQ.
- `backend/outbox_relay.py` (the `relay` container in docker-compose.yml)
  declares the topology (`docman.events`, `docman.dlx`, `docman.dead.q`, the
  `notifications.q`, `audit.q` and `reports.q` queues) and publishes pending
  rows. A row that fails 3 times becomes `dead` for inspection.
- `docker compose up --build` now also starts `rabbitmq` (management UI on
  http://localhost:15672, default `docman` / `docman`). Set `RABBITMQ_URL` in
  `.env` to use another broker.
- Locally, `shared/` is added to `sys.path` by `backend/run.py`, `outbox_relay.py`
  and `tests/conftest.py`; the Docker image sets `PYTHONPATH=/app/shared`.
- Consumers must be idempotent: use `idempotent_handler(db, consumer_name, fn)`
  so a redelivered `event_id` is skipped.
- Phase 1 adds the first consumer service: `services/notifications/worker.py`
  (the `notifications` service in docker-compose.yml). It consumes
  `notifications.q` with `idempotent_handler` and records each event once in
  the `notification_events` collection. The monolith still serves every route
  and creates the in-app notifications itself.
- Phase 2 adds the audit consumer: `services/audit/worker.py` (the `audit`
  service in docker-compose.yml). It consumes `audit.q` (bound to `#`, the
  whole stream) with `idempotent_handler` and records each event once in the
  `audit_events` collection. The monolith still serves every route and writes
  its own audit log.
- Phase 3 adds the reports consumer: `services/reports/worker.py` (the
  `reports` service in docker-compose.yml). It consumes `reports.q` (bound to
  `affair.created`, `payment.paid`, `document.uploaded`) with
  `idempotent_handler` and records each event once in the `report_events`
  collection. The monolith still serves every route and its own reports.

## Layout

- `backend/` — Flask + Socket.IO backend, Jinja templates, static assets.
- `shared/` — `docman_common`, the package shared by the monolith and the future services.
- `backend/documents/` — uploaded PDFs (mounted volume in Docker).
- `requests/` — request/screenshot folders written by the request feature.
- `cse_app/` — Flutter mobile client (not deployed by Docker or the web app).
