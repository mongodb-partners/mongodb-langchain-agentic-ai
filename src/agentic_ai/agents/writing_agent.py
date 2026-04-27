"""Writing specialist — composes the final user-facing answer.

On every turn the writing node reads from and writes to cross-thread long-term memory via
the LangGraph-injected :class:`BaseStore`:

* Before the LLM call, :func:`store.search` retrieves up to three semantically similar prior
  (question, answer) memories scoped to the current user, and prepends them as a
  :class:`SystemMessage` so the model can cite continuity across sessions.
* After the LLM call, :func:`store.put` persists the (question, answer) pair so future
  turns can retrieve it.

Both memory operations are best-effort — a cluster error must never fail the user turn.
"""
from __future__ import annotations

import contextlib
import logging
import uuid
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.store.base import BaseStore

from ..domain.prompts import WRITING_PROMPT
from ..models import get_llm
from ..persistence.store import build_namespace
from .state import AgentState

log = logging.getLogger(__name__)


def _last_human_text(state: AgentState) -> str:
    for m in reversed(state.get("messages", [])):
        if isinstance(m, HumanMessage):
            return str(m.content)
    return ""


def _recall_memories(
    store: BaseStore | None, user_id: str | None, query: str, limit: int = 3
) -> list[str]:
    """Return up to ``limit`` formatted prior (question, answer) pairs for this user."""
    if store is None or not user_id or not query:
        return []
    try:
        hits = store.search(build_namespace(user_id), query=query, limit=limit)
    except Exception as exc:
        log.debug("long-term memory recall failed: %s", exc)
        return []

    lines: list[str] = []
    for item in hits or []:
        value = getattr(item, "value", None) or {}
        q = str(value.get("question", "")).strip()
        a = str(value.get("answer", "")).strip()
        if q or a:
            lines.append(f"- Q: {q}\n  A: {a}")
    return lines


def writing_node(state: AgentState, *, store: BaseStore | None = None) -> dict[str, Any]:
    llm = get_llm()
    user_id = state.get("user_id")
    question = _last_human_text(state)

    msgs: list[Any] = [SystemMessage(content=WRITING_PROMPT)]
    recalled = _recall_memories(store, user_id, question)
    if recalled:
        msgs.append(
            SystemMessage(
                content=(
                    "Relevant long-term memories for this user (most similar prior turns):\n"
                    + "\n".join(recalled)
                )
            )
        )
    msgs.extend(state.get("messages", []))

    result = llm.invoke(msgs)
    ai = result if isinstance(result, AIMessage) else AIMessage(content=str(result.content))

    if store is not None and user_id:
        with contextlib.suppress(Exception):
            store.put(
                build_namespace(user_id),
                str(uuid.uuid4()),
                {"question": question, "answer": str(ai.content)},
            )

    return {"messages": [ai]}
