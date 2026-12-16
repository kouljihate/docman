from datetime import datetime, timezone

from bson import ObjectId


def _login(client, make_token, user):
    client.set_cookie("access_token", make_token(user))


def test_templates_are_isolated_per_company(client, db, make_token, make_user, make_company):
    acme = make_company("Acme", "acme")
    beta = make_company("Beta", "beta")
    acme_admin = make_user("local_admin", "acme-admin", acme["_id"])
    beta_admin = make_user("local_admin", "beta-admin", beta["_id"])

    _login(client, make_token, acme_admin)
    created = client.post(
        "/api/templates/",
        json={"name": "Acme contract", "content": "Template text"},
    )
    assert created.status_code == 201
    body = created.get_json()
    assert body["company_id"] == str(acme["_id"])

    stored = db.templates.find_one({"_id": ObjectId(body["_id"])})
    assert stored["company_id"] == acme["_id"]

    _login(client, make_token, beta_admin)
    assert client.get("/api/templates/").get_json() == []
    assert client.get(f"/api/templates/{body['_id']}").status_code == 404
    assert client.put(f"/api/templates/{body['_id']}", json={"name": "Stolen"}).status_code == 404
    assert client.delete(f"/api/templates/{body['_id']}").status_code == 404


def test_template_rejects_another_companys_service(
    client, db, make_token, make_user, make_company
):
    acme = make_company("Acme", "acme")
    beta = make_company("Beta", "beta")
    acme_admin = make_user("local_admin", "acme-admin", acme["_id"])
    now = datetime.now(timezone.utc)
    beta_service_id = db.services.insert_one(
        {
            "company_id": beta["_id"],
            "name": "Beta service",
            "task_ids": [],
            "is_active": True,
            "created_at": now,
            "updated_at": now,
        }
    ).inserted_id

    _login(client, make_token, acme_admin)
    resp = client.post(
        "/api/templates/",
        json={"name": "Bad link", "service_id": str(beta_service_id)},
    )
    assert resp.status_code == 404
    assert db.templates.count_documents({}) == 0


def test_main_admin_reads_one_company_templates_at_a_time(
    client, db, make_token, make_user, make_company
):
    acme = make_company("Acme", "acme")
    beta = make_company("Beta", "beta")
    root = make_user("main_admin", "root")
    now = datetime.now(timezone.utc)
    db.templates.insert_many(
        [
            {"company_id": acme["_id"], "name": "Acme tpl", "is_active": True, "created_at": now, "updated_at": now},
            {"company_id": beta["_id"], "name": "Beta tpl", "is_active": True, "created_at": now, "updated_at": now},
        ]
    )

    _login(client, make_token, root)
    assert client.get("/api/templates/").status_code == 400
    rows = client.get(f"/api/templates/?company_id={acme['_id']}").get_json()
    assert [row["name"] for row in rows] == ["Acme tpl"]
