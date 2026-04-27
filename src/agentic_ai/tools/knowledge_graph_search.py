"""GraphRAG traversal tool backed by :class:`MongoDBGraphStore`."""
from __future__ import annotations

import logging
from functools import lru_cache

from langchain_core.tools import BaseTool, tool

from ..persistence.graph_store import build_graph_store

log = logging.getLogger(__name__)


@lru_cache(maxsize=16)
def _graph_store(db_name: str | None = None):  # type: ignore[no-untyped-def]
    return build_graph_store(db_name)


@lru_cache(maxsize=16)
def make_kg_search_tool(db_name: str | None = None) -> BaseTool:
    """Build the KG-search tool bound to ``db_name`` (cached per distinct db_name)."""

    @tool
    def knowledge_graph_search(query: str) -> str:
        """Traverse the knowledge graph to answer an entity-relation question.

        Returns a natural-language answer composed by the underlying
        ``MongoDBGraphStore.chat_response`` (which internally retrieves related
        entities, builds context, and asks the LLM).
        """
        # Broad catch: langchain-mongodb's graphrag layer is a thin LLM +
        # MongoDB combo and occasionally raises JSONDecodeError (entity
        # extractor returns non-JSON), OperationFailure (missing index),
        # AssertionError (content-type mismatch), or plain ValueError. All
        # of them are non-fatal for the agent — returning a no-hit marker
        # lets the model answer from its own parametric knowledge instead
        # of crashing the whole turn.
        try:
            result = _graph_store(db_name).chat_response(query)
        except Exception as exc:
            log.warning("knowledge_graph_search failed: %s: %s", type(exc).__name__, exc)
            return "No matching entities found in the knowledge graph for this query."
        content = getattr(result, "content", str(result))
        return content if content else "No matching entities found in the knowledge graph."

    return knowledge_graph_search


# Module-level default tool (env-bound) — preserves existing imports.
knowledge_graph_search: BaseTool = make_kg_search_tool(None)
