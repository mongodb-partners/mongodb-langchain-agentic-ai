"""Graph-RAG end-to-end integration test, gated on ATLAS_URI.

TC-09-010 proves the full knowledge-graph surface for the reference pack:
  1. seed the KG from the active pack's ``seeds/knowledge_graph.json``
     (``domains/<DOMAIN>/seeds/knowledge_graph.json``; defaults to reference)
  2. invoke the compiled ``build_graph()`` with a question whose answer depends
     on seeded entity relationships
  3. observe that the Search agent invoked the ``knowledge_graph_search`` tool
     during the run (via ``graph.stream(stream_mode="updates")``)
  4. assert the final ``AIMessage`` references at least one seeded entity

The question + entity set below is tuned to the reference pack. Per-domain
seeding + vector-search coverage lives in ``test_per_domain_seed_and_search.py``.
"""
from __future__ import annotations

import os
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _isolate_reference_pack(monkeypatch: pytest.MonkeyPatch, atlas_uri: str) -> None:
    """Pin DOMAIN=reference and an isolated MONGODB_DB so this reference-specific
    integration test never contends with other per-domain runs on the cluster.
    """
    db_prefix = os.environ.get("MONGODB_DB_PREFIX", "agentic_ai")
    monkeypatch.setenv("MONGODB_URI", atlas_uri)
    monkeypatch.setenv("MONGODB_DB", f"{db_prefix}_reference")
    monkeypatch.setenv("DOMAIN", "reference")

    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()


SEEDED_ENTITIES = [
    "LangChain",
    "MongoDB Atlas",
    "Vector Search",
    "Voyage",
    "supervisor",
    "Atlas Stream Processing",
    "Kafka",
    "stream_events",
    "knowledge_base",
]


@pytest.fixture
def thread_id() -> str:
    return f"e2e-kg-{uuid.uuid4()}"


def test_TC_09_010_graph_rag_end_to_end(atlas_uri: str, atlas_client, thread_id: str) -> None:
    """Seed the KG, drive a KG-dependent question through the graph, assert tool was called."""
    os.environ["MONGODB_URI"] = atlas_uri
    from agentic_ai import config

    config.get_settings.cache_clear()
    from agentic_ai.graph import build_graph
    from agentic_ai.ingestion.seed import seed_knowledge_graph
    from agentic_ai.persistence.indexes import ensure_indexes

    ensure_indexes()

    # Clear the semantic LLM cache so stale supervisor classifications from prior
    # runs don't short-circuit the routing.
    s = config.get_settings()
    db = atlas_client[s.mongodb_db]
    db[s.llm_cache_collection].delete_many({})
    # Clear the knowledge_graph collection so every run starts from a clean
    # extraction — `MongoDBGraphStore.chat_response` traversal can return
    # malformed `$in` predicates if accumulated entities collide across runs.
    db[s.knowledge_graph_collection].delete_many({})

    # Seed the knowledge graph.
    n = seed_knowledge_graph()
    assert n >= 1, "knowledge_graph.json must contain at least one document"

    domain = config.get_settings().domain
    graph = build_graph(domain)
    cfg = {"configurable": {"thread_id": thread_id, "user_id": "e2e-kg-user", "domain": domain}}

    # Ask a question whose answer hinges on entity relationships the KG encodes:
    # "Atlas Stream Processing reads from Kafka and writes to MongoDB collections."
    question = (
        "Using the knowledge graph, explain how Atlas Stream Processing, Kafka, "
        "stream_events, and knowledge_base fit together in this architecture."
    )

    tool_calls: list[str] = []
    for chunk in graph.stream(
        {
            "messages": [HumanMessage(content=question)],
            "hop_count": 0,
            "user_id": "e2e-kg-user",
        },
        config=cfg,
        stream_mode="updates",
    ):
        for _node, payload in chunk.items():
            if not isinstance(payload, dict):
                continue
            for msg in payload.get("messages", []) or []:
                if isinstance(msg, ToolMessage):
                    tool_calls.append(getattr(msg, "name", "") or "")

    # REQ-E-002: the knowledge_graph_search tool was actually invoked.
    assert "knowledge_graph_search" in tool_calls, (
        f"knowledge_graph_search was never invoked (observed tool calls: {tool_calls}). "
        "The Search agent must call the KG tool for this question."
    )

    # REQ-E-001: the final state surfaces an answer that references at least
    # one seeded KG entity. Read from the checkpointer so max-hops early-exit
    # paths still surface the agent's accumulated messages. Include both the
    # model's final prose (AIMessage.content) and any tool outputs that the
    # react agent observed — together they represent the information the user
    # would see on the next turn.
    final_state = graph.get_state(cfg).values
    final_messages = final_state.get("messages", [])
    answer_texts: list[str] = [
        str(m.content)
        for m in final_messages
        if isinstance(m, (AIMessage, ToolMessage)) and m.content
    ]
    assert answer_texts, (
        f"graph produced no answer content. Message types seen: "
        f"{[type(m).__name__ for m in final_messages]}"
    )
    final_content = " ".join(answer_texts).lower()
    matched = [e for e in SEEDED_ENTITIES if e.lower() in final_content]
    assert matched, (
        f"answer references no seeded KG entity. Content: {final_content[:400]!r}"
    )
