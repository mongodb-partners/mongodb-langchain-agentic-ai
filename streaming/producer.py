"""Synthetic Kafka event producer — feeds the Atlas Stream Processing pipeline.

Emits JSON events onto topic ``events`` at a configurable rate. Run via docker-compose
(`streaming/docker-compose.yml`) or locally against a Kafka broker.

Environment:
- ``KAFKA_BOOTSTRAP_SERVERS`` (default ``localhost:9092``)
- ``KAFKA_TOPIC``             (default ``events``)
- ``EVENT_RATE_HZ``           (default ``2``)
"""
from __future__ import annotations

import json
import os
import random
import time
import uuid
from datetime import UTC, datetime

from kafka import KafkaProducer

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
TOPIC = os.environ.get("KAFKA_TOPIC", "events")
RATE = float(os.environ.get("EVENT_RATE_HZ", "2"))

EVENT_TYPES = ["support.ticket.created", "support.ticket.updated", "docs.article.published"]
SAMPLE_TEXTS = [
    "Customer reports slow response times in the dashboard after the 3.2 release.",
    "New article: 'Integrating MongoDB Atlas Vector Search with LangChain'.",
    "Ticket escalated: authentication loop on the mobile app.",
    "Release notes: fixed race condition in checkpoint persistence.",
]


def _build_event() -> dict:
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": random.choice(EVENT_TYPES),
        "ts": datetime.now(UTC).isoformat(),
        "text": random.choice(SAMPLE_TEXTS),
        "source": "synthetic-producer",
    }


def produce(topic: str = TOPIC, bootstrap: str = BOOTSTRAP, rate_hz: float = RATE) -> None:
    """Produce events to ``topic`` forever at ``rate_hz`` messages per second."""
    producer = KafkaProducer(
        bootstrap_servers=bootstrap,
        value_serializer=lambda v: json.dumps(v).encode("utf-8"),
        acks="all",
        linger_ms=50,
    )
    interval = 1.0 / max(rate_hz, 0.1)
    print(f"[producer] sending to {bootstrap} topic={topic} at {rate_hz} Hz")
    try:
        while True:
            event = _build_event()
            producer.send(topic, event)
            print(f"[producer] sent {event['event_id']} type={event['event_type']}")
            time.sleep(interval)
    finally:
        producer.flush()
        producer.close()


if __name__ == "__main__":  # pragma: no cover
    produce()
