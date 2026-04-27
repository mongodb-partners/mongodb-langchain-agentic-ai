"""Sub-phase 3: persistence surface smoke tests (unit; no live Atlas)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


def test_TC_03_010_build_checkpointer_uses_official_saver(clear_config_cache) -> None:
    from langgraph.checkpoint.mongodb import MongoDBSaver

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        mc.return_value = MagicMock()
        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.checkpointer import build_checkpointer

        mongo_mod.reset_for_tests()
        cp = build_checkpointer()
        assert isinstance(cp, MongoDBSaver)


def test_TC_03_011_checkpointer_collection_name(clear_config_cache) -> None:
    """Saver is constructed with the configured collection names."""
    with patch("agentic_ai.persistence.mongo.MongoClient") as mc, patch(
        "agentic_ai.persistence.checkpointer.MongoDBSaver"
    ) as mdb:
        mc.return_value = MagicMock()
        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.checkpointer import build_checkpointer

        mongo_mod.reset_for_tests()
        build_checkpointer()
        _, kwargs = mdb.call_args
        assert kwargs["checkpoint_collection_name"] == "checkpoints"
        assert kwargs["writes_collection_name"] == "checkpoint_writes"
        assert kwargs["db_name"] == "agentic_ai_test"


def test_TC_03_020_build_store_returns_MongoDBStore(clear_config_cache) -> None:
    from langgraph.store.mongodb import MongoDBStore

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        mc.return_value = MagicMock()
        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.store import build_store

        mongo_mod.reset_for_tests()
        s = build_store()
        assert isinstance(s, MongoDBStore)


def test_TC_03_021_namespace_format(clear_config_cache) -> None:
    from agentic_ai.persistence.store import build_namespace

    assert build_namespace("alice") == ("user", "alice", "memories")


def test_TC_03_030_chat_history_construct(clear_config_cache) -> None:
    """MongoDBChatMessageHistory is constructed with the session_id + config."""
    with patch("agentic_ai.persistence.chat_history.MongoDBChatMessageHistory") as cmh:
        cmh.return_value = MagicMock()
        from agentic_ai.persistence.chat_history import build_chat_history

        build_chat_history("thread-123")
        _, kwargs = cmh.call_args
        assert kwargs["session_id"] == "thread-123"
        assert kwargs["database_name"] == "agentic_ai_test"
        assert kwargs["collection_name"] == "chat_history"


def test_TC_03_040_install_semantic_cache_sets_global(clear_config_cache) -> None:
    with patch("agentic_ai.persistence.semantic_cache.MongoDBAtlasSemanticCache") as c, patch(
        "agentic_ai.persistence.semantic_cache.set_llm_cache"
    ) as slc:
        c.return_value = MagicMock()
        from agentic_ai.persistence.semantic_cache import install_semantic_cache

        install_semantic_cache()
        slc.assert_called_once_with(c.return_value)


def test_TC_03_043_semantic_cache_uses_voyage_embedder(clear_config_cache) -> None:
    with patch("agentic_ai.persistence.semantic_cache.MongoDBAtlasSemanticCache") as c, patch(
        "agentic_ai.persistence.semantic_cache.set_llm_cache"
    ):
        c.return_value = MagicMock()
        from agentic_ai.persistence.semantic_cache import install_semantic_cache

        install_semantic_cache()
        _, kwargs = c.call_args
        assert kwargs["score_threshold"] == 0.9
        # embedder is our Voyage-backed embedder (not checked by type to avoid needing a real key)
        assert "embedding" in kwargs


def test_TC_03_050_vector_store_builder(clear_config_cache) -> None:
    from langchain_mongodb import MongoDBAtlasVectorSearch

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        mc.return_value = MagicMock()
        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.vector_store import build_vector_store

        mongo_mod.reset_for_tests()
        vs = build_vector_store()
        assert isinstance(vs, MongoDBAtlasVectorSearch)


def test_TC_03_graph_store_builder(clear_config_cache) -> None:
    with patch("agentic_ai.persistence.mongo.MongoClient") as mc, patch(
        "agentic_ai.persistence.graph_store.MongoDBGraphStore"
    ) as gs, patch("agentic_ai.persistence.graph_store.get_llm") as gl:
        mc.return_value = MagicMock()
        gl.return_value = MagicMock()
        gs.return_value = MagicMock()
        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.graph_store import build_graph_store

        mongo_mod.reset_for_tests()
        build_graph_store()
        gs.assert_called_once()
        _, kwargs = gs.call_args
        assert "collection" in kwargs and "entity_extraction_model" in kwargs


def test_TC_03_EC_003_ensure_indexes_idempotent(clear_config_cache) -> None:
    """ensure_indexes swallows 'already exists' OperationFailures."""
    from pymongo.errors import OperationFailure

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_db = MagicMock()
        fake_coll = MagicMock()
        fake_coll.create_search_index.side_effect = OperationFailure("index already exists")
        fake_coll.create_index.side_effect = OperationFailure("index already exists")
        fake_db.__getitem__.return_value = fake_coll
        fake_client = MagicMock()
        fake_client.__getitem__.return_value = fake_db
        mc.return_value = fake_client

        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.indexes import ensure_indexes

        mongo_mod.reset_for_tests()
        # Must not raise
        ensure_indexes()
        assert fake_coll.create_search_index.called


def test_TC_03_EC_003_ensure_indexes_raises_on_unexpected_failure(clear_config_cache) -> None:
    from pymongo.errors import OperationFailure

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_db = MagicMock()
        fake_db.list_collection_names.return_value = [
            "knowledge_base",
            "llm_cache",
            "long_term_memory",
        ]
        fake_coll = MagicMock()
        fake_coll.create_search_index.side_effect = OperationFailure("permission denied")
        fake_db.__getitem__.return_value = fake_coll
        fake_client = MagicMock()
        fake_client.__getitem__.return_value = fake_db
        mc.return_value = fake_client

        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.indexes import ensure_indexes

        mongo_mod.reset_for_tests()
        with pytest.raises(OperationFailure):
            ensure_indexes()


def test_TC_03_EC_003b_ensure_indexes_swallows_namespace_exists(clear_config_cache) -> None:
    """Ensure _ensure_collection swallows OperationFailure code 48 (NamespaceExists)."""
    from pymongo.errors import OperationFailure

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_db = MagicMock()
        # Collection doesn't show up in list_collection_names but race-creates under us.
        fake_db.list_collection_names.return_value = []
        exc = OperationFailure("namespace exists", code=48)
        fake_db.create_collection.side_effect = exc

        fake_coll = MagicMock()
        # create_search_index + create_index both raise "already exists" which ensure_indexes swallows.
        fake_coll.create_search_index.side_effect = OperationFailure("index already exists")
        fake_coll.create_index.side_effect = OperationFailure("index already exists")
        fake_db.__getitem__.return_value = fake_coll

        fake_client = MagicMock()
        fake_client.__getitem__.return_value = fake_db
        mc.return_value = fake_client

        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.indexes import ensure_indexes

        mongo_mod.reset_for_tests()
        # Must not raise — code 48 is the expected collision
        ensure_indexes()


def test_TC_03_EC_003c_ensure_collection_reraises_other_opfailures(clear_config_cache) -> None:
    """Non-NamespaceExists OperationFailure during create_collection must propagate."""
    from pymongo.errors import OperationFailure

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_db = MagicMock()
        fake_db.list_collection_names.return_value = []
        exc = OperationFailure("unauthorized", code=13)  # Unauthorized
        fake_db.create_collection.side_effect = exc
        fake_client = MagicMock()
        fake_client.__getitem__.return_value = fake_db
        mc.return_value = fake_client

        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.indexes import ensure_indexes

        mongo_mod.reset_for_tests()
        with pytest.raises(OperationFailure):
            ensure_indexes()


def test_TC_03_EC_003e_ensure_indexes_creates_on_clean_cluster(clear_config_cache) -> None:
    """On a clean cluster, ensure_indexes creates every index without raising."""
    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_db = MagicMock()
        fake_db.list_collection_names.return_value = [
            "knowledge_base", "llm_cache", "long_term_memory"
        ]
        fake_coll = MagicMock()
        fake_coll.create_search_index.return_value = None
        fake_coll.create_index.return_value = None
        fake_db.__getitem__.return_value = fake_coll

        fake_client = MagicMock()
        fake_client.__getitem__.return_value = fake_db
        mc.return_value = fake_client

        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.indexes import ensure_indexes

        mongo_mod.reset_for_tests()
        ensure_indexes()
        # KB vector + KB search + cache + memory = 4 search indexes
        assert fake_coll.create_search_index.call_count == 4


def test_TC_03_EC_003d_safe_create_skips_on_conflict_code(clear_config_cache) -> None:
    """_safe_create_search_index swallows OperationFailure with code 68/86 (IndexAlreadyExists)."""
    from pymongo.errors import OperationFailure

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        fake_db = MagicMock()
        fake_db.list_collection_names.return_value = [
            "knowledge_base", "llm_cache", "long_term_memory"
        ]
        exc = OperationFailure("conflict", code=68)  # IndexAlreadyExists
        fake_coll = MagicMock()
        fake_coll.create_search_index.side_effect = exc
        fake_coll.create_index.return_value = None
        fake_db.__getitem__.return_value = fake_coll

        fake_client = MagicMock()
        fake_client.__getitem__.return_value = fake_db
        mc.return_value = fake_client

        from agentic_ai.persistence import mongo as mongo_mod
        from agentic_ai.persistence.indexes import ensure_indexes

        mongo_mod.reset_for_tests()
        # Must not raise
        ensure_indexes()


def test_TC_03_060_get_client_redacts_uri_on_failure(
    clear_config_cache, monkeypatch
) -> None:
    """A MongoClient construction failure must be re-raised as ConnectionError with the URI redacted."""
    from pymongo.errors import PyMongoError

    monkeypatch.setenv(
        "MONGODB_URI", "mongodb+srv://user:TOP-SECRET-PW@cluster0.example.com/agentic_ai"
    )

    from agentic_ai import config
    from agentic_ai.persistence import mongo as mongo_mod

    config.get_settings.cache_clear()
    mongo_mod.reset_for_tests()

    with patch("agentic_ai.persistence.mongo.MongoClient") as mc:
        mc.side_effect = PyMongoError("auth failed")
        with pytest.raises(ConnectionError) as ei:
            mongo_mod.get_client()

    msg = str(ei.value)
    assert "TOP-SECRET-PW" not in msg
    assert "[URI redacted]" in msg


def test_TC_03_061_semantic_cache_installed_flag(clear_config_cache) -> None:
    """is_installed() flips to True after install_semantic_cache() runs."""
    with patch("agentic_ai.persistence.semantic_cache.MongoDBAtlasSemanticCache"), patch(
        "agentic_ai.persistence.semantic_cache.set_llm_cache"
    ):
        from agentic_ai.persistence import semantic_cache

        # Start with a fresh flag
        semantic_cache._installed = False
        assert semantic_cache.is_installed() is False
        semantic_cache.install_semantic_cache()
        assert semantic_cache.is_installed() is True
