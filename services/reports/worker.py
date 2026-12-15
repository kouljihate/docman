"""Reports consumer: Phase 3 of the microservices plan.

Reads the ``reports.q`` queue of RabbitMQ (bound to ``affair.created``,
``payment.paid`` and ``document.uploaded``), runs every event through the
idempotent wrapper of ``docman_common.outbox`` and records it in the service's
own ``report_events`` collection. The monolith still serves every route and
its own reports; this process only stocks the report feed.

Runs as its own container (the ``reports`` service in docker-compose.yml).
"""

import logging
import os
import sys
import time
from datetime import datetime, timezone

here = os.path.dirname(os.path.abspath(__file__))
root_dir = os.path.dirname(os.path.dirname(here))
backend_dir = os.path.join(root_dir, "backend")
shared_dir = os.path.join(root_dir, "shared")
for _path in (backend_dir, shared_dir):
    if os.path.isdir(_path) and _path not in sys.path:
        sys.path.insert(0, _path)

from app.database import get_db  # noqa: E402
from config import settings  # noqa: E402
from docman_common.broker import RabbitBroker  # noqa: E402
from docman_common.outbox import idempotent_handler  # noqa: E402

log = logging.getLogger("reports")

QUEUE = "reports.q"
CONSUMER_NAME = "reports.q"
COLLECTION = "report_events"


def handle_event(db, event):
    """Record one consumed event in the reports service collection."""
    record = {
        "event_id": event.get("event_id"),
        "routing_key": event.get("routing_key"),
        "company_id": event.get("company_id"),
        "actor_id": event.get("actor_id"),
        "occurred_at": event.get("occurred_at"),
        "payload": event.get("payload") or {},
        "received_at": datetime.now(timezone.utc),
    }
    db[COLLECTION].insert_one(record)
    log.info("Recorded report event %s (%s)", record["event_id"], record["routing_key"])
    return record


def make_handler(db):
    """Idempotent handler: a redelivered event id is skipped."""
    return idempotent_handler(db, CONSUMER_NAME, lambda event: handle_event(db, event))


def start_consuming(broker, db):
    """Declare the topology and consume ``reports.q`` (blocking)."""
    broker.declare_topology()
    broker.consume(QUEUE, make_handler(db), prefetch=1)


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    url = settings.rabbitmq_url
    if not url:
        log.error("RABBITMQ_URL is not set; the reports consumer is idle.")
        return 1

    log.info("Reports consumer starting on %s.", QUEUE)
    while True:
        broker = RabbitBroker(url)
        try:
            broker.connect()
            log.info("Connected to RabbitMQ; consuming %s.", QUEUE)
            start_consuming(broker, get_db())
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # noqa: BLE001 - keep the consumer alive
            log.warning("Reports consumer error: %s", exc)
            time.sleep(broker.retry_delay)
        finally:
            broker.close()


if __name__ == "__main__":
    raise SystemExit(main())
