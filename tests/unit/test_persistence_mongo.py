"""Sub-phase 3: Mongo client + DB handle."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


def test_mongo_get_client_returns_MongoClient(clear_config_cache) -> None:
    from agentic_ai.persistence import mongo

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        mc.return_value = MagicMock()
        mongo._singleton_client = None  # type: ignore[attr-defined]
        c = mongo.get_client()
        mc.assert_called_once()
        assert c is mc.return_value


def test_mongo_get_db_returns_configured_db(clear_config_cache) -> None:
    from agentic_ai.persistence import mongo

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_client = MagicMock()
        mc.return_value = fake_client
        mongo._singleton_client = None  # type: ignore[attr-defined]
        db = mongo.get_db()
        fake_client.__getitem__.assert_called_with("agentic_ai_test")
        assert db is fake_client["agentic_ai_test"]


def test_mongo_client_is_singleton(clear_config_cache) -> None:
    from agentic_ai.persistence import mongo

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        mc.return_value = MagicMock()
        mongo._singleton_client = None  # type: ignore[attr-defined]
        a = mongo.get_client()
        b = mongo.get_client()
        assert a is b
        assert mc.call_count == 1


def test_TC_03_EC_001_unreachable_mongo_raises_with_redacted_uri(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    from agentic_ai.persistence import mongo

    class _Boom:
        def __init__(self, *a: object, **kw: object) -> None:
            raise ConnectionError("boom")

    with patch("agentic_ai.persistence.mongo.MongoClient", _Boom):
        mongo._singleton_client = None  # type: ignore[attr-defined]
        with pytest.raises(ConnectionError) as excinfo:
            mongo.get_client()
        # URI must not be leaked in error string
        assert "fake:27017" not in str(excinfo.value)
