"""Idempotent creation of Atlas Search / Vector Search / compound indexes.

Called once at application startup so adopters don't have to click through the Atlas UI. Each index
creation is wrapped in a try/except on ``OperationFailure`` so re-runs are safe.
"""
from __future__ import annotations

import contextlib
import logging
from typing import Any

from pymongo.errors import OperationFailure

from ..config import get_settings
from .mongo import get_db

log = logging.getLogger(__name__)


def _ensure_collection(db: Any, name: str) -> Any:
    """Atlas requires a namespace to exist before vector/search indexes can be
    created on it. ``listCollections`` + ``create_collection`` is cheap and
    idempotent (we swallow NamespaceExists)."""
    if name not in db.list_collection_names():
        try:
            db.create_collection(name)
        except OperationFailure as exc:
            if getattr(exc, "code", None) != 48:  # NamespaceExists
                raise
    return db[name]


def _safe_create_search_index(
    collection: Any, definition: dict[str, Any], name: str, type: str = "vectorSearch"
) -> None:
    """Idempotently create an Atlas Search/Vector Search index.

    pymongo's ``create_search_index`` expects a SearchIndexModel-shape dict with
    keys ``definition`` / ``name`` / ``type`` (it instantiates the model via
    ``SearchIndexModel(**model)``), not the raw definition. We accept the raw
    definition for ergonomics and build the wrapper here.
    """
    model = {"name": name, "type": type, "definition": definition}
    try:
        collection.create_search_index(model=model)
        log.info("created Atlas Search index %s on %s", name, collection.name)
    except OperationFailure as exc:
        if "already exists" in str(exc).lower() or getattr(exc, "code", None) in (68, 86):
            log.info("index %s already exists on %s — skipping", name, collection.name)
            return
        raise


def ensure_indexes(db_name: str | None = None) -> None:
    """Create all Atlas Vector Search / text Search indexes the reference needs.

    ``db_name`` defaults to ``None`` (env-driven ``Settings.mongodb_db``).
    Pass an explicit name to target a per-domain database (e.g.
    ``agentic_ai_finance``).

    Idempotent; safe to call at every startup.
    """
    s = get_settings()
    db = get_db(db_name)

    # Knowledge base — vector + text
    kb = _ensure_collection(db, s.knowledge_base_collection)
    _safe_create_search_index(
        kb,
        {
            "mappings": {"dynamic": False},
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": s.voyage_dimensions,
                    "similarity": "cosine",
                },
                {"type": "filter", "path": "metadata.source"},
            ],
        },
        name=s.knowledge_base_vector_index,
    )
    _safe_create_search_index(
        kb,
        {"mappings": {"dynamic": True}},
        name=s.knowledge_base_search_index,
        type="search",
    )

    # Semantic cache — MongoDBAtlasSemanticCache filters on ``llm_string`` so the
    # cache hit is scoped to the exact (LLM, model, params) tuple; the field must
    # be declared as ``filter`` on the vector index.
    cache = _ensure_collection(db, s.llm_cache_collection)
    _safe_create_search_index(
        cache,
        {
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": s.voyage_dimensions,
                    "similarity": "cosine",
                },
                {"type": "filter", "path": "llm_string"},
            ]
        },
        name=s.llm_cache_vector_index,
    )

    # Long-term memory
    mem = _ensure_collection(db, s.long_term_memory_collection)
    _safe_create_search_index(
        mem,
        {
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": s.voyage_dimensions,
                    "similarity": "cosine",
                }
            ]
        },
        name=s.long_term_memory_vector_index,
    )

    # Chat history: intentionally NOT creating an index here.
    # ``MongoDBChatMessageHistory.__init__`` creates its own index on ``SessionId``
    # (default name ``SessionId_1``) on first use, and pre-creating the same field
    # under a different name causes ``IndexOptionsConflict`` when the library
    # later tries to add its own.

    # Stream events TTL (30d)
    events = db[s.stream_events_collection]
    with contextlib.suppress(OperationFailure):
        events.create_index([("ts", 1)], expireAfterSeconds=60 * 60 * 24 * 30, name="ts_ttl_idx")


def ensure_all_domain_indexes() -> None:
    """Run :func:`ensure_indexes` for every loadable domain pack.

    Iterates :func:`~agentic_ai.domain_pack.list_available` and calls
    ``ensure_indexes(db_name=db_for(domain))`` for each, so a multi-domain
    deployment has all Vector Search / $search indexes ready at startup.

    Only per-domain databases are created (e.g. ``agentic_ai_healthcare``).
    The bare default database is never touched — it is not used by the web
    server or by ``seed --all``.
    """
    from ..domain_pack import db_for, list_available

    for pack in list_available():
        domain = pack["name"]
        name = db_for(domain)
        log.info("ensuring indexes for domain=%s db=%s", domain, name)
        ensure_indexes(db_name=name)
