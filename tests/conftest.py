"""Shared fixtures.

Unit-only env pinning lives in ``tests/unit/conftest.py`` so integration tests
can see the developer's real ``.env`` credentials. This module only hosts
fixtures that are safe for both unit and integration suites.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def mongomock_client() -> Iterator[Any]:
    """In-memory MongoDB client via mongomock."""
    import mongomock

    client = mongomock.MongoClient()
    yield client
    client.close()


@pytest.fixture
def fake_embedder() -> Any:
    """Deterministic embedding stub: returns a fixed-length float vector derived from text hash."""

    class _FakeEmbedder:
        dims = 1024

        def embed_query(self, text: str) -> list[float]:
            h = abs(hash(text))
            return [((h >> i) & 0xFF) / 255.0 for i in range(self.dims)]

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [self.embed_query(t) for t in texts]

    return _FakeEmbedder()


@pytest.fixture
def fake_llm() -> Any:
    """A mock chat model whose .invoke() returns a configurable AIMessage."""
    m = MagicMock()
    m.invoke.return_value = MagicMock(content="fake-response", type="ai")
    return m


@pytest.fixture
def clear_config_cache() -> Iterator[None]:
    """Clear the lru_cache on Settings/models between tests so env changes take effect."""
    yield
    try:
        from agentic_ai import config, models

        config.get_settings.cache_clear()
        models.get_llm.cache_clear()
        models.get_embeddings.cache_clear()
        models.get_reranker.cache_clear()
    except Exception:
        pass
