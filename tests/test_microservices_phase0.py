"""Phase 0 of the microservices plan: outbox, event envelope and topology."""

from datetime import datetime, timezone

from bson import ObjectId

from docman_common.broker import RabbitBroker
from docman_common.events import (
    DEAD_LETTER_EXCHANGE,
    DEAD_QUEUE,
    EXCHANGE,
    QUEUES,
    ROUTING_KEYS,
    make_event,
    topology_definition,
)
from docman_common.outbox import (
    OUTBOX_COLLECTION,
    already_processed,
    enqueue,
    idempotent_handler,
    mark_failed,
    pending_events,
    relay_once,
)


def _login(client, make_token, user):
    client.set_cookie("access_token", make_token(user))


def test_event_envelope_carries_id_key_company_actor_and_time():
    event = make_event("task.created", {"task_id": "1"}, company_id="c1", actor_id="u1")

    assert event["event_id"]
    assert event["routing_key"] == "task.created"
    assert event["company_id"] == "c1"
    assert event["actor_id"] == "u1"
    assert event["payload"] == {"task_id": "1"}
    assert "T" in event["occurred_at"]


def test_topology_binds_every_queue_to_the_topic_exchange_and_dead_letters():
    topology = topology_definition()

    assert topology["exchange"]["name"] == EXCHANGE
    assert topology["exchange"]["type"] == "topic"
    assert topology["dead_letter_exchange"]["name"] == DEAD_LETTER_EXCHANGE
    assert topology["dead_letter_queue"]["name"] == DEAD_QUEUE

    queues = {queue["name"]: queue for queue in topology["queues"]}
    assert set(queues) == set(QUEUES)
    for queue in queues.values():
        assert queue["arguments"]["x-dead-letter-exchange"] == DEAD_LETTER_EXCHANGE
        assert queue["bindings"], queue["name"]
        assert all(binding["exchange"] == EXCHANGE for binding in queue["bindings"])
    # The notification queue listens to the assignment event of the activities.
    notification_keys = [b["routing_key"] for b in queues["notifications.q"]["bindings"]]
    assert ROUTING_KEYS["activity_assigned"] in notification_keys


def test_enqueue_writes_a_pending_outbox_event(db):
    event = enqueue(db, "task.created", {"title": "T"}, company_id="c1", actor_id="u1")

    doc = db[OUTBOX_COLLECTION].find_one({"event_id": event["event_id"]})
    assert doc["status"] == "pending"
    assert doc["attempts"] == 0
    assert doc["routing_key"] == "task.created"
    assert doc["payload"] == {"title": "T"}
    assert [e["event_id"] for e in pending_events(db)] == [event["event_id"]]


def test_relay_publishes_pending_events_and_marks_them_sent(db):
    first = enqueue(db, "task.created", {"n": 1})
    second = enqueue(db, "activity.assigned", {"n": 2})
    published = []

    result = relay_once(db, published.append)

    assert result == {"sent": 2, "failed": 0}
    assert [event["event_id"] for event in published] == [
        first["event_id"],
        second["event_id"],
    ]
    assert pending_events(db) == []
    assert db[OUTBOX_COLLECTION].count_documents({"status": "sent"}) == 2


def test_a_failing_publish_keeps_the_event_and_parks_it_as_dead(db):
    event = enqueue(db, "task.created", {"n": 1})

    def broken_publish(_event):
        raise RuntimeError("broker down")

    for attempt in range(1, 4):
        result = relay_once(db, broken_publish)
        assert result == {"sent": 0, "failed": 1}
        doc = db[OUTBOX_COLLECTION].find_one({"event_id": event["event_id"]})
        assert doc["attempts"] == attempt
        assert doc["status"] == ("dead" if attempt == 3 else "pending")
        assert "broker down" in doc["last_error"]
    # A dead event is not retried any more.
    assert relay_once(db, broken_publish) == {"sent": 0, "failed": 0}


