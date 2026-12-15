"""
Entry point for the Document Manager backend server.
Works with both `python run.py` and PyInstaller-packaged builds.
"""
import os
import sys
import argparse
from pathlib import Path

backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
# Shared package (event envelope, outbox, RabbitMQ client).
shared_dir = os.path.join(os.path.dirname(backend_dir), "shared")
if os.path.isdir(shared_dir) and shared_dir not in sys.path:
    sys.path.insert(0, shared_dir)

# Load .env from executable's directory when packaged
if getattr(sys, "frozen", False):
    env_path = Path(sys.executable).parent / ".env"
    if env_path.exists():
        os.environ.setdefault("DOCMAN_ENV_FILE", str(env_path))
        from dotenv import load_dotenv
        load_dotenv(env_path)

from config import settings

parser = argparse.ArgumentParser(description="Document Manager backend server")
parser.add_argument("--db-host", help="MongoDB host IP (e.g. 192.168.1.100)")
parser.add_argument("--host", default="127.0.0.1", help="Interface to bind (default: 127.0.0.1, use 0.0.0.0 in containers)")
parser.add_argument("--port", type=int, default=5000, help="Server port (default: 5000)")
parser.add_argument("--debug", action="store_true", help="Enable debug mode")
parser.add_argument("--init-db", action="store_true", help="Initialize database from scratch (drops all collections, seeds admin user)")
args, _ = parser.parse_known_args()

db_host = args.db_host or settings.mongo_host
if db_host:
    # Apply the override before the app is imported: app.database builds its
    # MongoClient from settings at import time.
    settings.mongo_uri = f"mongodb://{db_host}:27017/cse"
elif not os.environ.get("MONGO_URI") and not any("pytest" in a for a in sys.argv):
    print("ERROR: --db-host is required (set MONGO_HOST or MONGO_URI in .env, or pass --db-host)")
    print("Usage: python run.py --db-host 192.168.1.100")
    sys.exit(1)

from app import create_app
from app.socketio_server import socketio

if args.init_db:
    from app.database import get_db
    from config import DEFAULT_PASSWORD
    from datetime import datetime, timezone
    from bcrypt import hashpw, gensalt

    db = get_db()
    print("Dropping all collections...")
    for name in db.list_collection_names():
        db.drop_collection(name)
        print(f"  Dropped: {name}")

    password = hashpw(DEFAULT_PASSWORD.encode("utf-8"), gensalt()).decode("utf-8")
    admin = {
        "username": "admin",
        "email": "admin@docmanager.local",
        "password": password,
        "role": "admin",
        "full_name": "System Administrator",
        "phone": "+1-555-0100",
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    db.users.insert_one(admin)
    print(f"Admin user created (username: admin, password: {DEFAULT_PASSWORD})")

    print("Database initialized successfully!")
    sys.exit(0)

app = create_app()

if __name__ == "__main__":
    socketio.run(app, debug=args.debug, host=args.host, port=args.port, allow_unsafe_werkzeug=True)
