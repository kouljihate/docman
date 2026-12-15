"""Outbox pattern helpers.

The service saves its data and writes the event to the ``outbox`` collection
of the same database. A relay process reads the pending rows and publishes
them to RabbitMQ, then marks them ``sent``. A row that keeps failing becomes
``dead`` after ``max_attempts`` so an operator can inspect it; nothing is lost
when RabbitMQ is down.
"""

from datetime import datetime, timezone

from .events import make_event

OUTBOX_COLLECTION = "outbox"
PROCESSED_COLLECTION = "processed_events"
MAX_ATTEMPTS = 3


def _now():
    return datetime.now(timezone.utc)


def enqueue(db, routing_key, payload=None, *, company_id=None, actor_id=None, event_id=None, occurred_at=None):
    """Write one pending event to the outbox and return its envelope."""
    event = make_event(
        routing_key,
        payload,
        company_id=company_id,
        actor_id=actor_id,
        event_id=event_id,
        occurred_at=occurred_at,
    )
    db[OUTBOX_COLLECTION].insert_one(
        {
            **event,
            "status": "pending",
            "attempts": 0,
            "last_error": None,
            "created_at": _now(),
            "sent_at": None,
        }
    )
    return event


def pending_events(db, limit=100):
    """Oldest pending events first."""
    return list(
        db[OUTBOX_COLLECTION]
        .find({"status": "pending"})
        .sort("created_at", 1)
        .limit(limit)
    )


def mark_sent(db, event_id):
    db[OUTBOX_COLLECTION].update_one(
        {"event_id": event_id},
        {"$set": {"status": "sent", "sent_at": _now(), "last_error": None}},
    )


def mark_failed(db, event_id, error, max_attempts=MAX_ATTEMPTS):
    """Count one failure; park the event as ``dead`` after the limit."""
    doc = db[OUTBOX_COLLECTION].find_one({"event_id": event_id}) or {}
    attempts = int(doc.get("attempts", 0)) + 1
    status = "dead" if attempts >= max_attempts else "pending"
    db[OUTBOX_COLLECTION].update_one(
        {"event_id": event_id},
        {
            "$set": {
                "status": status,
                "attempts": attempts,
                "last_error": str(error)[:500],
            }
        },
    )
    return status


def relay_once(db, publish, limit=100):
    """Publish pending events with ``publish(event)`` and mark the outcomes."""
    sent = 0
    failed = 0
    for doc in pending_events(db, limit):
        event = {
            "event_id": doc["event_id"],
            "routing_key": doc["routing_key"],
            "company_id": doc.get("company_id"),
            "actor_id": doc.get("actor_id"),
            "occurred_at": doc.get("occurred_at"),
            "payload": doc.get("payload", {}),
        }
        try:
            publish(event)
            mark_sent(db, doc["event_id"])
            sent += 1
        except Exception as exc:  # noqa: BLE001 - a bad event must not stop the batch
            mark_failed(db, doc["event_id"], exc)
            failed += 1
    return {"sent": sent, "failed": failed}


def already_processed(db, consumer, event_id):
    key = f"{consumer}:{event_id}"
    return db[PROCESSED_COLLECTION].find_one({"_id": key}) is not None


def mark_processed(db, consumer, event_id):
    key = f"{consumer}:{event_id}"
    db[PROCESSED_COLLECTION].update_one(
        {"_id": key},
        {
            "$set": {
                "consumer": consumer,
                "event_id": event_id,
                "processed_at": _now(),
            }
        },
        upsert=True,
    )


def idempotent_handler(db, consumer, handler):
    """Skip an event this consumer already handled; return True when it ran."""
    def wrapped(event):
        event_id = event.get("event_id")
        if event_id and already_processed(db, consumer, event_id):
            return False
        handler(event)
        if event_id:
            mark_processed(db, consumer, event_id)
        return True

    return wrapped
