"""Sub-phase 2: Shared model layer."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


def test_TC_02_020_get_llm_delegates_to_init_chat_model(clear_config_cache) -> None:
    from agentic_ai import models

    with patch("agentic_ai.models.init_chat_model") as icm:
        icm.return_value = MagicMock(name="chat-model")
        llm = models.get_llm()
        icm.assert_called_once()
        _, kwargs = icm.call_args
        # Must pass provider + model from Settings
        assert kwargs.get("model_provider") == "bedrock"
        assert kwargs.get("model", "").startswith("us.anthropic.claude-sonnet-4-5")
        assert llm is icm.return_value


def test_TC_02_030_get_embeddings_returns_asymmetric_voyage(clear_config_cache) -> None:
    from langchain_voyageai import VoyageAIEmbeddings

    from agentic_ai import models

    emb = models.get_embeddings()
    assert isinstance(emb, models.AsymmetricVoyageEmbeddings)
    assert isinstance(emb.document_model, VoyageAIEmbeddings)
    assert isinstance(emb.query_model, VoyageAIEmbeddings)
    assert emb.document_model.model == "voyage-4"
    assert emb.query_model.model == "voyage-4-lite"


def test_TC_02_031_asymmetric_routes_documents_and_query(clear_config_cache) -> None:
    """``embed_documents`` must hit the document model; ``embed_query`` the query model."""
    from agentic_ai import models

    models.get_embeddings.cache_clear()

    with patch("agentic_ai.models.VoyageAIEmbeddings") as ve:
        doc_model = MagicMock(name="doc")
        doc_model.embed_documents.return_value = [[0.1], [0.2]]
        query_model = MagicMock(name="query")
        query_model.embed_query.return_value = [0.3]
        # Order matches the construction order in get_embeddings: doc first, then query.
        ve.side_effect = [doc_model, query_model]

        emb = models.get_embeddings()
        assert emb.embed_documents(["a", "b"]) == [[0.1], [0.2]]
        assert emb.embed_query("q") == [0.3]

        doc_model.embed_documents.assert_called_once_with(["a", "b"])
        query_model.embed_query.assert_called_once_with("q")
        doc_model.embed_query.assert_not_called()
        query_model.embed_documents.assert_not_called()


def test_TC_02_032_asymmetric_async_routes_documents_and_query(clear_config_cache) -> None:
    """Async variants must also route doc vs. query to the correct underlying model."""
    import asyncio

    from agentic_ai import models

    models.get_embeddings.cache_clear()

    with patch("agentic_ai.models.VoyageAIEmbeddings") as ve:
        doc_model = MagicMock(name="doc")

        async def _doc_async(texts):
            return [[0.5] for _ in texts]

        doc_model.aembed_documents.side_effect = _doc_async

        query_model = MagicMock(name="query")

        async def _query_async(text):
            return [0.7]

        query_model.aembed_query.side_effect = _query_async

        ve.side_effect = [doc_model, query_model]

        emb = models.get_embeddings()
        doc_out = asyncio.run(emb.aembed_documents(["x"]))
        query_out = asyncio.run(emb.aembed_query("q"))

        assert doc_out == [[0.5]]
        assert query_out == [0.7]


def test_TC_02_050_get_reranker_returns_voyage_rerank(clear_config_cache) -> None:
    from agentic_ai import models

    rr = models.get_reranker()
    # VoyageAIRerank may not be importable in all envs; assert class name match
    assert type(rr).__name__ == "VoyageAIRerank"


def test_TC_02_040_models_are_lru_cached(clear_config_cache) -> None:
    from agentic_ai import models

    # Clear to start fresh
    models.get_embeddings.cache_clear()
    with patch("agentic_ai.models.VoyageAIEmbeddings") as ve:
        ve.return_value = MagicMock()
        a = models.get_embeddings()
        b = models.get_embeddings()
        assert a is b
        # Asymmetric embedder builds two underlying VoyageAIEmbeddings on first call,
        # zero on the cached second call.
        assert ve.call_count == 2


def test_TC_02_033_voyage_base_url_forwarded_to_both_embedders(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    """When ``VOYAGE_BASE_URL`` is set, both the document and query embedders must receive it
    so retrieval can be routed through a gateway (e.g. the MongoDB AI Gateway)."""
    monkeypatch.setenv("VOYAGE_BASE_URL", "https://ai.mongodb.com/v1/embeddings")

    from agentic_ai import config, models

    config.get_settings.cache_clear()
    models.get_embeddings.cache_clear()

    with patch("agentic_ai.models.VoyageAIEmbeddings") as ve:
        ve.side_effect = [MagicMock(name="doc"), MagicMock(name="query")]
        models.get_embeddings()
        assert ve.call_count == 2
        for call in ve.call_args_list:
            _, kwargs = call
            assert kwargs["base_url"] == "https://ai.mongodb.com/v1/embeddings"


def test_TC_02_034_voyage_base_url_forwarded_to_reranker(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    """The reranker must pick up the same gateway override."""
    monkeypatch.setenv("VOYAGE_BASE_URL", "https://ai.mongodb.com/v1/rerank")

    from agentic_ai import config, models

    config.get_settings.cache_clear()
    models.get_reranker.cache_clear()

    with patch("agentic_ai.models.VoyageAIRerank") as vr:
        vr.return_value = MagicMock()
        models.get_reranker()
        _, kwargs = vr.call_args
        assert kwargs["base_url"] == "https://ai.mongodb.com/v1/rerank"


def test_TC_02_035_voyage_base_url_omitted_when_unset(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    """No ``base_url`` kwarg when ``VOYAGE_BASE_URL`` is unset — let Voyage pick the default.

    We patch ``get_settings`` to bypass the .env file — pydantic-settings will read
    ``VOYAGE_BASE_URL`` from a developer's local .env and that would mask the
    unset-behavior we're trying to verify.
    """
    from agentic_ai import models
    from agentic_ai.config import Settings

    models.get_embeddings.cache_clear()
    models.get_reranker.cache_clear()

    pristine = Settings(_env_file=None)  # type: ignore[call-arg]
    assert pristine.voyage_base_url is None

    with patch("agentic_ai.models.get_settings", return_value=pristine), patch(
        "agentic_ai.models.VoyageAIEmbeddings"
    ) as ve, patch("agentic_ai.models.VoyageAIRerank") as vr:
        ve.side_effect = [MagicMock(), MagicMock()]
        vr.return_value = MagicMock()
        models.get_embeddings()
        models.get_reranker()
        for call in ve.call_args_list:
            assert "base_url" not in call.kwargs
        assert "base_url" not in vr.call_args.kwargs


def test_TC_02_EC_002_missing_voyage_key_raises_on_embed_construction(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    from agentic_ai import config

    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    config.get_settings.cache_clear()
    with pytest.raises((ValueError, Exception)):
        # Settings validation must fail fast without the key.
        # Pass _env_file=None so a developer's local .env doesn't satisfy the missing-key case.
        config.Settings(_env_file=None)
