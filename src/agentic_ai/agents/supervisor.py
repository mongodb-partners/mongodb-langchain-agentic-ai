"""Supervisor (router) node.

Prompts the shared LLM with a strict-JSON classification prompt. Falls back to ``reasoning`` on
malformed output. Enforces the ``MAX_HOPS`` safety bound.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from ..config import get_settings
from ..domain_pack import get_prompts
from ..models import get_llm
from ._history import sanitize_for_bedrock
from .state import AgentState, Destination

log = logging.getLogger(__name__)

# Synthetic user turn appended when the conversation tail is not already a Human
# message. Bedrock Anthropic (and a few other providers) refuse assistant-tail
# requests with ``ValidationException: The conversation must end with a user
# message.`` — routing is the supervisor's own decision, so injecting a
# user-role nudge here preserves the specialist's AIMessage earlier in history
# while giving the provider a compliant request.
_ROUTING_NUDGE = (
    "Given the conversation so far, decide the next step using the routing schema."
)


def _ensure_human_tail(msgs: list[BaseMessage]) -> list[BaseMessage]:
    """Return ``msgs`` unchanged if the tail is a HumanMessage; otherwise append
    a synthetic user turn so the outgoing request is user-terminal."""
    if msgs and isinstance(msgs[-1], HumanMessage):
        return msgs
    return [*msgs, HumanMessage(content=_ROUTING_NUDGE)]


class RouteDecision(BaseModel):
    next: Destination = Field(..., description="The next agent to hand off to.")


def _domain_from_config(config: RunnableConfig | None) -> str | None:
    if not config:
        return None
    configurable = config.get("configurable") or {}
    val = configurable.get("domain")
    return str(val) if val else None


def supervisor_node(
    state: AgentState, config: Optional[RunnableConfig] = None  # noqa: UP045
) -> dict[str, Any]:
    # Annotation must be ``Optional[RunnableConfig]`` — see data_node.
    """Classify intent and emit ``{next, hop_count}`` for the conditional edge.

    Deterministic routing rules (checked before the LLM classifier):

    1. ``hop_count > max_hops``               → ``finish`` (hard safety bound).
    2. ``state["next"] == "writing"``          → ``finish`` (writing already ran).
    3. ``state["next"] in specialist_names``   → ``writing`` (let the writer compose).

    Rules 2 and 3 stop the supervisor from re-asking the LLM after a specialist
    has already answered. Without them, the classifier tends to re-route to the
    same specialist and trip LangGraph's default 25-step recursion limit before
    ``MAX_HOPS`` kicks in (hops are counted per supervisor invocation; tool-use
    rounds inside a specialist don't increment it, so the recursion meter fills
    first). See ``docs/specs/domain-packs/bugfix-supervisor-assistant-tail.md``.

    The LLM is invoked only on the first turn (no prior ``next``) or on any
    recovery path we fall through to.
    """
    hop_count = int(state.get("hop_count", 0)) + 1
    s = get_settings()
    if hop_count > s.max_hops:
        log.warning("max hops exceeded (%d); forcing finish", hop_count)
        return {"next": "finish", "hop_count": hop_count}

    previous = state.get("next")
    if previous == "writing":
        return {"next": "finish", "hop_count": hop_count}
    if previous in ("reasoning", "data", "search"):
        return {"next": "writing", "hop_count": hop_count}

    llm = get_llm()
    domain = _domain_from_config(config)
    try:
        structured = llm.with_structured_output(RouteDecision)
        msgs: list[BaseMessage] = [
            SystemMessage(content=get_prompts(domain).supervisor),
            *sanitize_for_bedrock(state.get("messages", [])),
        ]
        msgs = _ensure_human_tail(msgs)
        decision: RouteDecision = structured.invoke(msgs)  # type: ignore[assignment]
        return {"next": decision.next, "hop_count": hop_count}
    except Exception as exc:
        # Router resilience boundary: any provider error, parse failure, or transient
        # network fault must not crash the graph — fall back to reasoning.
        log.warning("supervisor classification failed (%s); defaulting to reasoning", exc)
        return {"next": "reasoning", "hop_count": hop_count}


def route_from_supervisor(state: AgentState) -> Destination:
    return state.get("next", "reasoning")
