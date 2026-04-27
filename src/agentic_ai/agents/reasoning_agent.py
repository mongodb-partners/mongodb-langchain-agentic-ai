"""Reasoning specialist — pure LLM, no tools."""
from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, SystemMessage

from ..domain_pack import get_prompts
from ..models import get_llm
from .state import AgentState


def reasoning_node(state: AgentState) -> dict[str, Any]:
    llm = get_llm()
    msgs = [SystemMessage(content=get_prompts().reasoning), *state.get("messages", [])]
    result = llm.invoke(msgs)
    ai = result if isinstance(result, AIMessage) else AIMessage(content=str(result.content))
    return {"messages": [ai]}
