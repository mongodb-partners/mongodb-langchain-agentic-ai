"""Reasoning specialist — pure LLM, no tools."""
from __future__ import annotations

from typing import Any, Optional

from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from ..domain_pack import get_prompts
from ..models import get_llm
from ._history import sanitize_for_bedrock
from .state import AgentState


def _domain_from_config(config: RunnableConfig | None) -> str | None:
    if config is None:
        return None
    configurable = config.get("configurable") or {}
    val = configurable.get("domain")
    return str(val) if val else None


def reasoning_node(
    state: AgentState, config: Optional[RunnableConfig] = None  # noqa: UP045
) -> dict[str, Any]:
    # Annotation must be ``Optional[RunnableConfig]`` so LangGraph injects
    # the active config — see data_node docstring for why ``| None`` fails.
    llm = get_llm()
    domain = _domain_from_config(config)
    msgs = [
        SystemMessage(content=get_prompts(domain).reasoning),
        *sanitize_for_bedrock(state.get("messages", [])),
    ]
    result = llm.invoke(msgs)
    ai = result if isinstance(result, AIMessage) else AIMessage(content=str(result.content))
    return {"messages": [ai]}
