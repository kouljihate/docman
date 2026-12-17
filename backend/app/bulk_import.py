"""Bulk import of a company's records by the platform admin.

The Create Company form lets the main admin upload CSV files for the new
company's employees, customers, tasks, services and templates. Each type has
its own importer here; ``POST /api/companies/<id>/bulk`` calls the one chosen
with ``{"type": ..., "items": [...]}``.

Every row is handled on its own: a bad row is reported in ``errors``, a row
that already exists is reported in ``skipped`` and the rest are created. All
records are stamped with the company's ``company_id`` and links are resolved
inside that company only:
- tasks may be assigned to an employee of the company (by username);
- services link tasks of the company by title (``tasks`` separated by ``;``);
- templates link a service of the company by name or id. Template content is
  HTML with Jinja2 placeholders and is rendered by ``POST
  /api/templates/<id>/render``.
"""
import re

from bcrypt import gensalt, hashpw
from bson import ObjectId

from app.models.template import PAIR_LANGS, TemplateCreate
from app.models.user import UserCreate
from app.services.audit_service import AuditService
from app.tenancy import CUSTOMER, LOCAL_ADMIN, LOCAL_EMPLOYEE, to_object_id
from config import DEFAULT_PASSWORD

MAX_BULK_ITEMS = 500
CUSTOMER_DEFAULT_PASSWORD = "customer123"
EMPLOYEE_DEFAULT_PASSWORD = DEFAULT_PASSWORD
TASK_STATUSES = ("pending", "in_progress", "completed", "cancelled")

IMPORT_TYPES = ("employees", "customers", "tasks", "services", "templates")
IMPORTERS = {}


def _importer(kind):
    def decorator(function):
        IMPORTERS[kind] = function
        return function

    return decorator


def _clean(value):
    if value is None:
        return ""
    return str(value).strip()


def _empty_results():
    return {"created": 0, "skipped": [], "errors": []}


def _error(results, index, reason, item):
    results["errors"].append({"row": index, "reason": reason, "data": item})


def _skip(results, index, reason, label):
    results["skipped"].append({"row": index, "reason": reason, "label": label})


class _PasswordHasher:
    """Hash each distinct password once per import batch."""

    def __init__(self):
        self._cache = {}

    def hash(self, password):
        if password not in self._cache:
            self._cache[password] = hashpw(password.encode("utf-8"), gensalt()).decode("utf-8")
        return self._cache[password]


def _company_local_admin_id(db, company_id, actor_id):
    admin = db.users.find_one(
        {"company_id": company_id, "role": LOCAL_ADMIN},
        sort=[("created_at", 1)],
    )
    if admin:
        return admin["_id"]
    return to_object_id(actor_id)


def _import_users(db, company_id, items, actor_id, now, role, default_password, label):
    results = _empty_results()
    actor_oid = to_object_id(actor_id)
    hasher = _PasswordHasher()
    local_admin_id = (
        _company_local_admin_id(db, company_id, actor_id) if role == CUSTOMER else None
    )

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            _error(results, index, "Each row must be an object", item)
            continue
        username = _clean(item.get("username"))
        email = _clean(item.get("email"))
        full_name = _clean(item.get("full_name"))
        password = _clean(item.get("password")) or default_password
        phone = _clean(item.get("phone")) or None
        if not username or not email or not full_name:
            _error(results, index, "Missing required fields (username, email, full_name)", item)
            continue
        try:
            user_data = UserCreate(
                username=username,
                email=email,
                password=password,
                role=role,
                full_name=full_name,
                phone=phone,
                cin=_clean(item.get("cin")) or None if role == CUSTOMER else None,
            )
        except Exception as exc:
            _error(results, index, str(exc), item)
            continue

        if db.users.find_one(
            {"$or": [{"username": user_data.username}, {"email": str(user_data.email)}]}
        ):
            _skip(results, index, "Username or email already exists", user_data.username)
            continue

        user_dict = user_data.model_dump(by_alias=True)
        user_dict["role"] = role
        user_dict["company_id"] = company_id
        user_dict["created_by"] = actor_oid
        if role == CUSTOMER and local_admin_id is not None:
            user_dict["local_admin_id"] = local_admin_id
        user_dict["password"] = hasher.hash(password)
        user_dict["created_at"] = now
        user_dict["updated_at"] = now
        result = db.users.insert_one(user_dict)

        AuditService.log(
            action="create",
            entity_type=label,
            entity_id=str(result.inserted_id),
            performed_by=actor_id,
            description=f"{label.title()} {username} created (bulk import)",
            company_id=company_id,
        )
        results["created"] += 1
    return results


