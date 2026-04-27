"""Search specialist — binds the knowledge-base and knowledge-graph tools."""
from __future__ import annotations

from functools import lru_cache

from langgraph.prebuilt import create_react_agent

from ..domain_pack import get_prompts
from ..models import get_llm
from ..tools.knowledge_base_search import (
    knowledge_base_hybrid_search,
    knowledge_base_search,
)
from ..tools.knowledge_graph_search import knowledge_graph_search
from .state import AgentState


@lru_cache(maxsize=1)
def _agent():  # type: ignore[no-untyped-def]
    return create_react_agent(
        get_llm(),
        tools=[
            knowledge_base_search,
            knowledge_base_hybrid_search,
            knowledge_graph_search,
        ],
        prompt=get_prompts().search,
    )


def search_node(state: AgentState):  # type: ignore[no-untyped-def]
    return _agent().invoke({"messages": state.get("messages", [])})
