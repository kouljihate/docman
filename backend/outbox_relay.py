"""Outbox relay: send pending outbox events from MongoDB to RabbitMQ.

Runs as its own container (the ``relay`` service in docker-compose.yml). It
declares the topology once, then loops: read the pending outbox rows, publish
them, sleep. Phase 0 keeps the monolith serving every route; this process only
moves the events off the outbox.
"""

import logging
import os
import sys
import time

backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
shared_dir = os.path.join(os.path.dirname(backend_dir), "shared")
if os.path.isdir(shared_dir) and shared_dir not in sys.path:
    sys.path.insert(0, shared_dir)

from app.database import get_db  # noqa: E402
from config import settings  # noqa: E402
from docman_common.broker import RabbitBroker  # noqa: E402
from docman_common.outbox import relay_once  # noqa: E402

log = logging.getLogger("outbox_relay")


def run_once(broker, db, limit=100):
    """Declare the topology, relay one batch and return the counters."""
    broker.declare_topology()
    return relay_once(db, broker.publish, limit=limit)


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    url = settings.rabbitmq_url
    if not url:
        log.error("RABBITMQ_URL is not set; the outbox relay has nothing to do.")
        return 1

    interval = max(0.5, float(settings.outbox_relay_interval))
    log.info("Outbox relay started (every %.1fs).", interval)
    while True:
        broker = RabbitBroker(url)
        try:
            broker.connect()
            broker.declare_topology()
            log.info("Connected to RabbitMQ; relaying the outbox.")
            while True:
                result = relay_once(get_db(), broker.publish)
                if result["sent"] or result["failed"]:
                    log.info(
                        "outbox relay: sent=%s failed=%s",
                        result["sent"],
                        result["failed"],
                    )
                time.sleep(interval)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # noqa: BLE001 - keep the relay alive
            log.warning("Relay loop error: %s", exc)
            time.sleep(interval)
        finally:
            broker.close()


if __name__ == "__main__":
    raise SystemExit(main())
