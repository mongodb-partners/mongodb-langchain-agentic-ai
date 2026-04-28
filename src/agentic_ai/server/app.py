"""FastAPI application exposing the compiled graph.

Endpoints:
- ``GET  /domains``   — lists available domain packs for the UI selector.
- ``POST /chat``      — streams tokens via SSE from ``graph.astream_events``.
  The active domain is resolved per request from the ``X-Domain`` header
  (falls back to env ``DOMAIN`` if absent). Thread IDs are scoped to the
  domain so checkpoint state and chat history don't bleed across packs.
- ``POST /feedback``  — mirrors run feedback to MongoDB (domain-aware).
- ``GET  /health``    — pings MongoDB (domain-aware) and returns liveness info.
"""
from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError
from sse_starlette.sse import EventSourceResponse

from ..config import get_settings
from ..domain_pack import db_for, list_available
from ..graph import build_graph
from ..persistence.chat_history import build_chat_history
from ..persistence.mongo import get_client, get_db
from .domain import resolve_domain

log = logging.getLogger(__name__)


def _token_text(content: Any) -> str:
    """Project a LangChain chunk's ``content`` down to a plain-text slice.

    Bedrock Anthropic streams ``AIMessageChunk.content`` as either a bare
    string (final writer prose) or a list of structured blocks —
    ``[{"type": "text", "text": "..."}, {"type": "tool_use", "input": {...}, ...}]``.
    Only the ``text`` blocks are user-visible; forwarding ``tool_use`` scaffolding
    to the browser dumps Python-repr garbage like ``[{'type': 'tool_use', ...}]``
    into the chat bubble. The structured-output supervisor produces these too
    (it tool-calls ``RouteDecision``), so we filter at the SSE boundary.
    """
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


class ChatRequest(BaseModel):
    user_id: str = Field(..., description="Required: scopes memory + enforces auth boundary")
    thread_id: str | None = Field(None, description="Optional checkpoint/thread ID (resumes state)")
    message: str


class FeedbackRequest(BaseModel):
    run_id: str
    score: float
    comment: str | None = None
    user_id: str


def _cors_origins() -> list[str]:
    """Permissive in dev, strict in prod.

    ``ALLOW_INSECURE=true`` → ``['*']`` (local demo / CI). Otherwise the
    backend only trusts the configured frontend origin (default
    ``http://localhost:3000``). Both modes are documented in REQ-E-NF-102.
    """
    if get_settings().allow_insecure:
        return ["*"]
    return [os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000")]


def create_app() -> FastAPI:
    app = FastAPI(title="agentic_ai", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health(request: Request) -> dict[str, Any]:
        domain = resolve_domain(request)
        db_name = db_for(domain)
        try:
            get_client().admin.command("ping")
            mongo_ok = "ok"
        except (PyMongoError, ConnectionError) as exc:
            mongo_ok = f"error: {type(exc).__name__}"
        return {
            "mongo": mongo_ok,
            "db": db_name,
            "domain": domain,
            "ts": datetime.now(UTC).isoformat(),
        }

    @app.get("/domains")
    def domains() -> dict[str, Any]:
        return {"domains": list_available()}

    @app.post("/chat")
    async def chat(req: ChatRequest, request: Request) -> EventSourceResponse:
        from langchain_core.messages import HumanMessage

        domain = resolve_domain(request)
        db_name = db_for(domain)
        graph = build_graph(domain=domain)

        # thread_id is {user_id}:{domain}:{sub}. Including domain prevents
        # checkpoint and chat-history rows from bleeding across packs when the
        # same user chats under multiple domains.
        sub = req.thread_id or "default"
        thread_id = f"{req.user_id}:{domain}:{sub}"

        recursion_limit = max(4 * get_settings().max_hops, 50)
        config: RunnableConfig = {
            "configurable": {
                "thread_id": thread_id,
                "user_id": req.user_id,
                "domain": domain,
                "db_name": db_name,
            },
            "recursion_limit": recursion_limit,
        }
        input_state = {
            "messages": [HumanMessage(content=req.message)],
            "hop_count": 0,
            "user_id": req.user_id,
        }

        history = build_chat_history(thread_id, db_name=db_name)
        try:
            history.add_user_message(req.message)
        except PyMongoError:
            log.warning("chat_history append (user) failed", exc_info=True)

        async def _event_stream() -> AsyncGenerator[dict[str, Any], None]:
            collected: list[str] = []
            try:
                # Note: we deliberately do NOT wrap the stream in
                # ascoped_semantic_cache(db_name) on the server path. LangChain's
                # set_llm_cache mutates a process-global, so scoping it per-
                # request requires an asyncio.Lock, which serializes concurrent
                # cross-domain requests (measured ~5x wall-time regression in a
                # 5-domain parallel test). Acceptable tradeoff: drop the cache
                # on the server path; the CLI / worker path still installs it
                # once via install_semantic_cache() at startup.
                async for event in graph.astream_events(
                    input_state, config=config, version="v2"
                ):
                    if event.get("event") == "on_chat_model_stream":
                        # Only stream tokens from the writing node — the
                        # user-facing final answer. Intermediate specialist
                        # nodes (search, data, reasoning) and the supervisor
                        # emit internal chain-of-thought, tool-call JSON, and
                        # routing scaffolding that must never reach the browser.
                        node = (event.get("metadata") or {}).get("langgraph_node")
                        if node != "writing":
                            continue
                        chunk = event["data"].get("chunk")
                        text = _token_text(getattr(chunk, "content", None))
                        if text:
                            collected.append(text)
                            yield {"event": "token", "data": text}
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
    def feedback(req: FeedbackRequest, request: Request) -> dict[str, Any]:
        s = get_settings()
        domain = resolve_domain(request)
        db_name = db_for(domain)
        doc = {
            "run_id": req.run_id,
            "score": req.score,
            "comment": req.comment,
            "user_id": req.user_id,
            "domain": domain,
            "created_at": datetime.now(UTC),
        }
        try:
            get_db(db_name)[s.feedback_collection].insert_one(doc)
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
