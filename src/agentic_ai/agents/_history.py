"""Shared helpers for sanitizing ``state["messages"]`` before LLM calls.

Bedrock Anthropic enforces strict ``tool_use`` ↔ ``tool_result`` pairing on every
request. LangGraph's checkpointer persists the full message history across turns,
which means by turn 2 the state carries:

* Assistant tool_use blocks from the supervisor's ``with_structured_output``
  classifier (from turn 1).
* Assistant tool_use blocks from the data/search react-agent specialists
  (from turn 1), along with their ToolMessages.

Feeding that history unchanged into a new supervisor or reasoning LLM call
triggers ``ValidationException: tool_use ids were found without tool_result
blocks immediately after`` because the pairing rules break across the
new system-prompt + HumanMessage boundary.

The writing agent already deals with this via :func:`_summarize_specialist_output`.
The helpers here give supervisor and reasoning the same projection: drop all
``tool_use`` / ``tool_result`` scaffolding and keep only plain text.
"""
from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage


def _plain_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text", "")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def sanitize_for_bedrock(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Return a history Bedrock Anthropic will accept.

    * ToolMessages dropped (they're only valid immediately after a paired tool_use).
    * AIMessages with structured content lists projected to plain text; empty
      projections are skipped entirely so we don't leak empty assistant turns.
    * HumanMessages preserved as-is.
    """
    out: list[BaseMessage] = []
    for m in messages:
        if isinstance(m, ToolMessage):
            continue
        if isinstance(m, AIMessage):
            text = _plain_text(m.content).strip()
            if not text:
                continue
            out.append(AIMessage(content=text))
            continue
        if isinstance(m, HumanMessage):
            out.append(m)
            continue
        # Unknown subclass — keep it; callers can filter further if needed.
        out.append(m)
    return out
