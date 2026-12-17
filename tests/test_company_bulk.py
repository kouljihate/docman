from datetime import datetime, timezone

from bson import ObjectId


def _login(client, make_token, user):
    client.set_cookie("access_token", make_token(user))


def _main_admin(make_user):
    return make_user("main_admin", "root")


def _create_company(client, name="Acme"):
    response = client.post(
        "/api/companies/",
        json={
            "company_name": name,
            "admin_full_name": "Local Admin",
            "admin_username": f"{name.lower()}-admin",
            "admin_email": f"admin@{name.lower()}.ma",
            "admin_password": "secret123",
        },
    )
    assert response.status_code == 201
    return response.get_json()


def test_bulk_import_creates_all_five_types_inside_the_company(client, db, make_token, make_user):
    root = _main_admin(make_user)
    _login(client, make_token, root)
    company = _create_company(client, "Acme")
    company_id = ObjectId(company["_id"])

    employees = client.post(
        f"/api/companies/{company_id}/bulk",
        json={
            "type": "employees",
            "items": [
                {"username": "karim", "email": "karim@acme.ma", "full_name": "Karim Bennani"},
                {"username": "salma", "email": "salma@acme.ma", "full_name": "Salma Idrissi", "password": "secret123"},
                {"username": "karim", "email": "other@acme.ma", "full_name": "Duplicate"},
                {"username": "nomail", "full_name": "No Mail"},
            ],
        },
    )
    assert employees.status_code == 201
    result = employees.get_json()
    assert result["type"] == "employees"
    assert result["created"] == 2
    assert len(result["skipped"]) == 1
    assert len(result["errors"]) == 1
    karim = db.users.find_one({"username": "karim"})
    assert karim["role"] == "local_employee"
    assert karim["company_id"] == company_id

    customers = client.post(
        f"/api/companies/{company_id}/bulk",
        json={
            "type": "customers",
            "items": [
                {"username": "client1", "email": "client1@example.com", "full_name": "Client One", "cin": "ab123456"},
            ],
        },
    )
    assert customers.status_code == 201
    assert customers.get_json()["created"] == 1
    client_user = db.users.find_one({"username": "client1"})
    assert client_user["role"] == "customer"
    assert client_user["company_id"] == company_id
    assert client_user["cin"] == "AB123456"
    local_admin = db.users.find_one({"username": "acme-admin"})
    assert client_user["local_admin_id"] == local_admin["_id"]

    tasks = client.post(
        f"/api/companies/{company_id}/bulk",
        json={
            "type": "tasks",
            "items": [
                {"title": "Review contract", "description": "Check clauses", "assigned_to": "karim"},
                {"title": "Bad status task", "status": "done"},
            ],
        },
    )
    assert tasks.status_code == 201
    assert tasks.get_json()["created"] == 1
    assert len(tasks.get_json()["errors"]) == 1
    task = db.tasks.find_one({"title": "Review contract"})
    assert task["company_id"] == company_id
    assert task["assigned_to"] == karim["_id"]

    services = client.post(
        f"/api/companies/{company_id}/bulk",
        json={
            "type": "services",
            "items": [
                {"name": "Legal advice", "description": "Contracts", "price": "1500", "tasks": "Review contract"},
            ],
        },
    )
    assert services.status_code == 201
    assert services.get_json()["created"] == 1
    service = db.services.find_one({"name": "Legal advice"})
    assert service["company_id"] == company_id
    assert service["task_ids"] == [task["_id"]]
    assert db.tasks.find_one({"_id": task["_id"]})["service_id"] == service["_id"]

    templates = client.post(
        f"/api/companies/{company_id}/bulk",
        json={
            "type": "templates",
            "items": [
                {
                    "language_pair": "ar-fr",
                    "name_ar": "عقد كراء",
                    "name_fr": "Contrat de location",
                    "description_ar": "عقد كراء سكني",
                    "description_fr": "Contrat de location",
                    "content_ar": "نص العقد",
                    "content_fr": "Texte du contrat",
                    "service": "Legal advice",
                },
            ],
        },
    )
    assert templates.status_code == 201
    assert templates.get_json()["created"] == 1
    template = db.templates.find_one({"company_id": company_id})
    assert template["name_i18n"] == {"ar": "عقد كراء", "fr": "Contrat de location"}
    assert template["name"] == "عقد كراء"
    assert template["service_id"] == service["_id"]