@_importer("employees")
def import_employees(db, company_id, items, actor_id, now):
    return _import_users(
        db, company_id, items, actor_id, now,
        role=LOCAL_EMPLOYEE,
        default_password=EMPLOYEE_DEFAULT_PASSWORD,
        label="employee",
    )


@_importer("customers")
def import_customers(db, company_id, items, actor_id, now):
    return _import_users(
        db, company_id, items, actor_id, now,
        role=CUSTOMER,
        default_password=CUSTOMER_DEFAULT_PASSWORD,
        label="customer",
    )


@_importer("tasks")
def import_tasks(db, company_id, items, actor_id, now):
    results = _empty_results()
    actor_oid = to_object_id(actor_id)

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            _error(results, index, "Each row must be an object", item)
            continue
        title = _clean(item.get("title"))
        if len(title) < 2:
            _error(results, index, "title is required (2 characters minimum)", item)
            continue
        description = _clean(item.get("description")) or None
        status = _clean(item.get("status")).lower() or "pending"
        if status not in TASK_STATUSES:
            _error(results, index, f"status must be one of: {', '.join(TASK_STATUSES)}", item)
            continue

        assigned_to = None
        raw_assignee = _clean(item.get("assigned_to"))
        if raw_assignee:
            employee = _find_company_user(
                db, company_id, raw_assignee, roles=(LOCAL_EMPLOYEE,)
            )
            if not employee:
                _error(
                    results, index,
                    "Assigned user must be an employee of this company (username)",
                    item,
                )
                continue
            assigned_to = employee["_id"]

        query = {"company_id": company_id, "title": title}
        if db.tasks.find_one(query):
            _skip(results, index, "Task with this title already exists", title)
            continue

        task = {
            "title": title,
            "description": description,
            "status": status,
            "service_id": None,
            "assigned_to": assigned_to,
            "company_id": company_id,
            "created_by": actor_oid,
            "created_at": now,
            "updated_at": now,
        }
        result = db.tasks.insert_one(task)
        AuditService.log(
            action="create",
            entity_type="task",
            entity_id=str(result.inserted_id),
            performed_by=actor_id,
            description=f"Task '{title}' created (bulk import)",
            company_id=company_id,
        )
        results["created"] += 1
    return results


def _find_company_user(db, company_id, raw, roles):
    if ObjectId.is_valid(raw):
        user = db.users.find_one(
            {"_id": ObjectId(raw), "company_id": company_id, "role": {"$in": list(roles)}}
        )
        if user:
            return user
    return db.users.find_one(
        {"username": raw, "company_id": company_id, "role": {"$in": list(roles)}}
    )


def _split_titles(raw):
    if raw is None:
        return []
    if isinstance(raw, list):
        return [_clean(entry) for entry in raw if _clean(entry)]
    return [entry.strip() for entry in re.split(r"[;|]", str(raw)) if entry.strip()]