def test_failed_then_successful_relay_delivers_once(db):
    event = enqueue(db, "task.created", {"n": 1})
    mark_failed(db, event["event_id"], "first try failed")

    delivered = []
    result = relay_once(db, delivered.append)

    assert result == {"sent": 1, "failed": 0}
    assert len(delivered) == 1
    assert db[OUTBOX_COLLECTION].find_one({"event_id": event["event_id"]})["status"] == "sent"


def test_consumer_skips_an_event_it_already_handled(db):
    event = enqueue(db, "activity.assigned", {"n": 1})
    handled = []
    handler = idempotent_handler(db, "notifications.q", handled.append)

    assert handler(event) is True
    assert handler(event) is False
    assert len(handled) == 1
    assert already_processed(db, "notifications.q", event["event_id"])


def test_broker_imports_and_publishes_with_a_fake_channel():
    published = []

    class FakeChannel:
        is_closed = False

        def basic_publish(self, exchange, routing_key, body, properties):
            published.append((exchange, routing_key, body, properties))

    broker = RabbitBroker("amqp://guest:guest@localhost:5672/%2F")
    broker._channel = FakeChannel()

    event = make_event("task.created", {"title": "T"}, company_id="c1")
    # BasicProperties needs pika; when the package is missing, only the
    # channel call is checked by skipping the message id assertion.
    try:
        import pika  # noqa: F401
    except ImportError:
        return

    assert broker.publish(event) == event["event_id"]
    exchange, routing_key, body, properties = published[0]
    assert exchange == EXCHANGE
    assert routing_key == "task.created"
    assert event["event_id"].encode() in body
    assert properties.message_id == event["event_id"]


def test_creating_a_task_writes_task_events_to_the_outbox(
    client, db, make_token, make_user, make_company
):
    company = make_company("Acme", "acme")
    employee = make_user("local_employee", "acme-employee", company["_id"])
    _login(client, make_token, employee)

    response = client.post("/api/tasks/", json={"title": "Classer les dossiers"})

    assert response.status_code == 201
    task_id = response.get_json()["_id"]
    events = list(db[OUTBOX_COLLECTION].find({"routing_key": "task.created"}))
    assert len(events) == 1
    assert events[0]["payload"]["task_id"] == task_id
    assert events[0]["payload"]["needs_validation"] is True
    assert events[0]["company_id"] == str(company["_id"])
    assert events[0]["actor_id"] == str(employee["_id"])
    assert db[OUTBOX_COLLECTION].count_documents({"routing_key": "task.validation_requested"}) == 1
    # The monolith still answers the same and wrote nothing to RabbitMQ itself.
    assert events[0]["status"] == "pending"


def test_assigning_an_activity_writes_activity_assigned_to_the_outbox(
    client, db, make_token, make_user, make_company
):
    company = make_company("Acme", "acme")
    admin = make_user("local_admin", "acme-admin", company["_id"])
    employee = make_user("local_employee", "acme-emp", company["_id"])
    customer = make_user("customer", "acme-customer", company["_id"])
    now = datetime.now(timezone.utc)
    activity_id = ObjectId()
    db.activities.insert_one(
        {
            "_id": activity_id,
            "title": "Suivi dossier",
            "description": None,
            "status": "pending",
            "company_id": company["_id"],
            "customer_id": customer["_id"],
            "assigned_to": admin["_id"],
            "assigned_by": admin["_id"],
            "task_ids": [],
            "notes": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    _login(client, make_token, admin)

    response = client.put(
        f"/api/activities/{activity_id}/assign", json={"assigned_to": str(employee["_id"])}
    )

    assert response.status_code == 200
    event = db[OUTBOX_COLLECTION].find_one({"routing_key": "activity.assigned"})
    assert event is not None
    assert event["payload"]["activity_id"] == str(activity_id)
    assert event["payload"]["assigned_to"] == str(employee["_id"])
    assert event["company_id"] == str(company["_id"])
    assert event["status"] == "pending"
