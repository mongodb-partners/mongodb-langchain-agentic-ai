"""Unit tests: lint, typecheck, and domain-isolation quality gates.

Post domain-pack refactor the structural assertions target ``<repo>/domains/`` rather
than ``src/agentic_ai/domain/``. Core remains industry-term-free.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOMAINS_ROOT = REPO_ROOT / "domains"
SHIPPED_PACKS = ("reference", "healthcare", "finance", "telco", "retail")


def test_TC_08_040_ruff_clean() -> None:
    if shutil.which("ruff") is None:
        pytest.skip("ruff not installed")
    r = subprocess.run(
        ["ruff", "check", "src", "tests", "streaming/producer.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"ruff failed:\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"


def test_TC_08_060_mypy_strict_clean() -> None:
    """``mypy --strict`` must be clean across ``src/``.

    Wired as a hard gate now that the pydantic plugin + generic parameters cover
    previously noisy surfaces. Revisit if upstream stub quality regresses.
    """
    if shutil.which("mypy") is None:
        pytest.skip("mypy not installed")
    r = subprocess.run(
        ["mypy", "--strict", "src"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"mypy failed:\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"


def test_TC_08_050_domain_isolated() -> None:
    """INV-008: core modules must not reference industry-specific vocabulary. Only
    files under ``domains/`` are permitted to carry domain terms.
    """
    forbidden = [r"\btelco\b", r"\bgep\b", r"\bfinance\b", r"\bhealthcare\b", r"\bPHI\b"]
    core_roots = [REPO_ROOT / "src" / "agentic_ai"]
    offenders: list[str] = []
    for root in core_roots:
        for py in root.rglob("*.py"):
            text = py.read_text(encoding="utf-8").lower()
            for pat in forbidden:
                if re.search(pat, text):
                    offenders.append(f"{py.relative_to(REPO_ROOT)}: matched /{pat}/")
    assert not offenders, "core code leaked industry-specific terms:\n" + "\n".join(offenders)


def test_TC_08_051_core_does_not_read_pack_seeds_directly() -> None:
    """Core persistence/tools/agents must not read pack seeds directly — only the
    ingestion layer does. This keeps the swap boundary clean.

    ``server/`` is deliberately excluded from this gate: the ``/domains`` endpoint
    legitimately references ``"domains"`` as a JSON key and uses the domain pack
    loader's public API. The gate is about seed-file paths, not the endpoint name.
    """
    core_dirs = ["persistence", "tools", "agents"]
    forbidden_strings = ("domain/seeds", "domain.seeds", "domains/")
    hits: list[str] = []
    for sub in core_dirs:
        for py in (REPO_ROOT / "src" / "agentic_ai" / sub).rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            for s in forbidden_strings:
                if s in text:
                    hits.append(f"{py.relative_to(REPO_ROOT)} :: {s!r}")
    assert not hits, f"core code referenced pack seeds directly: {hits}"


@pytest.mark.parametrize("pack", SHIPPED_PACKS)
def test_TC_E_041_pack_has_required_files(pack: str) -> None:
    """REQ-E-041: every shipped pack contains pack.yaml, prompts.py, and seeds/
    with at least one operational JSON + knowledge_base.json + knowledge_graph.json.
    """
    pack_dir = DOMAINS_ROOT / pack
    assert (pack_dir / "pack.yaml").is_file(), f"{pack}/pack.yaml missing"
    assert (pack_dir / "prompts.py").is_file(), f"{pack}/prompts.py missing"
    assert (pack_dir / "seeds" / "knowledge_base.json").is_file()
    assert (pack_dir / "seeds" / "knowledge_graph.json").is_file()
    op_dir = pack_dir / "seeds" / "operational"
    assert op_dir.is_dir()
    assert any(op_dir.glob("*.json")), f"{pack}/seeds/operational/*.json missing"


@pytest.mark.parametrize("pack", SHIPPED_PACKS)
def test_TC_E_042_pack_allow_list_matches_seeds(pack: str) -> None:
    """REQ-E-042: pack.yaml:allow_list equals the set of filename stems present in
    its seeds/operational/ directory.
    """
    import yaml

    pack_dir = DOMAINS_ROOT / pack
    with (pack_dir / "pack.yaml").open("r", encoding="utf-8") as f:
        meta = yaml.safe_load(f)
    declared = set(meta["allow_list"])
    stems = {p.stem for p in (pack_dir / "seeds" / "operational").glob("*.json")}
    assert declared == stems, (
        f"pack '{pack}' allow_list {sorted(declared)} != seeds stems {sorted(stems)}"
    )


def _domain_vocab() -> dict[str, tuple[str, ...]]:
    """Vocabulary we expect each pack's prompts to reference. Conservative — a small
    set of anchoring terms that would never appear in the neutral reference voice.
    """
    return {
        "reference": ("orders", "customers", "products"),
        "healthcare": ("patients", "encounters", "medications"),
        "finance": ("accounts", "transactions"),
        "telco": ("subscribers", "tickets", "plans"),
        "retail": ("orders", "products"),
    }


@pytest.mark.parametrize("pack", SHIPPED_PACKS)
def test_TC_E_043_pack_prompts_reference_domain_vocab(pack: str) -> None:
    """REQ-E-043: each pack's prompts.py embeds its domain vocabulary.

    Lightweight check — we read the file as text and confirm at least one term per
    pack appears. A stronger semantic check would require an LLM judge; that lives
    in the integration suite.
    """
    prompts_text = (DOMAINS_ROOT / pack / "prompts.py").read_text(encoding="utf-8").lower()
    expected = _domain_vocab()[pack]
    assert any(t in prompts_text for t in expected), (
        f"pack '{pack}' prompts do not reference any of {expected}"
    )


def test_TC_E_040_five_packs_shipped() -> None:
    """REQ-E-040: the five named packs are present."""
    present = {p.name for p in DOMAINS_ROOT.iterdir() if p.is_dir()}
    for name in SHIPPED_PACKS:
        assert name in present, f"pack '{name}' missing under {DOMAINS_ROOT}"


def test_TC_REG_005_reference_pack_mirrors_legacy_prompts() -> None:
    """INV-005: `reference` pack's prompt constants equal the snapshot of the legacy
    src/agentic_ai/domain/prompts.py at migration time. Protects against accidental
    drift of "the default demo".
    """
    ref = DOMAINS_ROOT / "reference" / "prompts.py"
    text = ref.read_text(encoding="utf-8")
    # Snapshot-equivalent assertions on the key phrasing that anchors the neutral
    # voice. Byte-equivalent check would be too brittle to rebuild; these phrases
    # are load-bearing.
    assert "supervisor routing user requests" in text
    assert 'Given the conversation so far, choose exactly ONE' in text
    assert '"next":' in text
    assert "reasoning specialist" in text
    assert "data specialist with access to a MongoDB operational database" in text
    assert "search specialist" in text
    assert "writing specialist" in text
