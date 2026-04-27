"""Unit tests: Tool layer."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest


def test_TC_04_010_kb_search_returns_dicts(clear_config_cache, monkeypatch) -> None:
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    class _FakeVS:
        def similarity_search(self, query: str, k: int = 4, **_: Any) -> list[Document]:
            return [
                Document(page_content="alpha", metadata={"source": "a"}),
                Document(page_content="beta", metadata={"source": "b"}),
            ]

    # Identity reranker keeps the existing ordering so this test stays focused on
    # the dict-shaping contract of knowledge_base_search.
    fake_reranker = MagicMock()
    fake_reranker.compress_documents.side_effect = lambda docs, _q: docs
    monkeypatch.setattr(kbs, "_vector_store", lambda *_a, **_k: _FakeVS())
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)
    out = kbs.knowledge_base_search.invoke({"query": "anything", "k": 2})
    assert len(out) == 2
    assert out[0] == {"text": "alpha", "metadata": {"source": "a"}}


def _identity_rerank(docs, _q):
    return docs


def test_TC_04_014_kb_search_forwards_pre_filter(clear_config_cache, monkeypatch) -> None:
    """When ``source`` is provided, ``knowledge_base_search`` must forward a
    ``pre_filter`` on ``metadata.source`` so Atlas ``$vectorSearch`` narrows
    candidates server-side — not client-side on already-ranked results."""
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    captured: dict[str, Any] = {}

    class _FakeVS:
        def similarity_search(self, query: str, **kwargs: Any) -> list[Document]:
            captured.update(kwargs)
            return [Document(page_content="ok", metadata={"source": "runbook"})]

    monkeypatch.setattr(kbs, "_vector_store", lambda *_a, **_k: _FakeVS())
    fake_reranker = MagicMock()
    fake_reranker.compress_documents.side_effect = _identity_rerank
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)
    out = kbs.knowledge_base_search.invoke(
        {"query": "disk full", "k": 2, "source": "runbook"}
    )

    assert out == [{"text": "ok", "metadata": {"source": "runbook"}}]
    assert captured.get("pre_filter") == {"metadata.source": {"$eq": "runbook"}}
    # fetch_k = max(k*3, k) = 6 so the reranker has candidates to reorder.
    assert captured.get("k") == 6


def test_TC_04_015_kb_search_omits_pre_filter_when_source_absent(
    clear_config_cache, monkeypatch
) -> None:
    """Default call path (no ``source``) must not pass an empty pre_filter — Atlas
    treats any pre_filter as a candidate-narrowing predicate."""
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    captured: dict[str, Any] = {}

    class _FakeVS:
        def similarity_search(self, query: str, **kwargs: Any) -> list[Document]:
            captured.update(kwargs)
            return []

    monkeypatch.setattr(kbs, "_vector_store", lambda *_a, **_k: _FakeVS())
    fake_reranker = MagicMock()
    fake_reranker.compress_documents.side_effect = _identity_rerank
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)
    kbs.knowledge_base_search.invoke({"query": "disk full"})
    assert "pre_filter" not in captured


def test_TC_04_011_hybrid_rrf_retriever(clear_config_cache, monkeypatch) -> None:
    """``knowledge_base_hybrid_search`` must route queries through
    ``MongoDBAtlasHybridSearchRetriever`` (RRF over vector + Atlas $search).

    Fulfils REQ-053 — previously traced to a non-existent TC-04-011.
    """
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    captured: dict[str, Any] = {}

    class _FakeHybrid:
        def invoke(self, query: str) -> list[Document]:
            captured["query"] = query
            return [
                Document(page_content="vec+text match", metadata={"source": "h"}),
            ]

    monkeypatch.setattr(kbs, "_hybrid_retriever", lambda *_a, **_k: _FakeHybrid())
    fake_reranker = MagicMock()
    fake_reranker.compress_documents.side_effect = _identity_rerank
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)
    out = kbs.knowledge_base_hybrid_search.invoke({"query": "atlas vector search"})

    assert captured["query"] == "atlas vector search"
    assert out == [{"text": "vec+text match", "metadata": {"source": "h"}}]


def test_TC_04_012_hybrid_retriever_uses_mongodb_class(clear_config_cache) -> None:
    """The retriever factory must construct the official
    ``MongoDBAtlasHybridSearchRetriever`` — not a home-grown hybrid emulation."""
    from unittest.mock import patch

    from agentic_ai.tools.knowledge_base_search import build_hybrid_retriever

    with patch("agentic_ai.tools.knowledge_base_search._vector_store") as vs, patch(
        "langchain_mongodb.retrievers.MongoDBAtlasHybridSearchRetriever"
    ) as hyb:
        vs.return_value = object()
        build_hybrid_retriever.cache_clear()
        build_hybrid_retriever()
        hyb.assert_called_once()
        _, kwargs = hyb.call_args
        assert kwargs["search_index_name"] == "search_index"


def test_TC_04_013_search_agent_binds_hybrid_tool(clear_config_cache) -> None:
    """``search_agent`` must bind the hybrid tool alongside the pure-vector one.

    The agent imports the per-domain tool factory ``make_kb_search_tools``
    which produces both the pure-vector and hybrid tool as a tuple. The source
    assertion targets that factory; a separate assertion confirms the
    module-level default pair is a callable ``@tool``.
    """
    from agentic_ai.agents import search_agent as sa
    from agentic_ai.tools.knowledge_base_search import (
        knowledge_base_hybrid_search,
        make_kb_search_tools,
    )

    # Read the module source rather than invoking the agent (avoids building a real LLM).
    src = Path(sa.__file__).read_text()
    assert "make_kb_search_tools" in src, (
        "search_agent must wire tools through the per-domain make_kb_search_tools factory"
    )
    # And the returned hybrid tool must be a bona-fide @tool with invoke().
    assert hasattr(knowledge_base_hybrid_search, "invoke")
    _kb_search, kb_hybrid = make_kb_search_tools(None)
    assert hasattr(kb_hybrid, "invoke")


def test_TC_04_050_data_agent_uses_dedicated_uri_when_set(
    clear_config_cache, monkeypatch
) -> None:
    """When ``DATA_AGENT_MONGODB_URI`` is set, the toolkit's connection string must
    come from that URI — enabling the ``agentic_ai_dataagent`` RBAC split documented
    in docs/operators/rbac-example.md rather than reusing the runtime's shared credential.
    """
    from unittest.mock import patch

    monkeypatch.setenv("MONGODB_URI", "mongodb+srv://app@cluster/agentic_ai")
    monkeypatch.setenv("DATA_AGENT_MONGODB_URI", "mongodb+srv://dataagent@cluster/agentic_ai")
    monkeypatch.setenv("VOYAGE_API_KEY", "sk-voyage-test")

    from agentic_ai import config

    config.get_settings.cache_clear()

    with patch("agentic_ai.tools.database_toolkit.MongoDBDatabase") as mdb:
        from agentic_ai.tools.database_toolkit import _database

        _database.cache_clear()
        _database()
        _, kwargs = mdb.from_connection_string.call_args
        assert kwargs["connection_string"] == "mongodb+srv://dataagent@cluster/agentic_ai"


def test_TC_04_051_data_agent_falls_back_to_mongodb_uri(
    clear_config_cache, monkeypatch
) -> None:
    """When ``DATA_AGENT_MONGODB_URI`` is unset, the toolkit falls back to the
    shared ``MONGODB_URI`` — preserving the out-of-the-box single-credential path."""
    from unittest.mock import patch

    monkeypatch.setenv("MONGODB_URI", "mongodb+srv://app@cluster/agentic_ai")
    monkeypatch.delenv("DATA_AGENT_MONGODB_URI", raising=False)
    monkeypatch.setenv("VOYAGE_API_KEY", "sk-voyage-test")

    from agentic_ai import config

    config.get_settings.cache_clear()

    with patch("agentic_ai.tools.database_toolkit.MongoDBDatabase") as mdb:
        from agentic_ai.tools.database_toolkit import _database

        _database.cache_clear()
        _database()
        _, kwargs = mdb.from_connection_string.call_args
        assert kwargs["connection_string"] == "mongodb+srv://app@cluster/agentic_ai"


def test_TC_04_030_toolkit_instantiated(clear_config_cache) -> None:
    """``MongoDBDatabaseToolkit`` must be instantiated with ``db=`` and ``llm=`` — the
    single-call seam that proves we delegate to the official toolkit rather than
    hand-rolling NL→MQL translation."""
    from unittest.mock import patch

    with patch("agentic_ai.tools.database_toolkit.MongoDBDatabaseToolkit") as tk, patch(
        "agentic_ai.tools.database_toolkit._database"
    ) as db, patch("agentic_ai.tools.database_toolkit.get_llm") as gl:
        db.return_value = object()
        gl.return_value = object()
        from agentic_ai.tools.database_toolkit import _toolkit

        _toolkit.cache_clear()
        _toolkit()
        tk.assert_called_once()
        _, kwargs = tk.call_args
        assert kwargs["db"] is db.return_value
        assert kwargs["llm"] is gl.return_value


def test_TC_04_031_data_agent_binds_toolkit_tools() -> None:
    """``data_agent`` must route through :func:`get_data_tools` so every toolkit
    tool is wrapped with the safety layer — not bind raw toolkit tools directly."""
    from agentic_ai.agents import data_agent as da

    src = Path(da.__file__).read_text()
    assert "get_data_tools" in src, (
        "data_agent must bind the safety-wrapped toolkit tools via get_data_tools()"
    )


def test_TC_04_033_destructive_op_refused() -> None:
    from agentic_ai.tools.database_toolkit import QueryRefusedError, enforce_safety

    with pytest.raises(QueryRefusedError, match="destructive"):
        enforce_safety(
            "orders",
            json.dumps([{"$match": {"x": 1}}, {"$out": "stolen_data"}]),
            {"orders"},
        )


def test_TC_04_040_underscore_prefix_blocked() -> None:
    from agentic_ai.tools.database_toolkit import QueryRefusedError, enforce_safety

    with pytest.raises(QueryRefusedError, match="underscore"):
        enforce_safety("_system", json.dumps([{"$match": {}}]), {"_system"})


def test_TC_04_EC_006_limit_injected_when_absent() -> None:
    from agentic_ai.tools.database_toolkit import DEFAULT_PIPELINE_LIMIT, enforce_safety

    safe = enforce_safety("orders", json.dumps([{"$match": {"a": 1}}]), {"orders"})
    stages = json.loads(safe)
    assert stages[-1] == {"$limit": DEFAULT_PIPELINE_LIMIT}


def test_TC_04_limit_not_duplicated() -> None:
    from agentic_ai.tools.database_toolkit import enforce_safety

    original = json.dumps([{"$match": {}}, {"$limit": 10}])
    safe = enforce_safety("orders", original, {"orders"})
    stages = json.loads(safe)
    assert sum(1 for s in stages if "$limit" in s) == 1


def test_TC_04_allow_list_enforced() -> None:
    from agentic_ai.tools.database_toolkit import QueryRefusedError, enforce_safety

    with pytest.raises(QueryRefusedError, match="disallowed"):
        enforce_safety("not_in_list", json.dumps([{"$match": {}}]), {"orders"})


def test_TC_04_046_safe_wrapper_preserves_inner_args_schema() -> None:
    """Regression: the wrapper must propagate ``args_schema`` from the inner
    tool so LangGraph's react agent generates tool calls matching the inner's
    parameter shape. Without this, Bedrock emits ``{args: "..."}`` and the
    inner's ``_run(collection=..., query=...)`` signature rejects the call.
    """
    from langchain_core.tools import BaseTool
    from pydantic import BaseModel

    from agentic_ai.tools import database_toolkit as dbt

    class _InnerInput(BaseModel):
        collection: str
        query: str

    class _Inner(BaseTool):
        name: str = "query_mongo"
        description: str = "run query"
        args_schema: type[BaseModel] = _InnerInput

        def _run(self, *args, **kwargs):
            return "ran"

    wrapped = dbt._SafeToolWrapper(inner=_Inner(), allow_list={"orders"})
    assert wrapped.args_schema is _InnerInput


def test_TC_E_020_allow_list_from_active_pack(
    clear_config_cache, monkeypatch, tmp_path
) -> None:
    """REQ-E-020: `_SafeToolWrapper.allow_list` defaults to active pack's allow_list."""
    from textwrap import dedent
    name = "pt"
    (tmp_path / name / "seeds").mkdir(parents=True)
    (tmp_path / name / "pack.yaml").write_text(dedent(
        """
        name: pt
        description: test
        allow_list:
          - alpha
          - beta
        """
    ), encoding="utf-8")
    (tmp_path / name / "prompts.py").write_text(
        "\n".join(
            f'{c} = "x"'
            for c in (
                "SUPERVISOR_PROMPT",
                "REASONING_PROMPT",
                "DATA_PROMPT",
                "SEARCH_PROMPT",
                "WRITING_PROMPT",
            )
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DOMAINS_ROOT", str(tmp_path))
    monkeypatch.setenv("DOMAIN", name)

    from langchain_core.tools import BaseTool

    from agentic_ai import config, domain_pack
    from agentic_ai.tools import database_toolkit as dbt

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    class _Inner(BaseTool):
        name: str = "t"
        description: str = "d"

        def _run(self, *args, **kwargs):
            return "ok"

    # Build wrappers via the public API path
    fake_tk = MagicMock()
    fake_tk.get_tools.return_value = [_Inner()]
    dbt._toolkit.cache_clear()
    from unittest.mock import patch

    with patch("agentic_ai.tools.database_toolkit._toolkit", return_value=fake_tk):
        tools = dbt.get_data_tools()

    assert tools[0].allow_list == {"alpha", "beta"}


def test_TC_E_021_empty_allow_list_refuses_all(
    clear_config_cache, monkeypatch, tmp_path
) -> None:
    """REQ-E-021: pack with empty allow_list causes every query to be refused."""
    from textwrap import dedent
    name = "pempty"
    (tmp_path / name / "seeds").mkdir(parents=True)
    (tmp_path / name / "pack.yaml").write_text(dedent(
        """
        name: pempty
        description: test
        allow_list: []
        """
    ), encoding="utf-8")
    (tmp_path / name / "prompts.py").write_text(
        "\n".join(
            f'{c} = "x"'
            for c in (
                "SUPERVISOR_PROMPT",
                "REASONING_PROMPT",
                "DATA_PROMPT",
                "SEARCH_PROMPT",
                "WRITING_PROMPT",
            )
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DOMAINS_ROOT", str(tmp_path))
    monkeypatch.setenv("DOMAIN", name)

    from langchain_core.tools import BaseTool

    from agentic_ai import config, domain_pack
    from agentic_ai.tools import database_toolkit as dbt

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    class _Inner(BaseTool):
        name: str = "t"
        description: str = "d"

        def _run(self, *args, **kwargs):
            return "inner-ran"

    fake_tk = MagicMock()
    fake_tk.get_tools.return_value = [_Inner()]
    dbt._toolkit.cache_clear()
    from unittest.mock import patch

    with patch("agentic_ai.tools.database_toolkit._toolkit", return_value=fake_tk):
        tools = dbt.get_data_tools()

    # Any collection is refused
    result = tools[0]._run(query=json.dumps([{"$match": {}}]), collection="orders")
    assert isinstance(result, str) and result.startswith("QUERY REFUSED")
    assert "no collections are allowed" in result or "allow-list" in result


def test_TC_04_keyword_destructive_blocked() -> None:
    from agentic_ai.tools.database_toolkit import QueryRefusedError, enforce_safety

    with pytest.raises(QueryRefusedError, match="destructive"):
        enforce_safety(
            "orders",
            json.dumps([{"$match": {"drop": 1}}]),  # contains "drop" keyword
            {"orders"},
        )


def test_TC_04_041_enforce_safety_leaves_unparsable_pipeline_alone() -> None:
    """A pipeline that is not valid JSON is returned verbatim (no implicit $limit).

    Covers the ``JSONDecodeError`` fallback branch in ``enforce_safety``.
    """
    from agentic_ai.tools.database_toolkit import enforce_safety

    raw = "not-json"
    assert enforce_safety("orders", raw, {"orders"}) == raw


def test_TC_04_042_get_data_tools_wraps_each_toolkit_tool() -> None:
    """Each tool returned by the toolkit must be wrapped in ``_SafeToolWrapper``."""
    from unittest.mock import patch

    from langchain_core.tools import BaseTool

    class _Inner(BaseTool):
        name: str = "inner"
        description: str = "desc"

        def _run(self, *args, **kwargs):
            return "ok"

    inner_a = _Inner()
    inner_b = _Inner()
    fake_toolkit = MagicMock()
    fake_toolkit.get_tools.return_value = [inner_a, inner_b]

    from agentic_ai.tools import database_toolkit as dbt

    dbt._toolkit.cache_clear()
    with patch("agentic_ai.tools.database_toolkit._toolkit", return_value=fake_toolkit):
        tools = dbt.get_data_tools()

    assert len(tools) == 2
    assert all(isinstance(t, dbt._SafeToolWrapper) for t in tools)
    # Names/descriptions propagate from inner; description is annotated.
    assert tools[0].name == "inner"
    assert "safety-wrapped" in tools[0].description


def test_TC_04_043_safe_wrapper_refuses_unsafe_and_runs_safe() -> None:
    """The SafeToolWrapper short-circuits on refusal and forwards safe queries to the inner tool."""
    from langchain_core.tools import BaseTool

    from agentic_ai.tools import database_toolkit as dbt

    captured: dict = {}

    class _Inner(BaseTool):
        name: str = "query_tool"
        description: str = "runs a query"

        def _run(self, *args, **kwargs):
            captured.clear()
            captured.update(kwargs)
            return "ran"

    inner = _Inner()
    wrapped = dbt._SafeToolWrapper(inner=inner, allow_list={"orders"})

    # Unsafe pipeline → refused string, inner never invoked
    result = wrapped._run(
        query=json.dumps([{"$out": "leak"}]), collection="orders"
    )
    assert isinstance(result, str) and result.startswith("QUERY REFUSED")
    assert captured == {}

    # Safe pipeline → inner invoked; $limit injected
    out = wrapped._run(
        query=json.dumps([{"$match": {"ok": 1}}]), collection="orders"
    )
    assert out == "ran"
    stages = json.loads(captured["query"])
    assert stages[-1] == {"$limit": dbt.DEFAULT_PIPELINE_LIMIT}


def test_TC_04_044_safe_wrapper_arun_delegates_to_run() -> None:
    """Async path must route through sync ``_run`` — the safety logic lives in one place."""
    import asyncio

    from langchain_core.tools import BaseTool

    from agentic_ai.tools import database_toolkit as dbt

    class _Inner(BaseTool):
        name: str = "t"
        description: str = "d"

        def _run(self, *args, **kwargs):
            return "sync-result"

    wrapped = dbt._SafeToolWrapper(inner=_Inner(), allow_list={"orders"})
    result = asyncio.new_event_loop().run_until_complete(
        wrapped._arun(query=json.dumps([{"$match": {}}]), collection="orders")
    )
    assert result == "sync-result"


def test_TC_04_045_safe_wrapper_handles_pipeline_kwarg_and_positional() -> None:
    """The wrapper must normalize ``pipeline=...`` and positional-arg pipelines the same way."""
    from langchain_core.tools import BaseTool

    from agentic_ai.tools import database_toolkit as dbt

    captured: dict = {"args": (), "kwargs": {}}

    class _Inner(BaseTool):
        name: str = "t"
        description: str = "d"

        def _run(self, *args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = dict(kwargs)
            return "ok"

    wrapped = dbt._SafeToolWrapper(inner=_Inner(), allow_list={"orders"})

    wrapped._run(pipeline=json.dumps([{"$match": {}}]), collection="orders")
    stages = json.loads(captured["kwargs"]["pipeline"])
    assert stages[-1] == {"$limit": dbt.DEFAULT_PIPELINE_LIMIT}

    captured["args"] = ()
    captured["kwargs"] = {}
    wrapped._run(json.dumps([{"$match": {}}]), collection="orders")
    stages = json.loads(captured["args"][0])
    assert stages[-1] == {"$limit": dbt.DEFAULT_PIPELINE_LIMIT}


def test_TC_04_070_kb_hybrid_retriever_indirection(clear_config_cache, monkeypatch) -> None:
    """``_hybrid_retriever`` must defer to ``build_hybrid_retriever`` (cacheable indirection)."""
    from agentic_ai.tools import knowledge_base_search as kbs

    sentinel = object()
    monkeypatch.setattr(kbs, "build_hybrid_retriever", lambda *_a, **_k: sentinel)
    assert kbs._hybrid_retriever() is sentinel


def test_TC_04_071_kb_vector_store_indirection(clear_config_cache) -> None:
    """``_vector_store`` caches ``build_vector_store``."""
    from unittest.mock import patch

    from agentic_ai.tools import knowledge_base_search as kbs

    kbs._vector_store.cache_clear()
    with patch(
        "agentic_ai.tools.knowledge_base_search.build_vector_store"
    ) as bvs:
        bvs.return_value = object()
        a = kbs._vector_store()
        b = kbs._vector_store()
    assert a is b
    kbs._vector_store.cache_clear()


def test_TC_04_072_kg_tool_delegates_to_graph_store(clear_config_cache) -> None:
    """``knowledge_graph_search`` must call ``build_graph_store().chat_response(query)``
    and return the response content."""
    from unittest.mock import patch

    from agentic_ai.tools import knowledge_graph_search as kgs

    class _Reply:
        content = "graph-answer"

    fake_store = MagicMock()
    fake_store.chat_response.return_value = _Reply()

    kgs._graph_store.cache_clear()
    with patch(
        "agentic_ai.tools.knowledge_graph_search.build_graph_store", return_value=fake_store
    ):
        out = kgs.knowledge_graph_search.invoke({"query": "who knows whom?"})

    assert out == "graph-answer"
    fake_store.chat_response.assert_called_once_with("who knows whom?")
    kgs._graph_store.cache_clear()


def test_TC_04_016_kb_search_reranks_and_trims_to_k(
    clear_config_cache, monkeypatch
) -> None:
    """``knowledge_base_search`` must forward retrieved docs to ``VoyageAIRerank`` and
    return the reranker's top-``k`` ordering — not the vector-store order."""
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    vec_docs = [
        Document(page_content="low", metadata={"source": "a"}),
        Document(page_content="mid", metadata={"source": "b"}),
        Document(page_content="high", metadata={"source": "c"}),
    ]

    class _FakeVS:
        def similarity_search(self, query: str, k: int = 4, **_: Any) -> list[Document]:
            return list(vec_docs)

    captured: dict[str, Any] = {}

    def _rerank(docs, query):
        captured["query"] = query
        captured["docs"] = list(docs)
        # Reranker reverses order to prove the reordering path is used.
        return list(reversed(docs))

    fake_reranker = MagicMock()
    fake_reranker.compress_documents.side_effect = _rerank

    monkeypatch.setattr(kbs, "_vector_store", lambda *_a, **_k: _FakeVS())
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)

    out = kbs.knowledge_base_search.invoke({"query": "q", "k": 2})

    assert captured["query"] == "q"
    # Reranker saw candidates from the vector store (fetch_k >= k).
    assert len(captured["docs"]) == 3
    # Returned: top 2 of the reversed order ("high", "mid").
    assert [d["text"] for d in out] == ["high", "mid"]


def test_TC_04_017_kb_search_falls_back_on_reranker_error(
    clear_config_cache, monkeypatch
) -> None:
    """A reranker failure must not fail the turn — fall back to vector order, trimmed to k."""
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    class _FakeVS:
        def similarity_search(self, query: str, k: int = 4, **_: Any) -> list[Document]:
            return [
                Document(page_content="a", metadata={}),
                Document(page_content="b", metadata={}),
                Document(page_content="c", metadata={}),
            ]

    failing = MagicMock()
    failing.compress_documents.side_effect = RuntimeError("rerank down")

    monkeypatch.setattr(kbs, "_vector_store", lambda *_a, **_k: _FakeVS())
    monkeypatch.setattr(kbs, "get_reranker", lambda: failing)

    out = kbs.knowledge_base_search.invoke({"query": "q", "k": 2})
    assert [d["text"] for d in out] == ["a", "b"]


def test_TC_04_018_kb_search_skips_rerank_on_empty(
    clear_config_cache, monkeypatch
) -> None:
    """When the vector store returns zero docs the reranker must not be called."""
    from agentic_ai.tools import knowledge_base_search as kbs

    class _FakeVS:
        def similarity_search(self, query: str, k: int = 4, **_: Any) -> list:
            return []

    fake_reranker = MagicMock()
    monkeypatch.setattr(kbs, "_vector_store", lambda *_a, **_k: _FakeVS())
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)

    out = kbs.knowledge_base_search.invoke({"query": "q"})
    # Empty-hit path returns a single marker row (was: empty list). The marker
    # is load-bearing: langchain-aws's Bedrock Anthropic adapter substitutes a
    # placeholder "." text block when a tool_result has empty content, which
    # then orphans the paired tool_use and tanks the whole agent turn. The KB
    # tool explicitly returns a non-empty no-hit row so downstream tool_result
    # blocks never go through that degenerate path.
    assert out == [{"text": "No matching documents in the knowledge base.", "metadata": {}}]
    fake_reranker.compress_documents.assert_not_called()


def test_TC_04_019_hybrid_search_uses_rerank(clear_config_cache, monkeypatch) -> None:
    """``knowledge_base_hybrid_search`` must also reorder through the Voyage reranker."""
    from langchain_core.documents import Document

    from agentic_ai.tools import knowledge_base_search as kbs

    docs = [
        Document(page_content="x1", metadata={}),
        Document(page_content="x2", metadata={}),
    ]

    class _FakeHybrid:
        def invoke(self, _: str) -> list[Document]:
            return list(docs)

    captured: dict[str, Any] = {}

    def _rerank(candidates, query):
        captured["query"] = query
        captured["count"] = len(candidates)
        return list(reversed(candidates))

    fake_reranker = MagicMock()
    fake_reranker.compress_documents.side_effect = _rerank

    monkeypatch.setattr(kbs, "_hybrid_retriever", lambda *_a, **_k: _FakeHybrid())
    monkeypatch.setattr(kbs, "get_reranker", lambda: fake_reranker)

    out = kbs.knowledge_base_hybrid_search.invoke({"query": "hybrid"})
    assert captured["query"] == "hybrid"
    assert captured["count"] == 2
    assert [d["text"] for d in out] == ["x2", "x1"]


def test_TC_04_073_kg_tool_handles_string_return(clear_config_cache) -> None:
    """If ``chat_response`` returns a plain string, the tool still returns it."""
    from unittest.mock import patch

    from agentic_ai.tools import knowledge_graph_search as kgs

    fake_store = MagicMock()
    fake_store.chat_response.return_value = "plain"

    kgs._graph_store.cache_clear()
    with patch(
        "agentic_ai.tools.knowledge_graph_search.build_graph_store", return_value=fake_store
    ):
        out = kgs.knowledge_graph_search.invoke({"query": "anything"})

    assert out == "plain"
    kgs._graph_store.cache_clear()


def test_TC_E_112a_get_data_tools_per_domain_db_and_allow_list(
    clear_config_cache, monkeypatch, tmp_path
) -> None:
    """REQ-E-112: get_data_tools(domain='finance', db_name='agentic_ai_finance')
    threads the db_name into _database and reads allow_list from the finance pack,
    independent of env DOMAIN.
    """
    from textwrap import dedent
    from unittest.mock import patch

    # Write two packs side-by-side so the test can prove independence.
    for name, al in (("finance", ["transactions"]), ("retail", ["orders", "shipments"])):
        (tmp_path / name / "seeds").mkdir(parents=True)
        (tmp_path / name / "pack.yaml").write_text(
            dedent(f"""
            name: {name}
            description: {name} test pack
            allow_list:
            """) + "\n".join(f"  - {c}" for c in al) + "\n",
            encoding="utf-8",
        )
        (tmp_path / name / "prompts.py").write_text(
            "\n".join(
                f'{c} = "x"'
                for c in (
                    "SUPERVISOR_PROMPT",
                    "REASONING_PROMPT",
                    "DATA_PROMPT",
                    "SEARCH_PROMPT",
                    "WRITING_PROMPT",
                )
            ),
            encoding="utf-8",
        )
    monkeypatch.setenv("DOMAINS_ROOT", str(tmp_path))
    # Env points at finance but we will override per-call with retail.
    monkeypatch.setenv("DOMAIN", "finance")

    from langchain_core.tools import BaseTool

    from agentic_ai import config, domain_pack
    from agentic_ai.tools import database_toolkit as dbt

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    class _Inner(BaseTool):
        name: str = "t"
        description: str = "d"

        def _run(self, *args, **kwargs):
            return "ok"

    fake_tk_finance = MagicMock()
    fake_tk_finance.get_tools.return_value = [_Inner()]
    fake_tk_retail = MagicMock()
    fake_tk_retail.get_tools.return_value = [_Inner()]

    # Track which db_name was requested from _toolkit.
    calls: list[str | None] = []

    def fake_toolkit(db_name=None):  # type: ignore[no-untyped-def]
        calls.append(db_name)
        return fake_tk_finance if db_name == "agentic_ai_finance" else fake_tk_retail

    dbt._toolkit.cache_clear()
    with patch("agentic_ai.tools.database_toolkit._toolkit", side_effect=fake_toolkit):
        finance_tools = dbt.get_data_tools(domain="finance", db_name="agentic_ai_finance")
        retail_tools = dbt.get_data_tools(domain="retail", db_name="agentic_ai_retail")

    assert "agentic_ai_finance" in calls
    assert "agentic_ai_retail" in calls
    assert finance_tools[0].allow_list == {"transactions"}
    assert retail_tools[0].allow_list == {"orders", "shipments"}


def test_TC_E_112b_database_cached_per_db_name(clear_config_cache, monkeypatch) -> None:
    """REQ-E-112: _database and _toolkit caches are keyed on db_name so two
    distinct domains get independent underlying MongoDBDatabase instances."""
    from unittest.mock import patch

    from agentic_ai.tools import database_toolkit as dbt

    dbt._database.cache_clear()
    dbt._toolkit.cache_clear()

    with patch("agentic_ai.tools.database_toolkit.MongoDBDatabase") as mdb:
        mdb.from_connection_string.side_effect = lambda **kw: MagicMock(name=kw["database"])
        d1 = dbt._database("agentic_ai_finance")
        d2 = dbt._database("agentic_ai_retail")
        d3 = dbt._database("agentic_ai_finance")  # cache hit

    assert d1 is d3
    assert d1 is not d2
    # from_connection_string called with each distinct db_name exactly once.
    db_names_called = [
        kw["database"] for _, kw in mdb.from_connection_string.call_args_list
    ]
    assert db_names_called == ["agentic_ai_finance", "agentic_ai_retail"]
