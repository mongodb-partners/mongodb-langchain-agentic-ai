"""Unit tests for :mod:`agentic_ai.domain_pack`.

Maps to REQ-E-002…REQ-E-005 and REQ-E-011 (see docs/specs/domain-packs/requirements.md).
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest


def _write_pack(
    root: Path,
    name: str,
    *,
    pack_yaml: str | None = None,
    prompts_py: str | None = None,
    seeds: bool = True,
) -> Path:
    pack = root / name
    pack.mkdir(parents=True, exist_ok=True)
    if pack_yaml is not None:
        (pack / "pack.yaml").write_text(pack_yaml, encoding="utf-8")
    if prompts_py is not None:
        (pack / "prompts.py").write_text(prompts_py, encoding="utf-8")
    if seeds:
        (pack / "seeds").mkdir(exist_ok=True)
    return pack


_VALID_YAML = textwrap.dedent(
    """\
    name: sample
    description: A test pack.
    allow_list:
      - orders
      - customers
    """
)

_VALID_PROMPTS = textwrap.dedent(
    """\
    SUPERVISOR_PROMPT = "supervisor-here"
    REASONING_PROMPT = "reasoning-here"
    DATA_PROMPT = "data-here"
    SEARCH_PROMPT = "search-here"
    WRITING_PROMPT = "writing-here"
    """
)


@pytest.fixture
def _clear_pack_cache() -> None:
    from agentic_ai import domain_pack

    domain_pack.get_active_pack.cache_clear()


@pytest.fixture
def _packs_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _clear_pack_cache: None
) -> Path:
    monkeypatch.setenv("DOMAINS_ROOT", str(tmp_path))
    from agentic_ai import config

    config.get_settings.cache_clear()
    return tmp_path


def test_TC_E_002_happy_path_loads_pack(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-002: pack resolved at domains_root/<DOMAIN>."""
    _write_pack(_packs_root, "sample", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "sample")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    pack = domain_pack.get_active_pack()
    assert pack.name == "sample"
    assert pack.description == "A test pack."
    assert pack.allow_list == frozenset({"orders", "customers"})
    assert pack.seeds_dir == _packs_root / "sample" / "seeds"
    assert pack.prompts.supervisor == "supervisor-here"
    assert pack.prompts.reasoning == "reasoning-here"
    assert pack.prompts.data == "data-here"
    assert pack.prompts.search == "search-here"
    assert pack.prompts.writing == "writing-here"


def test_TC_E_003_missing_pack_directory_raises(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-003: missing pack dir → DomainPackError."""
    monkeypatch.setenv("DOMAIN", "does_not_exist")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match="does_not_exist"):
        domain_pack.get_active_pack()


def test_TC_E_003b_missing_pack_yaml_raises(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-003: missing pack.yaml names the missing file."""
    _write_pack(_packs_root, "p1", pack_yaml=None, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "p1")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=r"pack\.yaml"):
        domain_pack.get_active_pack()


def test_TC_E_004_missing_prompts_py_raises(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-003: missing prompts.py names the missing file."""
    _write_pack(_packs_root, "p2", pack_yaml=_VALID_YAML, prompts_py=None)
    monkeypatch.setenv("DOMAIN", "p2")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=r"prompts\.py"):
        domain_pack.get_active_pack()


def test_TC_E_005_pack_yaml_schema_parsed(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-004: name, description, allow_list all populated."""
    yaml = textwrap.dedent(
        """\
        name: custom
        description: Custom pack for REQ-E-004.
        allow_list:
          - alpha
          - beta
          - gamma
        """
    )
    _write_pack(_packs_root, "custom", pack_yaml=yaml, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "custom")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    pack = domain_pack.get_active_pack()
    assert pack.name == "custom"
    assert pack.description.startswith("Custom pack")
    assert pack.allow_list == frozenset({"alpha", "beta", "gamma"})


@pytest.mark.parametrize("missing_key", ["name", "description", "allow_list"])
def test_TC_E_006_missing_pack_yaml_key_raises(
    missing_key: str, _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-005: pack.yaml missing a required key → DomainPackError names it."""
    fields = {"name": "p", "description": "d", "allow_list": "[a]"}
    del fields[missing_key]
    yaml = "\n".join(f"{k}: {v}" for k, v in fields.items()) + "\n"
    _write_pack(_packs_root, "p3", pack_yaml=yaml, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "p3")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=missing_key):
        domain_pack.get_active_pack()


@pytest.mark.parametrize(
    "missing_const",
    ["SUPERVISOR_PROMPT", "REASONING_PROMPT", "DATA_PROMPT", "SEARCH_PROMPT", "WRITING_PROMPT"],
)
def test_TC_E_012_missing_prompt_constant_raises(
    missing_const: str, _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-011: prompts.py missing any required constant → DomainPackError names it."""
    lines = [f'{c} = "x"' for c in
             ("SUPERVISOR_PROMPT", "REASONING_PROMPT", "DATA_PROMPT", "SEARCH_PROMPT", "WRITING_PROMPT")
             if c != missing_const]
    _write_pack(_packs_root, "p4", pack_yaml=_VALID_YAML, prompts_py="\n".join(lines) + "\n")
    monkeypatch.setenv("DOMAIN", "p4")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=missing_const):
        domain_pack.get_active_pack()


def test_get_prompts_delegates_to_active_pack(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_pack(_packs_root, "p5", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "p5")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    prompts = domain_pack.get_prompts()
    assert prompts.supervisor == "supervisor-here"
    assert prompts.writing == "writing-here"
