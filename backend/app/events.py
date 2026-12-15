"""Monolith glue for the event bus (Phase 0 of the microservices plan).

Routes call :func:`publish_event`. It writes the event to the ``outbox``
collection of the same database and returns at once, so the request never
waits on RabbitMQ and does not fail when the broker is down. The outbox relay
process (``backend/outbox_relay.py``) publishes the pending rows.
"""

from app.database import get_db
from docman_common.outbox import enqueue


def publish_event(routing_key, payload=None, company_id=None, actor_id=None):
    """Queue one domain event in the outbox and return its envelope."""
    return enqueue(
        get_db(),
        routing_key,
        payload,
        company_id=company_id,
        actor_id=actor_id,
    )
