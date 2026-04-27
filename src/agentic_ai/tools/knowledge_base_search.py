"""Knowledge-base search tools backed by Atlas Vector Search + Atlas $search.

Three tools are exposed so the search agent can pick the right primitive:

* :func:`knowledge_base_search`        — pure vector similarity (``$vectorSearch``),
  optionally narrowed by a ``source`` metadata filter.
* :func:`knowledge_base_hybrid_search` — Reciprocal Rank Fusion of vector +
  lexical ``$search`` via :class:`MongoDBAtlasHybridSearchRetriever`.

Both retrieval tools post-process results through :class:`VoyageAIRerank`
(rerank-2.5) to re-order the top-N candidates by cross-encoder relevance before
returning to the agent.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from langchain_core.documents import Document
from langchain_core.tools import tool

from ..models import get_reranker
from ..persistence.vector_store import build_vector_store


@lru_cache(maxsize=1)
def _vector_store():  # type: ignore[no-untyped-def]
    return build_vector_store()


@lru_cache(maxsize=1)
def build_hybrid_retriever():  # type: ignore[no-untyped-def]
    """Build (and cache) the RRF-hybrid retriever.

    Wires :class:`MongoDBAtlasHybridSearchRetriever` over the already-built vector
    store, reusing the ``search_index`` configured by :func:`ensure_indexes`.
    """
    from langchain_mongodb.retrievers import MongoDBAtlasHybridSearchRetriever

    from ..config import get_settings

    s = get_settings()
    return MongoDBAtlasHybridSearchRetriever(
        vectorstore=_vector_store(),
        search_index_name=s.knowledge_base_search_index,
        top_k=4,
    )


def _hybrid_retriever() -> Any:
    """Indirection so tests can monkeypatch the retriever without hitting the cache."""
    return build_hybrid_retriever()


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


@tool
def knowledge_base_search(
    query: str, k: int = 4, source: str | None = None
) -> list[dict[str, Any]]:
    """Search the knowledge base via Atlas ``$vectorSearch``, then rerank with Voyage.

    When ``source`` is provided it is forwarded as a ``pre_filter`` on
    ``metadata.source`` — the index declares that field as filterable in
    :func:`agentic_ai.persistence.indexes.ensure_indexes`. The retriever returns ``3*k``
    candidates so the reranker has room to reorder before trimming to ``k``.
    """
    fetch_k = max(k * 3, k)
    kwargs: dict[str, Any] = {"k": fetch_k}
    if source:
        kwargs["pre_filter"] = {"metadata.source": {"$eq": source}}
    docs: list[Document] = _vector_store().similarity_search(query, **kwargs)
    top = _rerank(query, docs, top_n=k)
    return [{"text": d.page_content, "metadata": d.metadata} for d in top]


@tool
def knowledge_base_hybrid_search(query: str) -> list[dict[str, Any]]:
    """Search the knowledge base via RRF hybrid, then rerank with Voyage.

    Prefer this tool when the user's query contains distinctive keywords or
    proper nouns where lexical match materially improves recall.
    """
    docs: list[Document] = _hybrid_retriever().invoke(query)
    top = _rerank(query, docs, top_n=4)
    return [{"text": d.page_content, "metadata": d.metadata} for d in top]
