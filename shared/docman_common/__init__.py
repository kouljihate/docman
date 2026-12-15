"""Shared building blocks for the Document Manager services.

The event envelope and routing keys, the outbox helpers and the RabbitMQ
client. The monolith and the consumer services (Phase 1: the notifications
service, Phase 2: the audit service, Phase 3: the reports service) import this package, so the contract
stays in one place.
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
