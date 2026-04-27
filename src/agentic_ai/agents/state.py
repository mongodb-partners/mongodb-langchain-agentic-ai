"""Graph state shared across all nodes."""
from __future__ import annotations

from typing import Annotated, Literal, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

Destination = Literal["reasoning", "data", "search", "writing", "finish"]


class AgentState(TypedDict, total=False):
    """Shared state.

    - ``messages`` is append-only via ``add_messages``.
    - ``next`` is set by the supervisor on each turn.
    - ``hop_count`` is incremented by the supervisor to enforce the ``MAX_HOPS`` bound.
    - ``user_id`` is threaded through from the entrypoint to scope long-term memory.
    """

    messages: Annotated[list[BaseMessage], add_messages]
    next: Destination
    hop_count: int
    user_id: str
