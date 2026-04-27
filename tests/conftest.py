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


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add ``--domain`` for both the integration and functional tiers.

    Tiers that parametrize over the active pack (see
    ``tests/integration/test_per_domain_seed_and_search.py`` and
    ``tests/functional/*``) read this option to restrict the run to one pack at
    a time. When omitted, those tiers default to all five shipped packs.
    """
    parser.addoption(
        "--domain",
        action="append",
        default=None,
        help=(
            "Domain pack(s) to exercise (repeatable). Defaults to all shipped "
            "packs for tiers that parametrize over domain."
        ),
    )
    parser.addoption(
        "--keep-stack",
        action="store_true",
        default=False,
        help="Functional tier: do not tear down the compose stack after tests.",
    )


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
