"""Install ``MongoDBAtlasSemanticCache`` as the process-global LangChain LLM cache."""
from __future__ import annotations

from langchain_core.globals import set_llm_cache
from langchain_mongodb import MongoDBAtlasSemanticCache

from ..config import get_settings
from ..models import get_embeddings

_installed = False


def install_semantic_cache() -> MongoDBAtlasSemanticCache:
    """Install the semantic cache globally. Idempotent per process."""
    global _installed
    s = get_settings()
    cache = MongoDBAtlasSemanticCache(
        connection_string=s.mongodb_uri.get_secret_value(),
        embedding=get_embeddings(),
        collection_name=s.llm_cache_collection,
        database_name=s.mongodb_db,
        index_name=s.llm_cache_vector_index,
        score_threshold=s.semantic_cache_threshold,
    )
    set_llm_cache(cache)
    _installed = True
    return cache


def is_installed() -> bool:
    return _installed
