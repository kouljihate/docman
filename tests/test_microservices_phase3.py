"""Phase 3 of the microservices plan: the reports consumer."""

import importlib.util
from pathlib import Path

from docman_common.events import QUEUES, make_event
from docman_common.outbox import OUTBOX_COLLECTION, PROCESSED_COLLECTION, enqueue, relay_once

ROOT_DIR = Path(__file__).resolve().parents[1]
WORKER_PATH = ROOT_DIR / "services" / "reports" / "worker.py"


def _load_worker():
    spec = importlib.util.spec_from_file_location("reports_worker", WORKER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeBroker:
    def __init__(self):
        self.declared = False
        self.consumed = None

    def declare_topology(self):
        self.declared = True
        return {"queues": []}

    def consume(self, queue, handler, prefetch=1, idempotency_key=None):
        self.consumed = {"queue": queue, "handler": handler, "prefetch": prefetch}


def test_worker_declares_topology_and_consumes_the_reports_queue(db):
    worker = _load_worker()
    broker = FakeBroker()

    worker.start_consuming(broker, db)

    assert broker.declared is True
    assert broker.consumed["queue"] == "reports.q"
    assert broker.consumed["prefetch"] == 1


def test_consumer_records_an_event_once_and_skips_redelivery(db):
    worker = _load_worker()
    broker = FakeBroker()
    worker.start_consuming(broker, db)
    handler = broker.consumed["handler"]

    event = make_event(
        "payment.paid",
        {"payment_id": "p1", "amount": 1200, "status": "paid"},
        company_id="c1",
        actor_id="u1",
    )

    assert handler(event) is True
    assert handler(event) is False

    rows = list(db[worker.COLLECTION].find({}))
    assert len(rows) == 1
    assert rows[0]["event_id"] == event["event_id"]
    assert rows[0]["routing_key"] == "payment.paid"
    assert rows[0]["company_id"] == "c1"
    assert rows[0]["actor_id"] == "u1"
    assert rows[0]["occurred_at"] == event["occurred_at"]
    assert rows[0]["payload"] == event["payload"]
    assert rows[0]["received_at"] is not None
    assert db[PROCESSED_COLLECTION].find_one({"_id": f"reports.q:{event['event_id']}"})


def test_events_relayed_from_the_outbox_are_recorded_once(db):
    worker = _load_worker()
    broker = FakeBroker()
    worker.start_consuming(broker, db)
    handler = broker.consumed["handler"]

    enqueue(
        db,
        "affair.created",
        {"affair_id": "a1", "customer_id": "c1"},
        company_id="c1",
    )
    delivered = []
    assert relay_once(db, delivered.append) == {"sent": 1, "failed": 0}
    assert db[OUTBOX_COLLECTION].count_documents({"status": "sent"}) == 1

    # RabbitMQ can deliver the same message twice; only the first one is kept.
    for event in delivered + delivered:
        handler(event)

    rows = list(db[worker.COLLECTION].find({}))
    assert len(rows) == 1
    assert rows[0]["routing_key"] == "affair.created"
    assert rows[0]["payload"]["affair_id"] == "a1"


def test_the_reports_queue_takes_the_report_routing_keys():
    assert QUEUES["reports.q"] == ["affair.created", "payment.paid", "document.uploaded"]


def test_a_failing_handler_leaves_the_event_unmarked_for_retry(db):
    worker = _load_worker()
    handler = worker.make_handler(db)

    def broken_insert(_db, _event):
        raise RuntimeError("database down")

    original = worker.handle_event
    worker.handle_event = broken_insert
    try:
        event = make_event("document.uploaded", {"document_id": "d1"}, company_id="c1")
        try:
            handler(event)
            raised = False
        except RuntimeError:
            raised = True
    finally:
        worker.handle_event = original

    assert raised
    assert db[PROCESSED_COLLECTION].count_documents({}) == 0
    assert handler(event) is True
    assert db[worker.COLLECTION].count_documents({"event_id": event["event_id"]}) == 1
