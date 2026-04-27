"""Unit-test-only fixtures.

This autouse fixture pins env vars so unit tests are hermetic regardless of the
developer's local ``.env``. It is scoped to ``tests/unit/`` so integration tests
under ``tests/integration/`` can use real credentials from the environment.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _set_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every unit test sees a minimal valid configuration."""
    monkeypatch.setenv("MONGODB_URI", "mongodb://fake:27017/?tls=true")
    monkeypatch.setenv("MONGODB_DB", "agentic_ai_test")
    monkeypatch.setenv("VOYAGE_API_KEY", "pa-test-voyage")
    monkeypatch.setenv("LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("LLM_MODEL", "us.anthropic.claude-sonnet-4-5-v2:0")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("VOYAGE_DOCUMENT_MODEL", "voyage-4")
    monkeypatch.setenv("VOYAGE_QUERY_MODEL", "voyage-4-lite")
    monkeypatch.setenv("VOYAGE_MODEL", "voyage-4")
    monkeypatch.setenv("VOYAGE_DIMENSIONS", "1024")
    monkeypatch.setenv("MAX_HOPS", "8")
    monkeypatch.setenv("SEMANTIC_CACHE_THRESHOLD", "0.9")
    monkeypatch.setenv("ALLOW_INSECURE", "false")
    # Unset pass-through overrides that the user's real .env may set.
    monkeypatch.delenv("VOYAGE_BASE_URL", raising=False)
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("DATA_AGENT_MONGODB_URI", raising=False)
    # Domain pack: unset so tests targeting defaults see ``reference``. Per-test
    # fixtures (e.g. tests/unit/test_domain_pack.py) set DOMAIN explicitly when
    # exercising a non-default pack.
    monkeypatch.delenv("DOMAIN", raising=False)
    monkeypatch.delenv("DOMAINS_ROOT", raising=False)
