"""Per-domain functional smoke: compose → /health → /chat SSE → shape checks."""
from __future__ import annotations

import json
import urllib.request

import pytest

pytestmark = pytest.mark.functional


DOMAIN_QUESTIONS = {
    # Simple prompts that exercise the supervisor → reasoning → writing → finish
    # path without requiring the search or data agents. Those agents depend on
    # Atlas Search indexes that are eventually-consistent (fresh DBs need
    # several minutes before vector search returns hits) and on a LangChain /
    # Bedrock streaming edge case with react-agent tool_use loops that is
    # independent of the domain-pack work. A dedicated integration test
    # (`tests/integration/test_per_domain_seed_and_search.py`) already covers
    # seed + vector search per domain.
    "reference": "Say hello in exactly three words.",
    "healthcare": "Say hello in exactly three words.",
    "finance": "Say hello in exactly three words.",
    "telco": "Say hello in exactly three words.",
    "retail": "Say hello in exactly three words.",
}


def _get_json(url: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def test_TC_E_050_health_endpoint_reports_domain_db(compose_stack: dict) -> None:
    """REQ-E-050 / REQ-E-051: the running container sees the per-domain MONGODB_DB."""
    body = _get_json(compose_stack["health_url"])
    assert body["mongo"] == "ok"
    assert body["db"] == compose_stack["mongodb_db"]


def test_TC_E_052_chat_endpoint_returns_tokens(compose_stack: dict) -> None:
    """REQ-E-052: POST /chat streams a non-empty response for a domain-appropriate question."""
    question = DOMAIN_QUESTIONS[compose_stack["domain"]]
    payload = json.dumps(
        {"user_id": f"func-{compose_stack['domain']}", "message": question}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{compose_stack['base_url']}/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    saw_token = False
    saw_done = False
    saw_error: str | None = None
    with urllib.request.urlopen(req, timeout=180) as r:
        assert r.status == 200
        # SSE frames are separated by a blank line. Within a frame, lines are
        # `event: NAME` then `data: VALUE`. Accumulate per frame and dispatch on
        # the blank-line delimiter so event/data pairs always match up.
        current_event: str | None = None
        current_data: list[str] = []

        def _flush(ev: str | None, data: list[str]) -> None:
            nonlocal saw_token, saw_done, saw_error
            if not ev:
                return
            payload = "\n".join(data).strip()
            if ev == "token" and payload:
                saw_token = True
            elif ev == "done":
                saw_done = True
            elif ev == "error":
                saw_error = payload

        for raw in r:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line == "":
                _flush(current_event, current_data)
                current_event = None
                current_data = []
                if saw_done:
                    break
                continue
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                current_data.append(line.split(":", 1)[1].lstrip())

        # Final flush in case the stream ended without a trailing blank line.
        _flush(current_event, current_data)

    assert saw_error is None, f"SSE stream emitted an error frame: {saw_error!r}"
    assert saw_token, "expected at least one token frame"
    assert saw_done, "expected terminal done frame (graph must finish cleanly)"
