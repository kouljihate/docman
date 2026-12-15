"""Event envelope and RabbitMQ topology for Document Manager.

An event is a small JSON document:

    {
      "event_id": "uuid",
      "routing_key": "activity.assigned",
      "company_id": "…" or null,
      "actor_id": "…" or null,
      "occurred_at": "2026-01-01T10:00:00+00:00",
      "payload": { … }
    }

The service that owns the data writes the event to its outbox, then the relay
publishes it on the ``docman.events`` topic exchange. Consumers are idempotent
on ``event_id``.
"""

import uuid
from datetime import datetime, timezone

EXCHANGE = "docman.events"
EXCHANGE_TYPE = "topic"
DEAD_LETTER_EXCHANGE = "docman.dlx"
DEAD_QUEUE = "docman.dead.q"

ROUTING_KEYS = {
    "user_registered": "auth.user.registered",
    "company_created": "company.created",
    "customer_created": "customer.created",
    "affair_created": "affair.created",
    "activity_assigned": "activity.assigned",
    "activity_status_changed": "activity.status_changed",
    "task_created": "task.created",
    "task_validation_requested": "task.validation_requested",
    "payment_paid": "payment.paid",
    "document_uploaded": "document.uploaded",
    "request_created": "request.created",
}

# Queues of the future services and the routing keys they listen to. ``#``
# matches every key, so the audit queue receives the whole stream.
QUEUES = {
    "notifications.q": [
        "activity.assigned",
        "task.created",
        "task.validation_requested",
        "customer.created",
        "request.created",
    ],
    "audit.q": ["#"],
    "reports.q": ["affair.created", "payment.paid", "document.uploaded"],
}


def make_event(routing_key, payload=None, *, company_id=None, actor_id=None, event_id=None, occurred_at=None):
    """Build an event envelope with a fresh id and UTC timestamp."""
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "routing_key": routing_key,
        "company_id": str(company_id) if company_id else None,
        "actor_id": str(actor_id) if actor_id else None,
        "occurred_at": occurred_at or datetime.now(timezone.utc).isoformat(),
        "payload": dict(payload or {}),
    }


def topology_definition():
    """Exchanges, queues and bindings the broker needs, in plain data."""
    return {
        "exchange": {"name": EXCHANGE, "type": EXCHANGE_TYPE, "durable": True},
        "dead_letter_exchange": {
            "name": DEAD_LETTER_EXCHANGE,
            "type": "fanout",
            "durable": True,
        },
        "dead_letter_queue": {"name": DEAD_QUEUE, "durable": True},
        "queues": [
            {
                "name": queue,
                "durable": True,
                "arguments": {"x-dead-letter-exchange": DEAD_LETTER_EXCHANGE},
                "bindings": [
                    {"exchange": EXCHANGE, "routing_key": key} for key in keys
                ],
            }
            for queue, keys in QUEUES.items()
        ],
    }
