"""Data specialist — binds the safety-wrapped MongoDBDatabaseToolkit tools."""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

from langchain_core.runnables import RunnableConfig
from langgraph.prebuilt import create_react_agent

from ..domain_pack import db_for, get_prompts
from ..models import get_llm
from ..tools.database_toolkit import get_data_tools
from ._history import sanitize_for_bedrock
from .state import AgentState


@lru_cache(maxsize=16)
def _agent(domain: str | None = None):  # type: ignore[no-untyped-def]
    db_name = db_for(domain) if domain is not None else None
    # Append the pack's allow-list to the data prompt so the LLM can only pick
    # from real collection names for this domain instead of hallucinating
    # generic names from its training prior (e-commerce-style default guesses
    # like customers/orders/products don't exist in every pack's schema).
    from ..domain_pack import get_active_pack

    allow_list = sorted(get_active_pack(domain).allow_list)
    allow_hint = (
        "\n\nAvailable MongoDB collections in the active domain database "
        f"(you may ONLY query these): {allow_list}.\n"
        "Any other collection name will be refused."
    )
    return create_react_agent(
        get_llm(),
        tools=get_data_tools(domain=domain, db_name=db_name),
        prompt=get_prompts(domain).data + allow_hint,
    )


def _domain_from_config(config: RunnableConfig | None) -> str | None:
    if config is None:
        return None
    configurable = config.get("configurable") or {}
    val = configurable.get("domain")
    return str(val) if val else None


def data_node(  # type: ignore[no-untyped-def]
    state: AgentState,
    config: Optional[RunnableConfig] = None,  # noqa: UP045
):
    # NOTE: annotation MUST be ``Optional[RunnableConfig]`` (not
    # ``RunnableConfig | None``). LangGraph's node-introspection layer
    # allowlists a fixed set of annotation reprs when deciding whether to
    # inject the active ``RunnableConfig`` at call time; PEP 604 union syntax
    # is not on that list in the current release, so ``config`` silently
    # arrives as ``None`` and every domain resolves to the env default.
    # See langgraph/_internal/_runnable.py: KWARGS_CONFIG_KEYS.
    return _agent(_domain_from_config(config)).invoke(
        {"messages": sanitize_for_bedrock(state.get("messages", []))},
        config=config,
    )
