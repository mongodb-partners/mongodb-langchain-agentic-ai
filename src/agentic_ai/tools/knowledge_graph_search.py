"""GraphRAG traversal tool backed by :class:`MongoDBGraphStore`."""
from __future__ import annotations

import logging
from functools import lru_cache

from langchain_core.tools import tool
from pymongo.errors import OperationFailure

from ..persistence.graph_store import build_graph_store

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _graph_store():  # type: ignore[no-untyped-def]
    return build_graph_store()


@tool
def knowledge_graph_search(query: str) -> str:
    """Traverse the knowledge graph to answer an entity-relation question.

    Returns a natural-language answer composed by the underlying ``MongoDBGraphStore.chat_response``
    (which internally retrieves related entities, builds context, and asks the LLM).
    """
    try:
        result = _graph_store().chat_response(query)
    except OperationFailure as exc:
        # langchain-mongodb's graphrag extract_entity_names occasionally returns
        # a non-list shape, which then produces `$in needs an array` at the
        # traversal aggregation. The KG layer is best-effort: on a library
        # failure, return an empty-context marker so the agent can still answer
        # from its own parametric knowledge.
        log.warning("knowledge_graph_search traversal failed: %s", exc)
        return "No matching entities found in the knowledge graph for this query."
    return getattr(result, "content", str(result))