def test_bulk_import_does_not_link_records_of_another_company(client, db, make_token, make_user):
    root = _main_admin(make_user)
    other = make_user("local_admin", "other-admin", None)
    now = datetime.now(timezone.utc)
    other_company = db.companies.insert_one(
        {"company_name": "Other", "is_active": True, "created_at": now, "updated_at": now}
    ).inserted_id
    other["company_id"] = other_company
    db.users.update_one({"_id": other["_id"]}, {"$set": {"company_id": other_company}})
    db.tasks.insert_one({"title": "Foreign task", "company_id": other_company})
    db.services.insert_one({"name": "Foreign service", "company_id": other_company, "task_ids": []})

    _login(client, make_token, root)
    company = _create_company(client, "Acme")
    company_id = company["_id"]

    task_import = client.post(
        f"/api/companies/{company_id}/bulk",
        json={"type": "tasks", "items": [{"title": "Own task", "assigned_to": "other-admin"}]},
    )
    assert task_import.status_code == 201
    assert task_import.get_json()["created"] == 0
    assert len(task_import.get_json()["errors"]) == 1

    service_import = client.post(
        f"/api/companies/{company_id}/bulk",
        json={"type": "services", "items": [{"name": "Svc", "tasks": "Foreign task"}]},
    )
    assert service_import.get_json()["created"] == 0
    assert "Unknown task" in service_import.get_json()["errors"][0]["reason"]

    template_import = client.post(
        f"/api/companies/{company_id}/bulk",
        json={"type": "templates", "items": [{"name": "Tpl", "service": "Foreign service"}]},
    )
    assert template_import.get_json()["created"] == 0
    assert "Service not found" in template_import.get_json()["errors"][0]["reason"]


def test_bulk_import_accepts_json_items(client, db, make_token, make_user):
    root = _main_admin(make_user)
    _login(client, make_token, root)
    company = _create_company(client, "Jsonco")
    response = client.post(
        f"/api/companies/{company['_id']}/bulk",
        json={
            "type": "templates",
            "items": [
                {
                    "language_pair": "ar-en",
                    "name_i18n": {"ar": "فاتورة", "en": "Invoice"},
                    "content_i18n": {"ar": "محتوى", "en": "Content"},
                }
            ],
        },
    )
    assert response.status_code == 201
    assert response.get_json()["created"] == 1
    template = db.templates.find_one({"company_id": db.companies.find_one({"company_name": "Jsonco"})["_id"]})
    assert template["name_i18n"] == {"ar": "فاتورة", "en": "Invoice"}


def test_bulk_templates_store_html_and_render_with_jinja2(client, db, make_token, make_user):
    root = _main_admin(make_user)
    _login(client, make_token, root)
    company = _create_company(client, "Htmlco")
    company_id = company["_id"]

    response = client.post(
        f"/api/companies/{company_id}/bulk",
        json={
            "type": "templates",
            "items": [
                {
                    "language_pair": "ar-en",
                    "name_ar": "فاتورة",
                    "name_en": "Invoice",
                    "content_ar": "<h1>{{ template.name }}</h1><p>{{ company.company_name }}</p>",
                    "content_en": "<h1>{{ template.name }}</h1><p>{{ customer.full_name }}</p><ul>{% for item in items %}<li>{{ item }}</li>{% endfor %}</ul>",
                },
                {
                    "name": "Bad template",
                    "content": "{% if %}",
                },
            ],
        },
    )
    assert response.status_code == 201
    result = response.get_json()
    assert result["created"] == 1
    assert len(result["errors"]) == 1
    assert "Jinja2" in result["errors"][0]["reason"]

    template = db.templates.find_one({"company_id": ObjectId(company_id)})
    assert template["content_i18n"]["en"].startswith("<h1>")

    admin = db.users.find_one({"username": "htmlco-admin"})
    customer = make_user("customer", "buyer", ObjectId(company_id))
    _login(client, make_token, admin)
    rendered = client.post(
        f"/api/templates/{template['_id']}/render",
        json={
            "lang": "en",
            "customer_id": str(customer["_id"]),
            "values": {"items": ["one", "two"]},
        },
    )
    assert rendered.status_code == 200
    html = rendered.get_json()["html"]
    assert "<h1>Invoice</h1>" in html
    assert "<li>one</li><li>two</li>" in html
    assert "Buyer" in html

    arabic = client.post(
        f"/api/templates/{template['_id']}/render", json={"lang": "ar"}
    )
    assert "Htmlco" in arabic.get_json()["html"]


def test_bulk_import_rejects_bad_type_and_non_main_admin(client, db, make_token, make_user, make_company):
    root = _main_admin(make_user)
    company = make_company("Acme", "acme")
    _login(client, make_token, root)

    assert client.post(f"/api/companies/{company['_id']}/bulk", json={"type": "cars", "items": []}).status_code == 400
    assert client.post("/api/companies/000000000000000000000000/bulk", json={"type": "tasks", "items": []}).status_code == 404
    too_many = [{"title": f"T{i}"} for i in range(501)]
    assert client.post(f"/api/companies/{company['_id']}/bulk", json={"type": "tasks", "items": too_many}).status_code == 400

    local = make_user("local_admin", "acme-admin", company["_id"])
    _login(client, make_token, local)
    assert client.post(f"/api/companies/{company['_id']}/bulk", json={"type": "tasks", "items": []}).status_code == 403


def test_company_form_proposes_bulk_import_for_each_type(client, db, make_token, make_user):
    root = _main_admin(make_user)
    _login(client, make_token, root)
    html = client.get("/companies").get_data(as_text=True)
    for kind in ("employees", "customers", "tasks", "services", "templates"):
        assert f'id="companyBulkFile-{kind}"' in html
    assert 'accept=".csv,.json,text/csv,application/json"' in html
    assert "downloadCompanyBulkJsonTemplate" in html
    assert "/bulk`" in html or "/bulk'" in html
