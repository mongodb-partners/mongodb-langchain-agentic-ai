"""Knowledge-base search tools backed by Atlas Vector Search + Atlas $search.

Three tools are exposed so the search agent can pick the right primitive:

* :func:`knowledge_base_search`        — pure vector similarity (``$vectorSearch``),
  optionally narrowed by a ``source`` metadata filter.
* :func:`knowledge_base_hybrid_search` — Reciprocal Rank Fusion of vector +
  lexical ``$search`` via :class:`MongoDBAtlasHybridSearchRetriever`.

Both retrieval tools post-process results through :class:`VoyageAIRerank`
(rerank-2.5) to re-order the top-N candidates by cross-encoder relevance before
returning to the agent.

The tools are built via :func:`make_kb_search_tools` which binds a specific
``db_name`` into each tool's closure. The multi-domain server calls this
per-request (cached by db_name) so the react-agent's internal tool invocations
reach the correct per-domain knowledge_base collection even when LangGraph's
``RunnableConfig`` propagation doesn't reach the tool.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from langchain_core.documents import Document
from langchain_core.tools import BaseTool, tool

from ..models import get_reranker
from ..persistence.vector_store import build_vector_store


@lru_cache(maxsize=16)
def _vector_store(db_name: str | None = None):  # type: ignore[no-untyped-def]
    return build_vector_store(db_name)


@lru_cache(maxsize=16)
def build_hybrid_retriever(db_name: str | None = None):  # type: ignore[no-untyped-def]
    """Build (and cache) the RRF-hybrid retriever per db_name."""
    from langchain_mongodb.retrievers import MongoDBAtlasHybridSearchRetriever

    from ..config import get_settings

    s = get_settings()
    return MongoDBAtlasHybridSearchRetriever(
        vectorstore=_vector_store(db_name),
        search_index_name=s.knowledge_base_search_index,
        top_k=4,
    )


def _hybrid_retriever(db_name: str | None = None) -> Any:
    """Indirection so tests can monkeypatch the retriever without hitting the cache."""
    return build_hybrid_retriever(db_name)


def _rerank(query: str, docs: list[Document], top_n: int) -> list[Document]:
    """Apply Voyage rerank-2.5 to ``docs`` for ``query`` and return the top ``top_n``.

    Rerank failures must not fail the turn — fall back to the original order.
    """
    if not docs:
        return docs
    try:
        reranker = get_reranker()
        reranked = reranker.compress_documents(docs, query)
        result: list[Document] = list(reranked)[:top_n]
        return result
    except Exception:
        return docs[:top_n]


@lru_cache(maxsize=16)
def make_kb_search_tools(db_name: str | None = None) -> tuple[BaseTool, BaseTool]:
    """Build the KB-search tools bound to ``db_name``.

    Returns ``(knowledge_base_search, knowledge_base_hybrid_search)``. Cached per
    distinct ``db_name`` so repeated per-request calls reuse the same BaseTool
    instances (which matters for LangChain's internal identity checks).
    """

    @tool
    def knowledge_base_search(
        query: str,
        k: int = 4,
        source: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search the knowledge base via Atlas ``$vectorSearch``, then rerank with Voyage.

        When ``source`` is provided it is forwarded as a ``pre_filter`` on
        ``metadata.source``. The retriever fetches ``3*k`` candidates so the reranker
        has room to reorder before trimming to ``k``.
        """
        fetch_k = max(k * 3, k)
        extra: dict[str, Any] = {"k": fetch_k}
        if source:
            extra["pre_filter"] = {"metadata.source": {"$eq": source}}
        docs: list[Document] = _vector_store(db_name).similarity_search(query, **extra)
        top = _rerank(query, docs, top_n=k)
        hits = [{"text": d.page_content, "metadata": d.metadata} for d in top]
        # Never return an empty list — langchain-aws's Bedrock adapter trips on
        # empty tool_result content arrays (it substitutes a single "." text
        # block that then orphans the paired tool_use block). Return a textual
        # no-hit marker instead so the tool_result is always non-empty.
        if not hits:
            return [{"text": "No matching documents in the knowledge base.", "metadata": {}}]
        return hits

    @tool
    def knowledge_base_hybrid_search(query: str) -> list[dict[str, Any]]:
        """Search the knowledge base via RRF hybrid, then rerank with Voyage.

        Prefer this tool when the user's query contains distinctive keywords or
        proper nouns where lexical match materially improves recall.
        """
        docs: list[Document] = _hybrid_retriever(db_name).invoke(query)
        top = _rerank(query, docs, top_n=4)
        hits = [{"text": d.page_content, "metadata": d.metadata} for d in top]
        if not hits:
            return [{"text": "No matching documents in the knowledge base.", "metadata": {}}]
        return hits

    return knowledge_base_search, knowledge_base_hybrid_search


# Module-level aliases for the default (env-bound) tools, preserved so existing
# imports (`from .knowledge_base_search import knowledge_base_search`) keep
# working. The multi-domain server uses ``make_kb_search_tools(db_name)``.
knowledge_base_search, knowledge_base_hybrid_search = make_kb_search_tools(None)
