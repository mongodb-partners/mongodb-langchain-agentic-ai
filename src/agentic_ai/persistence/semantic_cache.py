"""Install ``MongoDBAtlasSemanticCache`` as the process-global LangChain LLM cache.

Two flavors are exposed:

* :func:`install_semantic_cache` — one-shot, process-global install. Used by
  CLI / worker paths that resolve a single domain at startup.
* :func:`scoped_semantic_cache` / :func:`ascoped_semantic_cache` — context
  managers that install a cache bound to a given DB name for the duration of a
  block and restore the prior cache on exit. Used by the FastAPI ``/chat``
  handler so concurrent cross-domain requests don't share cache entries.

Caveat: ``set_llm_cache`` mutates a *process-global* in LangChain. The web
server serializes the install/restore region with an ``asyncio.Lock`` so
concurrent requests don't stomp each other's restore order.
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from langchain_core.globals import get_llm_cache, set_llm_cache
from langchain_mongodb import MongoDBAtlasSemanticCache

from ..config import get_settings
from ..models import get_embeddings

_installed = False

# Protects the global-cache swap region. Sync and async paths reuse different
# primitives; both are module-level so every scoped install is serialized.
_sync_lock = threading.Lock()
_async_lock: asyncio.Lock | None = None


def _build_cache(db_name: str) -> MongoDBAtlasSemanticCache:
    s = get_settings()
    return MongoDBAtlasSemanticCache(
        connection_string=s.mongodb_uri.get_secret_value(),
        embedding=get_embeddings(),
        collection_name=s.llm_cache_collection,
        database_name=db_name,
        index_name=s.llm_cache_vector_index,
        score_threshold=s.semantic_cache_threshold,
    )


def install_semantic_cache() -> MongoDBAtlasSemanticCache:
    """Install the semantic cache globally. Idempotent per process.

    Uses ``Settings.mongodb_db`` as the DB. CLI / worker paths call this once
    at startup; the web server does not (it uses ``scoped_semantic_cache``
    per request instead).
    """
    global _installed
    cache = _build_cache(get_settings().mongodb_db)
    set_llm_cache(cache)
    _installed = True
    return cache


@contextmanager
def scoped_semantic_cache(db_name: str) -> Iterator[MongoDBAtlasSemanticCache]:
    """Install a semantic cache bound to ``db_name``; restore prior cache on exit.

    Synchronous variant — held across a single block. Callers that need the
    async graph event loop must use :func:`ascoped_semantic_cache`.
    """
    with _sync_lock:
        prior: Any = get_llm_cache()
        cache = _build_cache(db_name)
        set_llm_cache(cache)
        try:
            yield cache
        finally:
            set_llm_cache(prior)


def _get_async_lock() -> asyncio.Lock:
    global _async_lock
    if _async_lock is None:
        _async_lock = asyncio.Lock()
    return _async_lock


@asynccontextmanager
async def ascoped_semantic_cache(db_name: str) -> AsyncIterator[MongoDBAtlasSemanticCache]:
    """Async variant of :func:`scoped_semantic_cache` for the ``/chat`` handler.

    The lock is held for the duration of the request. This serializes
    concurrent cross-domain requests at the LLM-call boundary, which is
    correct but not scalable — it's the price of LangChain's single global
    LLM cache slot. For demo traffic it's fine; for production, swap in a
    per-call cache injection instead of a global.
    """
    lock = _get_async_lock()
    async with lock:
        prior: Any = get_llm_cache()
        cache = _build_cache(db_name)
        set_llm_cache(cache)
        try:
            yield cache
        finally:
            set_llm_cache(prior)


def is_installed() -> bool:
    return _installed
