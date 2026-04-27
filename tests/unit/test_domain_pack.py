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


def test_TC_E_006b_malformed_yaml_raises(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pack.yaml that is not valid YAML raises DomainPackError naming the file."""
    bad_yaml = "name: p\ndescription: 'unclosed quote\nallow_list: [a]\n"
    _write_pack(_packs_root, "pbad", pack_yaml=bad_yaml, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "pbad")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=r"not valid YAML"):
        domain_pack.get_active_pack()


def test_TC_E_006c_non_mapping_yaml_raises(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pack.yaml whose top level is not a mapping (e.g. a bare list) is rejected."""
    _write_pack(_packs_root, "plist", pack_yaml="- a\n- b\n", prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "plist")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=r"mapping"):
        domain_pack.get_active_pack()


def test_TC_E_006d_allow_list_must_be_yaml_list(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """allow_list declared as a string (or any non-list) is rejected with a
    pointed error message; prevents silently-broken packs where the data
    agent's allow-list collapses into a character set.
    """
    yaml = textwrap.dedent(
        """\
        name: pscalar
        description: allow_list wrongly scalar
        allow_list: not-a-list
        """
    )
    _write_pack(_packs_root, "pscalar", pack_yaml=yaml, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "pscalar")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with pytest.raises(domain_pack.DomainPackError, match=r"allow_list must be a YAML list"):
        domain_pack.get_active_pack()


def test_TC_E_013_get_active_pack_caches_by_resolved_name(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-110: the pack cache is keyed on the resolved pack name. Calls for
    distinct names coexist (no ``maxsize=1`` anymore), and repeat calls for the
    same name return the same object.
    """
    _write_pack(_packs_root, "pone", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    _write_pack(_packs_root, "ptwo", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "pone")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    pone_a = domain_pack.get_active_pack()
    pone_b = domain_pack.get_active_pack("pone")
    ptwo_a = domain_pack.get_active_pack("ptwo")
    pone_c = domain_pack.get_active_pack()

    assert pone_a is pone_b  # same resolved name
    assert pone_a is pone_c  # cache hit on repeat
    assert pone_a is not ptwo_a  # distinct names → distinct objects


def test_TC_E_110a_explicit_domain_overrides_env(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-110: ``get_active_pack("healthcare")`` returns the healthcare
    pack even when env ``DOMAIN=finance`` — the explicit argument bypasses
    env resolution.
    """
    _write_pack(_packs_root, "finance", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    hc_yaml = textwrap.dedent(
        """\
        name: hc
        description: Healthcare pack.
        allow_list: [patients]
        """
    )
    _write_pack(_packs_root, "healthcare", pack_yaml=hc_yaml, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "finance")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    finance_pack = domain_pack.get_active_pack("finance")
    healthcare_pack = domain_pack.get_active_pack("healthcare")

    assert finance_pack.seeds_dir == _packs_root / "finance" / "seeds"
    assert healthcare_pack.description == "Healthcare pack."
    assert healthcare_pack.allow_list == frozenset({"patients"})
    # Env is still "finance" but explicit arg won.
    assert finance_pack is not healthcare_pack


def test_TC_E_110b_multiple_domains_cached_independently(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-110: two distinct domains cache side-by-side; second call for the
    first domain returns the same object (true cache hit)."""
    _write_pack(_packs_root, "finance", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    _write_pack(_packs_root, "retail", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    f1 = domain_pack.get_active_pack("finance")
    r1 = domain_pack.get_active_pack("retail")
    f2 = domain_pack.get_active_pack("finance")

    assert f1 is f2  # cache hit
    assert f1 is not r1  # distinct packs


def test_TC_INV_102_no_arg_equals_env_domain(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INV-102: ``get_active_pack()`` with no arg resolves env ``DOMAIN``."""
    _write_pack(_packs_root, "envpack", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    monkeypatch.setenv("DOMAIN", "envpack")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    implicit = domain_pack.get_active_pack()
    explicit = domain_pack.get_active_pack("envpack")
    assert implicit is explicit


def test_TC_E_EC_100_invalid_name_raises(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-EC-100: names with path separators or '..' are rejected."""
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()
    for bad in ("../finance", "foo/bar", "a\\b", ""):
        with pytest.raises(domain_pack.DomainPackError):
            domain_pack.get_active_pack(bad)


def test_TC_E_103_list_available_returns_every_valid_pack(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-E-103: list_available returns {name, description} for every pack."""
    _write_pack(_packs_root, "finance", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    hc_yaml = textwrap.dedent(
        """\
        name: hc
        description: HC desc.
        allow_list: [a]
        """
    )
    _write_pack(_packs_root, "healthcare", pack_yaml=hc_yaml, prompts_py=_VALID_PROMPTS)
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    out = domain_pack.list_available()
    names = {p["name"] for p in out}
    assert names == {"finance", "healthcare"}
    hc = next(p for p in out if p["name"] == "healthcare")
    assert hc["description"] == "HC desc."


def test_TC_E_EC_101_list_available_skips_malformed(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-E-EC-101: malformed pack dirs are silently skipped, warning logged."""
    _write_pack(_packs_root, "ok", pack_yaml=_VALID_YAML, prompts_py=_VALID_PROMPTS)
    # Missing pack.yaml.
    _write_pack(_packs_root, "broken", pack_yaml=None, prompts_py=_VALID_PROMPTS)
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    with caplog.at_level("WARNING", logger="agentic_ai.domain_pack"):
        out = domain_pack.list_available()

    names = {p["name"] for p in out}
    assert names == {"ok"}
    assert any("broken" in rec.message for rec in caplog.records)


def test_TC_db_for_single_vs_multi_domain(
    _packs_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """db_for(None) returns Settings.mongodb_db verbatim (INV-103 alignment).
    db_for('finance') appends the domain as a suffix to the prefix."""
    monkeypatch.setenv("MONGODB_DB", "agentic_ai")
    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()

    assert domain_pack.db_for(None) == "agentic_ai"
    assert domain_pack.db_for("finance") == "agentic_ai_finance"
    assert domain_pack.db_for("retail") == "agentic_ai_retail"

    # Trailing underscore is normalized.
    monkeypatch.setenv("MONGODB_DB", "agentic_ai_")
    config.get_settings.cache_clear()
    assert domain_pack.db_for("finance") == "agentic_ai_finance"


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
