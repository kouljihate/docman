"""Company data model.

Every tenant owns its own records. The hierarchy is:

    company
      ├── customers   (users with role "customer" and company_id)
      ├── templates   (document templates, company_id)
      ├── services    (service catalogue, company_id)
      └── tasks       (tasks of the company, company_id)

All four collections carry ``company_id``. Reads must go through
``company_scope()`` and writes must stamp ``current_company_id()`` so one
company never sees or changes another company's records.
"""

# Child collection -> ownership key used on its documents.
COMPANY_CHILDREN = {
    "customers": "company_id",
    "templates": "company_id",
    "services": "company_id",
    "tasks": "company_id",
}

# Every collection that is deleted with its company.
COMPANY_OWNED_COLLECTIONS = (
    "documents",
    "templates",
    "tasks",
    "activities",
    "affairs",
    "services",
    "notifications",
    "requests",
    "payments",
    "audit_logs",
    "users",
)
