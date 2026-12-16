import os
from pydantic_settings import BaseSettings
from typing import Optional


VERSION = "3.41.0"

# Password handed to bootstrapped and seeded accounts when none is given.
DEFAULT_PASSWORD = "looklook"


class Settings(BaseSettings):
    mongo_uri: str = "mongodb://localhost:27017/cse"
    mongo_host: str = ""
    jwt_secret_key: str = "super-secret-key-change-in-production"
    jwt_access_token_expires: int = 86400
    # Set COOKIE_SECURE=true when the app is served over HTTPS.
    cookie_secure: bool = False
    # RabbitMQ connection string for the outbox relay. Empty = no relay.
    rabbitmq_url: str = ""
    # Seconds between two outbox batches.
    outbox_relay_interval: float = 2.0

    class Config:
        env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")


settings = Settings()