@_importer("services")
def import_services(db, company_id, items, actor_id, now):
    results = _empty_results()

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            _error(results, index, "Each row must be an object", item)
            continue
        name = _clean(item.get("name"))
        if len(name) < 2:
            _error(results, index, "name is required (2 characters minimum)", item)
            continue
        description = _clean(item.get("description")) or None

        raw_price = item.get("price")
        price = None
        if raw_price not in (None, ""):
            try:
                price = float(str(raw_price).replace(",", "."))
            except (TypeError, ValueError):
                _error(results, index, "price must be a number", item)
                continue

        if db.services.find_one(
            {
                "company_id": company_id,
                "name": {"$regex": f"^{re.escape(name)}$", "$options": "i"},
            }
        ):
            _skip(results, index, "Service with this name already exists", name)
            continue

        titles = _split_titles(item.get("tasks") if item.get("tasks") is not None else item.get("task_titles"))
        task_docs = []
        missing_titles = []
        for title in titles:
            task = db.tasks.find_one(
                {
                    "company_id": company_id,
                    "title": {"$regex": f"^{re.escape(title)}$", "$options": "i"},
                }
            )
            if task:
                task_docs.append(task)
            else:
                missing_titles.append(title)
        if missing_titles:
            _error(
                results, index,
                "Unknown task title(s) in this company: " + ", ".join(missing_titles),
                item,
            )
            continue
        if not task_docs:
            _error(results, index, "At least one task must be assigned to the service (column tasks)", item)
            continue

        task_ids = [task["_id"] for task in task_docs]
        service = {
            "name": name,
            "description": description,
            "price": price,
            "is_active": True,
            "task_ids": task_ids,
            "company_id": company_id,
            "created_at": now,
            "updated_at": now,
        }
        result = db.services.insert_one(service)
        db.tasks.update_many(
            {"_id": {"$in": task_ids}, "company_id": company_id},
            {"$set": {"service_id": result.inserted_id, "updated_at": now}},
        )
        AuditService.log(
            action="create",
            entity_type="service",
            entity_id=str(result.inserted_id),
            performed_by=actor_id,
            description=f"Service '{name}' created (bulk import)",
            company_id=company_id,
        )
        results["created"] += 1
    return results


def _template_create_data(item):
    pair = _clean(item.get("language_pair")).lower() or "ar-fr"
    if pair not in PAIR_LANGS:
        raise ValueError("language_pair must be ar-fr or ar-en")

    data = {"language_pair": pair}
    is_active = item.get("is_active")
    if is_active not in (None, ""):
        if isinstance(is_active, str):
            data["is_active"] = is_active.strip().lower() not in ("0", "false", "no", "non")
        else:
            data["is_active"] = bool(is_active)

    for base in ("name", "description", "content"):
        value = _clean(item.get(base))
        if value:
            data[base] = value
        # JSON callers may already send the full map.
        if isinstance(item.get(f"{base}_i18n"), dict):
            data[f"{base}_i18n"] = item[f"{base}_i18n"]
        # CSV columns: name_ar / name_fr / name_en, etc.
        i18n = {
            lang: _clean(item.get(f"{base}_{lang}"))
            for lang in ("ar", "fr", "en")
            if _clean(item.get(f"{base}_{lang}"))
        }
        if i18n:
            data[f"{base}_i18n"] = i18n
    return data


@_importer("templates")
def import_templates(db, company_id, items, actor_id, now):
    results = _empty_results()
    actor_oid = to_object_id(actor_id)

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            _error(results, index, "Each row must be an object", item)
            continue
        try:
            create_data = _template_create_data(item)
            template_data = TemplateCreate(**create_data)
        except Exception as exc:
            _error(results, index, str(exc), item)
            continue

        service_oid = None
        raw_service = _clean(item.get("service")) or _clean(item.get("service_id"))
        if raw_service:
            service = None
            if ObjectId.is_valid(raw_service):
                service = db.services.find_one(
                    {"_id": ObjectId(raw_service), "company_id": company_id}
                )
            if not service:
                service = db.services.find_one(
                    {
                        "name": {"$regex": f"^{re.escape(raw_service)}$", "$options": "i"},
                        "company_id": company_id,
                    }
                )
            if not service:
                _error(results, index, "Service not found in this company", item)
                continue
            service_oid = service["_id"]

        template_dict = template_data.model_dump(exclude={"service_id"})
        if db.templates.find_one(
            {
                "company_id": company_id,
                "name": template_dict["name"],
                "language_pair": template_dict.get("language_pair", "ar-fr"),
            }
        ):
            _skip(results, index, "Template with this name already exists", template_dict["name"])
            continue

        template_dict["company_id"] = company_id
        template_dict["service_id"] = service_oid
        template_dict["created_by"] = actor_oid
        template_dict["created_at"] = now
        template_dict["updated_at"] = now
        result = db.templates.insert_one(template_dict)
        AuditService.log(
            action="create",
            entity_type="template",
            entity_id=str(result.inserted_id),
            performed_by=actor_id,
            description=f"Document template '{template_dict['name']}' created (bulk import)",
            company_id=company_id,
        )
        results["created"] += 1
    return results
