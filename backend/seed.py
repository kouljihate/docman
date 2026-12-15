import sys
from pathlib import Path
from datetime import datetime, timezone
from bcrypt import hashpw, gensalt

sys.path.insert(0, str(Path(__file__).parent))

from app.database import get_db
from app import create_app
from config import DEFAULT_PASSWORD

from app.tenancy import MAIN_ADMIN

app = create_app()

with app.app_context():
    db = get_db()

    password = hashpw(DEFAULT_PASSWORD.encode("utf-8"), gensalt()).decode("utf-8")
    admin = {
        "username": "admin",
        "email": "admin@docmanager.local",
        "password": password,
        "role": MAIN_ADMIN,
        "full_name": "System Administrator",
        "phone": "+1-555-0100",
        "is_active": True,
        "company_id": None,
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    existing = db.users.find_one({"username": "admin"})
    if not existing:
        db.users.insert_one(admin)
        print(f"Admin user created (username: admin, password: {DEFAULT_PASSWORD})")
    else:
        db.users.update_one(
            {"_id": existing["_id"]},
            {"$set": {
                "password": password,
                "role": MAIN_ADMIN,
                "is_active": True,
                "company_id": None,
                "updated_at": datetime.now(timezone.utc),
            }},
        )
        print(f"Admin user updated (username: admin, password: {DEFAULT_PASSWORD})")

    print("Seed complete!")
