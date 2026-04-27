"""Compile the supervisor + specialist agents into a LangGraph ``StateGraph``.

Invariants:
- Entry point is the supervisor.
- Supervisor emits a conditional edge; specialists always return to the supervisor.
- Checkpointer and store are bound at compile time so every super-step auto-persists.
- Semantic cache is installed at module import so every LLM call is de-duped.
"""
from __future__ import annotations

import contextlib
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from langgraph.graph import END, StateGraph

from .agents.data_agent import data_node
from .agents.reasoning_agent import reasoning_node
from .agents.search_agent import search_node
from .agents.state import AgentState
from .agents.supervisor import route_from_supervisor, supervisor_node
from .agents.writing_agent import writing_node
from .domain_pack import db_for
from .persistence.checkpointer import build_checkpointer
from .persistence.semantic_cache import install_semantic_cache
from .persistence.store import build_store

if TYPE_CHECKING:  # pragma: no cover
    from langgraph.graph.state import CompiledStateGraph


def _install_global_cache_once() -> None:
    """Install the semantic cache once per process. Silently skip if it fails."""
    # Cache is an optimization, not a correctness requirement. Do not block graph compile.
    with contextlib.suppress(Exception):
        install_semantic_cache()


@lru_cache(maxsize=16)
def build_graph(
    domain: str | None = None,
) -> CompiledStateGraph[AgentState, Any, Any, Any]:
    """Build and compile the supervisor graph for ``domain``.

    ``domain=None`` compiles the CLI / worker graph bound to
    ``Settings.mongodb_db`` (single-domain). An explicit ``domain`` compiles a
    graph bound to the per-domain DB (``<prefix>_<domain>``). The compiled
    graph is cached per domain so concurrent requests for the same pack share
    one graph instance.

    The semantic cache install is skipped when ``domain`` is set — the web
    server installs a per-request cache via ``ascoped_semantic_cache`` instead
    so concurrent cross-domain requests don't pollute each other.
    """
    if domain is None:
        _install_global_cache_once()
    db_name = db_for(domain) if domain is not None else None

    builder: StateGraph[AgentState, Any, Any, Any] = StateGraph(AgentState)
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("reasoning", reasoning_node)
    builder.add_node("data", data_node)
    builder.add_node("search", search_node)
    builder.add_node("writing", writing_node)

    builder.set_entry_point("supervisor")
    builder.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "reasoning": "reasoning",
            "data": "data",
            "search": "search",
            "writing": "writing",
            "finish": END,
        },
    )
    for specialist in ("reasoning", "data", "search", "writing"):
        builder.add_edge(specialist, "supervisor")

    return builder.compile(
        checkpointer=build_checkpointer(db_name=db_name),
        store=build_store(db_name=db_name),
    )


def build_graph_uncheckpointed() -> CompiledStateGraph[AgentState, Any, Any, Any]:
    """Build the graph without persistence (used by unit tests and linters)."""
    builder: StateGraph[AgentState, Any, Any, Any] = StateGraph(AgentState)
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("reasoning", reasoning_node)
    builder.add_node("data", data_node)
    builder.add_node("search", search_node)
    builder.add_node("writing", writing_node)
    builder.set_entry_point("supervisor")
    builder.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "reasoning": "reasoning",
            "data": "data",
            "search": "search",
            "writing": "writing",
            "finish": END,
        },
    )
    for specialist in ("reasoning", "data", "search", "writing"):
        builder.add_edge(specialist, "supervisor")
    return builder.compile()
