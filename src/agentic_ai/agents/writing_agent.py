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

import logging
import uuid
from typing import Any, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore

from ..domain_pack import db_for, get_prompts
from ..models import get_llm
from ..persistence.store import build_namespace, build_store
from .state import AgentState

log = logging.getLogger(__name__)


def _last_human_text(state: AgentState) -> str:
    for m in reversed(state.get("messages", [])):
        if isinstance(m, HumanMessage):
            return str(m.content)
    return ""


def _plain_text(content: Any) -> str:
    """Extract a plain-text projection from a LangChain message ``content`` field.

    AIMessages from react-agent specialists carry structured content blocks
    (``[{"type": "text", ...}, {"type": "tool_use", ...}]``). Bedrock Anthropic
    enforces strict ``tool_use`` ↔ ``tool_result`` pairing on any subsequent
    request that includes them, so forwarding raw scaffolding to the writer is
    fragile. We project to plain text instead: the writer only needs the prose.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(p for p in parts if p)
    return str(content)


def _summarize_specialist_output(messages: list[BaseMessage]) -> str:
    """Collapse prior AIMessages (excluding tool-use scaffolding) into a single
    block of plain text. ToolMessages are dropped entirely.
    """
    chunks: list[str] = []
    for m in messages:
        if isinstance(m, ToolMessage):
            continue
        if isinstance(m, AIMessage):
            text = _plain_text(m.content).strip()
            if text:
                chunks.append(text)
    return "\n\n".join(chunks)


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


def _domain_from_config(config: RunnableConfig | None) -> str | None:
    """Extract ``domain`` from the LangGraph-injected ``RunnableConfig``.

    Returns ``None`` when the server didn't pass one (CLI / worker path),
    causing downstream helpers to fall back to the env-driven default.
    """
    if config is None:
        return None
    configurable = config.get("configurable") or {}
    val = configurable.get("domain")
    return str(val) if val else None


def writing_node(
    state: AgentState,
    config: Optional[RunnableConfig] = None,  # noqa: UP045
    *,
    store: BaseStore | None = None,
) -> dict[str, Any]:
    # Annotation on ``config`` must be ``Optional[RunnableConfig]`` so
    # LangGraph injects the active config — see data_node docstring.
    domain = _domain_from_config(config)
    db_name = db_for(domain) if domain is not None else None

    # LangGraph injects ``store`` on the synchronous ``graph.invoke()`` path, but
    # does not reliably inject it into the async ``astream_events`` path used by
    # the FastAPI /chat SSE handler. Falling back to ``build_store()`` here keeps
    # long-term memory writes working on both paths. ``build_store(db_name)`` is
    # cheap and backed by the process-wide MongoClient singleton.
    if store is None:
        try:
            store = build_store(db_name=db_name)
        except Exception:
            log.warning("long-term memory store unavailable", exc_info=True)
            store = None

    llm = get_llm()
    user_id = state.get("user_id")
    question = _last_human_text(state)

    msgs: list[Any] = [SystemMessage(content=get_prompts(domain).writing)]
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

    # Feed the writer a clean, user-terminal conversation. Raw tool_use /
    # tool_result scaffolding from the react-agent specialists is collapsed to a
    # plain-text summary so Bedrock Anthropic's strict tool_use/tool_result
    # pairing validation never sees an orphan.
    prior_messages = state.get("messages", [])
    summary = _summarize_specialist_output(prior_messages)
    if summary:
        msgs.append(
            SystemMessage(
                content="Prior specialist findings (use these to compose the answer):\n" + summary
            )
        )
    if question:
        msgs.append(HumanMessage(content=question))

    result = llm.invoke(msgs)
    ai = result if isinstance(result, AIMessage) else AIMessage(content=str(result.content))

    if store is not None and user_id:
        try:
            store.put(
                build_namespace(user_id),
                str(uuid.uuid4()),
                {"question": question, "answer": str(ai.content)},
            )
        except Exception:
            # Memory write is best-effort; a cluster hiccup must never fail the
            # user turn. But log at WARNING so silent drops are visible in ops.
            log.warning("long-term memory write failed", exc_info=True)

    return {"messages": [ai]}
