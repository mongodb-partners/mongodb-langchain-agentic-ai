"""Integration test fixtures — gated on ATLAS_URI."""
from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest


def _skip_if_no_atlas() -> str:
    uri = os.environ.get("ATLAS_URI")
    if not uri:
        pytest.skip("ATLAS_URI not set; skipping integration test")
    return uri


@pytest.fixture(scope="session")
def atlas_uri() -> str:
    return _skip_if_no_atlas()


@pytest.fixture
def atlas_client(atlas_uri: str) -> Iterator[Any]:
    from pymongo import MongoClient

    client: MongoClient[Any] = MongoClient(atlas_uri)
    yield client
    client.close()


@pytest.fixture(scope="session")
def asp_uri() -> str:
    """Atlas Stream Processing connection URI; skips when unset."""
    uri = os.environ.get("ASP_URI")
    if not uri:
        pytest.skip("ASP_URI not set; skipping Atlas Stream Processing E2E")
    return uri


@pytest.fixture(scope="session")
def kafka_bootstrap() -> str:
    """Kafka bootstrap servers for the ASP `$source`. Defaults to docker-compose host mapping."""
    return os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
