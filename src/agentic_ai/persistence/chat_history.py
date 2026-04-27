"""MongoDB-backed conversation history per session."""
from __future__ import annotations

from langchain_mongodb import MongoDBChatMessageHistory

from ..config import get_settings


def build_chat_history(session_id: str) -> MongoDBChatMessageHistory:
    """Return a history handle for ``session_id`` (== LangGraph thread_id)."""
    s = get_settings()
    return MongoDBChatMessageHistory(
        connection_string=s.mongodb_uri.get_secret_value(),
        session_id=session_id,
        database_name=s.mongodb_db,
        collection_name=s.chat_history_collection,
        create_index=True,
    )
