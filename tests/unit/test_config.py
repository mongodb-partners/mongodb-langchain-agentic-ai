"""Unit tests: Settings / configuration."""
from __future__ import annotations

import pytest


def test_TC_02_060_secrets_are_redacted_in_repr(clear_config_cache) -> None:
    from agentic_ai.config import Settings

    s = Settings()
    assert "pa-test-voyage" not in repr(s)
    assert "pa-test-voyage" not in str(s)
    assert "redacted" in repr(s).lower()


def test_TC_02_070_insecure_uri_rejected_without_override(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    # Override with a plain mongodb:// URI and make sure it is rejected
    monkeypatch.setenv("MONGODB_URI", "mongodb://user:pw@host:27017/db")
    monkeypatch.setenv("ALLOW_INSECURE", "false")

    from pydantic import ValidationError

    from agentic_ai.config import Settings

    with pytest.raises((ValueError, ValidationError), match="TLS"):
        Settings()


def test_TC_02_070b_insecure_uri_allowed_when_overridden(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    monkeypatch.setenv("MONGODB_URI", "mongodb://user:pw@host:27017/db")
    monkeypatch.setenv("ALLOW_INSECURE", "true")

    from agentic_ai.config import Settings

    s = Settings()
    assert s.allow_insecure is True


def test_TC_02_default_provider_is_bedrock(clear_config_cache) -> None:
    from agentic_ai.config import Settings

    s = Settings()
    assert s.llm_provider == "bedrock"
    assert s.llm_model.startswith("us.anthropic.claude-sonnet-4-5")


def test_TC_02_max_hops_default(clear_config_cache) -> None:
    from agentic_ai.config import Settings

    s = Settings()
    assert s.max_hops == 8


def test_TC_02_voyage_dimensions_default_1024(clear_config_cache) -> None:
    from agentic_ai.config import Settings

    s = Settings()
    assert s.voyage_dimensions == 1024


def test_TC_02_080_voyage_dimensions_must_be_positive(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    """VOYAGE_DIMENSIONS <= 0 must be rejected by the field validator."""
    monkeypatch.setenv("VOYAGE_DIMENSIONS", "0")

    from pydantic import ValidationError

    from agentic_ai.config import Settings

    with pytest.raises((ValueError, ValidationError), match="positive"):
        Settings()


def test_TC_02_081_get_settings_is_cached(clear_config_cache) -> None:
    """get_settings() is lru-cached — repeated calls return the same instance."""
    from agentic_ai.config import get_settings

    get_settings.cache_clear()
    a = get_settings()
    b = get_settings()
    assert a is b


def test_TC_E_001_domain_defaults_to_reference(clear_config_cache) -> None:
    """REQ-E-001: DOMAIN env unset → Settings.domain == 'reference'."""
    from agentic_ai.config import Settings

    s = Settings()
    assert s.domain == "reference"


def test_TC_E_001b_domain_overridden_by_env(
    monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    """DOMAIN env respected."""
    monkeypatch.setenv("DOMAIN", "healthcare")
    from agentic_ai.config import Settings

    assert Settings().domain == "healthcare"


@pytest.mark.parametrize("bad", ["../evil", "/etc", "a/b", "..\\evil", "a\\b"])
def test_TC_E_EC_001_domain_rejects_path_traversal(
    bad: str, monkeypatch: pytest.MonkeyPatch, clear_config_cache
) -> None:
    """REQ-E-EC-001: DOMAIN with path separators or .. is rejected."""
    monkeypatch.setenv("DOMAIN", bad)
    from pydantic import ValidationError

    from agentic_ai.config import Settings

    with pytest.raises((ValueError, ValidationError), match="DOMAIN"):
        Settings()


def test_TC_E_001c_domains_root_defaults_to_repo_domains(clear_config_cache) -> None:
    """domains_root defaults to <repo>/domains."""
    from agentic_ai.config import Settings

    s = Settings()
    assert s.domains_root.name == "domains"
    assert s.domains_root.is_absolute()
