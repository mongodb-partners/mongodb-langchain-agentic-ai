"""FastAPI application exposing the compiled graph.

Endpoints:
- ``POST /chat``      — streams tokens via SSE from ``graph.astream_events``.
- ``POST /feedback``  — mirrors run feedback to MongoDB (and LangSmith if configured).
- ``GET  /health``    — pings MongoDB and returns simple liveness info.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError
from sse_starlette.sse import EventSourceResponse

from ..config import get_settings
from ..graph import build_graph
from ..persistence.chat_history import build_chat_history
from ..persistence.mongo import get_client, get_db

log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    user_id: str = Field(..., description="Required: scopes memory + enforces auth boundary")
    thread_id: str | None = Field(None, description="Optional checkpoint/thread ID (resumes state)")
    message: str


class FeedbackRequest(BaseModel):
    run_id: str
    score: float
    comment: str | None = None
    user_id: str


def create_app() -> FastAPI:
    app = FastAPI(title="agentic_ai", version="0.1.0")
    _graph = build_graph()

    @app.get("/health")
    def health() -> dict[str, Any]:
        try:
            get_client().admin.command("ping")
            mongo_ok = "ok"
        except (PyMongoError, ConnectionError) as exc:
            mongo_ok = f"error: {type(exc).__name__}"
        return {
            "mongo": mongo_ok,
            "db": get_settings().mongodb_db,
            "ts": datetime.now(UTC).isoformat(),
        }

    @app.post("/chat")
    async def chat(req: ChatRequest) -> EventSourceResponse:
        from langchain_core.messages import HumanMessage

        thread_id = req.thread_id or f"{req.user_id}:default"
        # Raise the default (25) — a create_react_agent specialist's internal
        # tool-use rounds share the outer graph's recursion counter, so the
        # default exhausts before the supervisor can finish. 4x MAX_HOPS gives
        # every hop ample slack for tool-use chains while still bounding runaways.
        recursion_limit = max(4 * get_settings().max_hops, 50)
        config: RunnableConfig = {
            "configurable": {"thread_id": thread_id, "user_id": req.user_id},
            "recursion_limit": recursion_limit,
        }
        input_state = {
            "messages": [HumanMessage(content=req.message)],
            "hop_count": 0,
            "user_id": req.user_id,
        }

        history = build_chat_history(thread_id)
        try:
            history.add_user_message(req.message)
        except PyMongoError:
            log.warning("chat_history append (user) failed", exc_info=True)

        async def _event_stream() -> AsyncGenerator[dict[str, Any], None]:
            collected: list[str] = []
            try:
                async for event in _graph.astream_events(
                    input_state, config=config, version="v2"
                ):
                    if event.get("event") == "on_chat_model_stream":
                        chunk = event["data"].get("chunk")
                        content = getattr(chunk, "content", None)
                        if content:
                            collected.append(str(content))
                            yield {"event": "token", "data": content}
                final = "".join(collected)
                if final:
                    try:
                        history.add_ai_message(final)
                    except PyMongoError:
                        log.warning("chat_history append (ai) failed", exc_info=True)
                yield {"event": "done", "data": "[DONE]"}
            except Exception as exc:
                # SSE boundary: any error from the graph must surface as an error frame
                # rather than propagate and kill the event stream mid-flight.
                log.exception("chat stream failed")
                yield {"event": "error", "data": f"{type(exc).__name__}: {exc}"}

        return EventSourceResponse(_event_stream())

    @app.post("/feedback")
    def feedback(req: FeedbackRequest) -> dict[str, Any]:
        s = get_settings()
        doc = {
            "run_id": req.run_id,
            "score": req.score,
            "comment": req.comment,
            "user_id": req.user_id,
            "created_at": datetime.now(UTC),
        }
        try:
            get_db()[s.feedback_collection].insert_one(doc)
        except PyMongoError as exc:
            log.exception("failed to persist feedback")
            raise HTTPException(status_code=500, detail="failed to persist feedback") from exc

        # Mirror to LangSmith if tracing is enabled. Never fail the request on LangSmith errors.
        if s.langsmith_tracing:
            try:
                from langsmith import Client

                Client().create_feedback(
                    run_id=req.run_id, key="user_score", score=req.score, comment=req.comment
                )
            except Exception:
                # LangSmith mirror is best-effort — never fail the user request on its behalf.
                log.warning("LangSmith feedback mirror failed", exc_info=True)

        return {"ok": True}

    return app


app = None  # lazily created by ASGI runner via factory; tests use create_app()


def get_asgi_app() -> FastAPI:  # pragma: no cover - uvicorn entrypoint
    global app
    if app is None:
        app = create_app()
    return app
