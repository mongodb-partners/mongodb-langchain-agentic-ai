"""Search specialist — binds the knowledge-base and knowledge-graph tools.

The tool set is rebuilt per active ``domain`` via
:func:`make_kb_search_tools` / :func:`make_kg_search_tool`, which bind the
per-domain DB name into each tool's closure. This is deliberately NOT relying
on LangGraph propagating ``RunnableConfig.configurable.db_name`` down into the
tool — that path was empirically unreliable with ``create_react_agent``
(observed as ``raw_config=None`` inside the tool body during multi-domain
traffic), which led to tools querying the wrong/empty DB and emitting empty
tool_result blocks that crashed Bedrock's strict pairing validator downstream.
Closure-binding is a simpler contract: one ``_agent(domain)`` instance per
domain, cached, each with tools pre-wired to the correct collection.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

from langchain_core.runnables import RunnableConfig
from langgraph.prebuilt import create_react_agent

from ..domain_pack import db_for, get_prompts
from ..models import get_llm
from ..tools.knowledge_base_search import make_kb_search_tools
from ..tools.knowledge_graph_search import make_kg_search_tool
from ._history import sanitize_for_bedrock
from .state import AgentState


@lru_cache(maxsize=16)
def _agent(domain: str | None = None):  # type: ignore[no-untyped-def]
    db_name = db_for(domain) if domain is not None else None
    kb_search, kb_hybrid = make_kb_search_tools(db_name)
    return create_react_agent(
        get_llm(),
        tools=[kb_search, kb_hybrid, make_kg_search_tool(db_name)],
        prompt=get_prompts(domain).search,
    )


def _domain_from_config(config: RunnableConfig | None) -> str | None:
    if not config:
        return None
    configurable = config.get("configurable") or {}
    val = configurable.get("domain")
    return str(val) if val else None


def search_node(  # type: ignore[no-untyped-def]
    state: AgentState,
    config: Optional[RunnableConfig] = None,  # noqa: UP045
):
    # Annotation must be ``Optional[RunnableConfig]`` — see data_node docstring.
    return _agent(_domain_from_config(config)).invoke(
        {"messages": sanitize_for_bedrock(state.get("messages", []))},
        config=config,
    )
