"""Shared building blocks for the Document Manager services.

Phase 0 of the microservices plan: the event envelope and routing keys, the
outbox helpers and the RabbitMQ client. The monolith imports this package; the
future services will import the same package, so the contract stays in one
place.
"""

from .events import (
    DEAD_LETTER_EXCHANGE,
    DEAD_QUEUE,
    EXCHANGE,
    QUEUES,
    ROUTING_KEYS,
    make_event,
    topology_definition,
)
from .outbox import (
    OUTBOX_COLLECTION,
    PROCESSED_COLLECTION,
    already_processed,
    enqueue,
    idempotent_handler,
    mark_failed,
    mark_processed,
    mark_sent,
    pending_events,
    relay_once,
)

__all__ = [
    "DEAD_LETTER_EXCHANGE",
    "DEAD_QUEUE",
    "EXCHANGE",
    "OUTBOX_COLLECTION",
    "PROCESSED_COLLECTION",
    "QUEUES",
    "ROUTING_KEYS",
    "already_processed",
    "enqueue",
    "idempotent_handler",
    "make_event",
    "mark_failed",
    "mark_processed",
    "mark_sent",
    "pending_events",
    "relay_once",
    "topology_definition",
]
