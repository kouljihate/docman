"""Thin RabbitMQ client used by the relay and, from Phase 1, the consumers.

``pika`` is imported inside the methods so the rest of the application (and
the tests) works without the package or a running broker.
"""

import json
import logging
import time

from .events import EXCHANGE, topology_definition

log = logging.getLogger(__name__)


class RabbitBroker:
    """Persistent JSON events on a topic exchange, manual ack and dead letter."""

    def __init__(self, url, exchange=EXCHANGE, retries=5, retry_delay=2.0):
        self.url = url
        self.exchange = exchange
        self.retries = max(1, int(retries))
        self.retry_delay = float(retry_delay)
        self._connection = None
        self._channel = None

    def connect(self):
        """Open the connection, retrying a few times while the broker boots."""
        import pika

        params = pika.URLParameters(self.url)
        params.heartbeat = 30
        params.blocked_connection_timeout = 15
        last_error = None
        for attempt in range(1, self.retries + 1):
            try:
                self._connection = pika.BlockingConnection(params)
                self._channel = self._connection.channel()
                return self
            except Exception as exc:  # noqa: BLE001 - retry on any connection error
                last_error = exc
                log.warning(
                    "RabbitMQ not ready (attempt %s/%s): %s",
                    attempt,
                    self.retries,
                    exc,
                )
                if attempt < self.retries:
                    time.sleep(self.retry_delay)
        raise last_error

    def close(self):
        try:
            if self._connection is not None and self._connection.is_open:
                self._connection.close()
        finally:
            self._connection = None
            self._channel = None

    @property
    def channel(self):
        if self._channel is None or getattr(self._channel, "is_closed", False):
            self.connect()
        return self._channel

    def declare_topology(self):
        """Create the exchange, the queues, their bindings and the dead letters."""
        channel = self.channel
        topology = topology_definition()
        channel.exchange_declare(
            exchange=topology["exchange"]["name"],
            exchange_type=topology["exchange"]["type"],
            durable=topology["exchange"]["durable"],
        )
        channel.exchange_declare(
            exchange=topology["dead_letter_exchange"]["name"],
            exchange_type=topology["dead_letter_exchange"]["type"],
            durable=topology["dead_letter_exchange"]["durable"],
        )
        channel.queue_declare(
            queue=topology["dead_letter_queue"]["name"],
            durable=topology["dead_letter_queue"]["durable"],
        )
        channel.queue_bind(
            queue=topology["dead_letter_queue"]["name"],
            exchange=topology["dead_letter_exchange"]["name"],
        )
        for queue in topology["queues"]:
            channel.queue_declare(
                queue=queue["name"], durable=queue["durable"], arguments=queue["arguments"]
            )
            for binding in queue["bindings"]:
                channel.queue_bind(
                    queue=queue["name"],
                    exchange=binding["exchange"],
                    routing_key=binding["routing_key"],
                )
        return topology

    def publish(self, event):
        """Publish one event envelope; returns its message id."""
        import pika

        body = json.dumps(
            {
                "event_id": event["event_id"],
                "routing_key": event["routing_key"],
                "company_id": event.get("company_id"),
                "actor_id": event.get("actor_id"),
                "occurred_at": event.get("occurred_at"),
                "payload": event.get("payload", {}),
            }
        ).encode("utf-8")
        properties = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=event["event_id"],
            headers={
                "routing_key": event["routing_key"],
                "company_id": event.get("company_id") or "",
            },
        )
        self.channel.basic_publish(
            exchange=self.exchange,
            routing_key=event["routing_key"],
            body=body,
            properties=properties,
        )
        return event["event_id"]

    def consume(self, queue, handler, prefetch=1, idempotency_key=None):
        """Blocking consume loop. A failing event goes to the dead-letter queue."""
        channel = self.channel
        channel.basic_qos(prefetch_count=prefetch)

        def _callback(ch, method, properties, body):
            try:
                event = json.loads(body.decode("utf-8"))
                if idempotency_key is not None and idempotency_key(event) is False:
                    ch.basic_ack(delivery_tag=method.delivery_tag)
                    return
                handler(event)
                ch.basic_ack(delivery_tag=method.delivery_tag)
            except Exception as exc:  # noqa: BLE001 - route the poison event away
                log.exception("Consumer %s failed: %s", queue, exc)
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

        channel.basic_consume(queue=queue, on_message_callback=_callback, auto_ack=False)
        channel.start_consuming()
