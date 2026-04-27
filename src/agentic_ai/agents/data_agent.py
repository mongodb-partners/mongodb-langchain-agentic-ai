"""Data specialist — binds the safety-wrapped MongoDBDatabaseToolkit tools."""
from __future__ import annotations

from functools import lru_cache

from langgraph.prebuilt import create_react_agent

from ..domain_pack import get_prompts
from ..models import get_llm
from ..tools.database_toolkit import get_data_tools
from .state import AgentState


@lru_cache(maxsize=1)
def _agent():  # type: ignore[no-untyped-def]
    return create_react_agent(
        get_llm(), tools=get_data_tools(), prompt=get_prompts().data
    )


def data_node(state: AgentState):  # type: ignore[no-untyped-def]
    return _agent().invoke({"messages": state.get("messages", [])})
