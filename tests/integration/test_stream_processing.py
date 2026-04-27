"""Atlas Stream Processing end-to-end integration test (sub-phase 9).

TC-09-020 proves the full Kafka → Atlas Stream Processing → stream_events →
knowledge_base flow against live infrastructure. Gated on:

  - ATLAS_URI                  (existing; target Atlas cluster)
  - ASP_URI                    (new; Atlas Stream Processing instance)
  - KAFKA_BOOTSTRAP_SERVERS    (new; defaulted by the fixture)
  - VOYAGE_API_KEY             (existing; embeddings client)

Flow:
  1. register a test-scoped stream processor on the ASP instance using the
     canonical `$source → $tumblingWindow → $merge` pipeline
  2. produce one Kafka event carrying a unique marker onto the `events` topic
  3. run ``stream_worker.run_once(max_events=1)`` to drain the single event
     from the ``stream_events`` change stream into ``knowledge_base``
  4. poll ``vs.similarity_search(marker, k=5)`` for up to 60 s
  5. tear down the stream processor in a ``finally`` block (REQ-E-005)
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

pytestmark = pytest.mark.integration

PROCESSOR_NAME = "agentic_ai_events_to_atlas_test"
KAFKA_TOPIC = "events"


def _produce_one(bootstrap: str, topic: str, marker: str) -> None:
    """Publish a single event carrying ``marker`` in the text field."""
    from kafka import KafkaProducer

    producer = KafkaProducer(
        bootstrap_servers=bootstrap,
        value_serializer=lambda v: json.dumps(v).encode("utf-8"),
        acks="all",
        linger_ms=10,
    )
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": f"e2e.asp.{marker}",
        "ts": datetime.now(UTC).isoformat(),
        "text": f"The ASP end-to-end marker is {marker}.",
        "source": "e2e-asp",
    }
    try:
        producer.send(topic, event).get(timeout=10)
        producer.flush()
    finally:
        producer.close()


def test_TC_09_020_kafka_to_kb_via_asp(
    atlas_uri: str, atlas_client, asp_uri: str, kafka_bootstrap: str
) -> None:
    """Kafka → ASP → stream_events → knowledge_base, end-to-end."""
    os.environ["MONGODB_URI"] = atlas_uri
    from agentic_ai import config

    config.get_settings.cache_clear()
    from agentic_ai.ingestion import asp
    from agentic_ai.ingestion.stream_worker import run_once
    from agentic_ai.persistence.indexes import ensure_indexes
    from agentic_ai.persistence.vector_store import build_vector_store

    ensure_indexes()

    s = config.get_settings()
    marker = f"asp-marker-{uuid.uuid4()}"
    spec = asp.default_pipeline_spec(
        kafka_topic=KAFKA_TOPIC,
        atlas_db=s.mongodb_db,
        atlas_coll=s.stream_events_collection,
    )

    # Register the stream processor BEFORE producing the event so ASP is the
    # thing consuming from Kafka (not just a direct insert). The `finally`
    # block guarantees cleanup even if any assertion trips.
    asp.register_pipeline(asp_uri, pipeline_name=PROCESSOR_NAME, pipeline_spec=spec)
    try:
        # Produce the event from a background thread a moment after run_once
        # opens its change-stream cursor. The ASP tumbling window is 10s, so
        # allow at least that long for the $merge to land in stream_events.
        def _delayed_produce() -> None:
            time.sleep(3)
            _produce_one(kafka_bootstrap, KAFKA_TOPIC, marker)

        threading.Thread(target=_delayed_produce, daemon=True).start()

        # max_events=1 drains exactly one change-stream event, then exits.
        # The tumbling window emits up to ~10s after the Kafka message, so
        # run_once needs to block on its cursor for that long. We rely on
        # the change stream blocking call to wait; a watchdog thread aborts
        # the test if we get stuck past 90s.
        result: dict[str, Any] = {}

        def _run_worker() -> None:
            try:
                result["processed"] = run_once(max_events=1)
            except Exception as exc:  # pragma: no cover — surface in main thread
                result["error"] = exc

        worker = threading.Thread(target=_run_worker, daemon=True)
        worker.start()
        worker.join(timeout=90)
        assert not worker.is_alive(), "stream worker did not process the ASP event within 90s"
        if "error" in result:
            raise AssertionError(f"stream worker failed: {result['error']}") from result["error"]
        assert result.get("processed", 0) >= 1, "worker processed zero events from stream_events"

        # Poll knowledge_base for up to 60 s (Atlas Search indexes are
        # eventually consistent).
        vs = build_vector_store()
        deadline = time.time() + 60.0
        hits: list[Any] = []
        while time.time() < deadline:
            hits = vs.similarity_search(marker, k=5)
            if any(marker in h.page_content for h in hits):
                break
            time.sleep(2)
        assert any(marker in h.page_content for h in hits), (
            f"marker {marker!r} never became searchable in knowledge_base"
        )
    finally:
        # REQ-E-005: tear down the test-scoped processor unconditionally.
        asp.stop_pipeline(asp_uri, PROCESSOR_NAME)
