"""Change-stream worker.

Watches the ``stream_events`` collection (the $merge sink written by Atlas Stream Processing)
and pipes each new document into the knowledge_base vector store so that freshly ingested
events become searchable in near-real-time.

Resilience:
- Uses a resume token so a restart picks up where we left off.
- Wraps the watcher in :func:`run_with_backoff` — exponential backoff capped at 60 s.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

from pymongo.errors import PyMongoError

from ..config import get_settings
from ..persistence.mongo import get_db
from ..persistence.vector_store import build_vector_store

log = logging.getLogger(__name__)


def resume_token_path() -> Path:
    """Resolve the resume-token file location.

    Precedence:
      1. ``AGENTIC_AI_STATE_DIR``  — explicit override
      2. ``XDG_STATE_HOME/agentic_ai`` — per the XDG Base Directory Spec
      3. ``~/.agentic_ai``         — final fallback
    """
    if override := os.environ.get("AGENTIC_AI_STATE_DIR"):
        base = Path(override)
    elif xdg := os.environ.get("XDG_STATE_HOME"):
        base = Path(xdg) / "agentic_ai"
    else:
        base = Path.home() / ".agentic_ai"
    return base / "stream_resume_token.json"


def _load_resume_token() -> dict[str, Any] | None:
    path = resume_token_path()
    if not path.exists():
        return None
    try:
        import json

        token: dict[str, Any] = json.loads(path.read_text())
        return token
    except (OSError, ValueError):
        return None


def _save_resume_token(token: dict[str, Any]) -> None:
    try:
        import json

        path = resume_token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(token))
    except OSError as exc:
        log.warning("failed to persist resume token: %s", exc)


def run_once(*, max_events: int | None = None, resume_after: dict[str, Any] | None = None) -> int:
    """Consume the change stream, upserting each event into the KB. Returns event count processed."""
    s = get_settings()
    db = get_db()
    coll = db[s.stream_events_collection]
    vs = build_vector_store()

    processed = 0
    watch_kwargs: dict[str, Any] = {}
    if resume_after is not None:
        watch_kwargs["resume_after"] = resume_after

    with coll.watch(**watch_kwargs) as stream:
        for event in stream:
            op = event.get("operationType")
            if op not in ("insert", "update", "replace"):
                continue
            doc = event.get("fullDocument") or {}
            text = doc.get("text")
            if not text:
                continue
            metadata = {k: v for k, v in doc.items() if k != "text"}
            vs.add_texts([text], metadatas=[metadata])
            processed += 1
            token = event.get("_id")
            if token is not None:
                _save_resume_token(token)
            if max_events is not None and processed >= max_events:
                break
    return processed


def run_with_backoff(
    *,
    max_attempts: int | None = None,
    base_delay: float = 1.0,
    cap: float = 60.0,
) -> None:
    """Run the worker, reconnecting with exponential backoff on :class:`PyMongoError`.

    - ``max_attempts=None`` → run forever (production default).
    - ``base_delay`` is the first backoff; each failure doubles, capped at ``cap``.

    Calls :func:`ensure_indexes` once at startup so the vector index on
    ``knowledge_base`` exists before ``run_once`` starts writing embedded docs.
    Without this, a worker started before anyone ran ``seed`` would ingest into
    a collection with no vector index, silently breaking retrieval.
    """
    from ..persistence.indexes import ensure_indexes

    ensure_indexes()
    attempt = 0
    failures = 0
    while True:
        attempt += 1
        token = _load_resume_token()
        try:
            run_once(resume_after=token)
            # A clean exit of the change-stream loop is unusual; reset failure counter and retry.
            failures = 0
        except PyMongoError as exc:
            failures += 1
            log.warning("stream worker error (attempt %d): %s", attempt, exc)
            if max_attempts is not None and attempt >= max_attempts:
                return
            delay = min(base_delay * (2 ** (failures - 1)), cap)
            time.sleep(delay)
            continue
        if max_attempts is not None and attempt >= max_attempts:
            return


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_with_backoff()
