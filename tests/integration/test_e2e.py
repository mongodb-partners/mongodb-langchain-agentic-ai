"""E2E integration tests, gated on ATLAS_URI.

These exercise the full stack against a real Atlas cluster:
- TC-08-010: resume-from-checkpoint across two build_graph invocations (same thread_id)
- TC-08-020: stream-to-search, insert a row into `stream_events`, run the worker
             once, confirm it became searchable via the knowledge_base vector store.
- TC-08-030: LangSmith trace is emitted when LANGSMITH_TRACING=true.

All tests in this module target the `reference` pack and isolate their writes
to the ``agentic_ai_reference`` database (overridable via ``MONGODB_DB_PREFIX``)
so they never collide with the per-domain integration suite or with a user's
default `agentic_ai` database.
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _isolate_reference_pack(monkeypatch: pytest.MonkeyPatch, atlas_uri: str) -> None:
    """Pin DOMAIN=reference and MONGODB_DB=<prefix>_reference for every test in
    this module so writes land in an isolated database. Clears the Settings and
    domain-pack caches so the env change actually takes effect within the
    process. Runs for every test via ``autouse=True`` and the ``atlas_uri``
    dependency (which itself skips when ATLAS_URI is unset).
    """
    db_prefix = os.environ.get("MONGODB_DB_PREFIX", "agentic_ai")
    monkeypatch.setenv("MONGODB_URI", atlas_uri)
    monkeypatch.setenv("MONGODB_DB", f"{db_prefix}_reference")
    monkeypatch.setenv("DOMAIN", "reference")

    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()


@pytest.fixture
def thread_id() -> str:
    return f"e2e-{uuid.uuid4()}"


def test_TC_08_010_resume_from_checkpoint(atlas_uri: str, thread_id: str) -> None:
    """Two invocations on the same thread_id must share state (the second sees prior messages)."""
    os.environ["MONGODB_URI"] = atlas_uri
    from agentic_ai import config

    config.get_settings.cache_clear()
    from agentic_ai.graph import build_graph
    from agentic_ai.persistence.indexes import ensure_indexes

    domain = config.get_settings().domain
    ensure_indexes(db_name=config.get_settings().mongodb_db)

    graph = build_graph(domain)
    cfg = {"configurable": {"thread_id": thread_id, "user_id": "e2e-user", "domain": domain}}
    graph.invoke(
        {"messages": [HumanMessage(content="Remember: my favorite color is teal.")], "hop_count": 0,
         "user_id": "e2e-user"},
        config=cfg,
    )

    # Same thread_id → state is loaded from MongoDBSaver
    state = graph.get_state(cfg).values
    assert any(isinstance(m, HumanMessage) and "teal" in m.content for m in state.get("messages", []))


def test_TC_08_020_stream_to_search(atlas_uri: str, atlas_client) -> None:
    """An insert into stream_events propagates through the worker into the knowledge base."""
    import threading

    os.environ["MONGODB_URI"] = atlas_uri
    from agentic_ai import config

    config.get_settings.cache_clear()
    from agentic_ai.ingestion.stream_worker import run_once
    from agentic_ai.persistence.indexes import ensure_indexes
    from agentic_ai.persistence.vector_store import build_vector_store

    ensure_indexes()

    db = atlas_client[config.get_settings().mongodb_db]
    marker = f"e2e-stream-marker-{uuid.uuid4()}"

    # Change streams only emit events that occur AFTER ``.watch()`` opens, so we
    # schedule the insert from a background thread a moment after run_once starts.
    def _delayed_insert() -> None:
        time.sleep(2)
        db[config.get_settings().stream_events_collection].insert_one(
            {"text": f"The secret phrase is {marker}.", "source": "e2e", "ts": time.time()}
        )

    threading.Thread(target=_delayed_insert, daemon=True).start()

    run_once(max_events=1)

    # Atlas vector search is eventually consistent — poll up to ~30s for the
    # new chunk to become searchable rather than sleeping blindly.
    vs = build_vector_store()
    deadline = time.time() + 30.0
    hits: list[Any] = []
    while time.time() < deadline:
        hits = vs.similarity_search(marker, k=5)
        if any(marker in h.page_content for h in hits):
            break
        time.sleep(2)
    assert any(marker in h.page_content for h in hits)


def test_TC_08_030_langsmith_trace_emitted(
    atlas_uri: str, atlas_client, thread_id: str
) -> None:
    """When LANGSMITH_TRACING=true, graph.invoke produces at least one run in LangSmith."""
    if not os.environ.get("LANGSMITH_API_KEY"):
        pytest.skip("LANGSMITH_API_KEY not set")
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["MONGODB_URI"] = atlas_uri

    from langsmith import Client

    from agentic_ai import config

    config.get_settings.cache_clear()
    from agentic_ai.graph import build_graph

    # Clear the semantic LLM cache so prior runs don't short-circuit the
    # supervisor via a 0.9-threshold similarity hit.
    db = atlas_client[config.get_settings().mongodb_db]
    db[config.get_settings().llm_cache_collection].delete_many({})

    domain = config.get_settings().domain
    graph = build_graph(domain)
    cfg = {"configurable": {"thread_id": thread_id, "user_id": "e2e-trace", "domain": domain}}
    result = graph.invoke(
        {"messages": [HumanMessage(content="What is 2+2?")], "hop_count": 0, "user_id": "e2e-trace"},
        config=cfg,
    )
    assert any(isinstance(m, AIMessage) for m in result.get("messages", []))

    # Give LangSmith a moment to persist the trace
    time.sleep(3)
    client = Client()
    project = config.get_settings().langsmith_project
    runs = list(client.list_runs(project_name=project, limit=5))
    assert len(runs) >= 1
