"""Supervisor (router) node.

Prompts the shared LLM with a strict-JSON classification prompt. Falls back to ``reasoning`` on
malformed output. Enforces the ``MAX_HOPS`` safety bound.
"""
from __future__ import annotations

import logging
from typing import Any

from langchain_core.messages import SystemMessage
from pydantic import BaseModel, Field

from ..config import get_settings
from ..domain.prompts import SUPERVISOR_PROMPT
from ..models import get_llm
from .state import AgentState, Destination

log = logging.getLogger(__name__)


class RouteDecision(BaseModel):
    next: Destination = Field(..., description="The next agent to hand off to.")


def supervisor_node(state: AgentState) -> dict[str, Any]:
    """Classify intent and emit ``{next, hop_count}`` for the conditional edge."""
    hop_count = int(state.get("hop_count", 0)) + 1
    s = get_settings()
    if hop_count > s.max_hops:
        log.warning("max hops exceeded (%d); forcing finish", hop_count)
        return {"next": "finish", "hop_count": hop_count}

    llm = get_llm()
    try:
        structured = llm.with_structured_output(RouteDecision)
        msgs = [SystemMessage(content=SUPERVISOR_PROMPT), *state.get("messages", [])]
        decision: RouteDecision = structured.invoke(msgs)  # type: ignore[assignment]
        return {"next": decision.next, "hop_count": hop_count}
    except Exception as exc:
        # Router resilience boundary: any provider error, parse failure, or transient
        # network fault must not crash the graph — fall back to reasoning.
        log.warning("supervisor classification failed (%s); defaulting to reasoning", exc)
        return {"next": "reasoning", "hop_count": hop_count}


def route_from_supervisor(state: AgentState) -> Destination:
    return state.get("next", "reasoning")
