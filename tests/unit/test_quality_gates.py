"""Sub-phase 8: lint, typecheck, and domain-isolation quality gates (unit-level)."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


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
    """Core modules must not import industry-specific terms — domain is reached only via
    `agentic_ai.domain.*` or the seeds directory.
    """
    forbidden = [r"\btelco\b", r"\bgep\b", r"\bfinance\b", r"\bhealthcare\b", r"\bPHI\b"]
    core_roots = [REPO_ROOT / "src" / "agentic_ai"]
    offenders: list[str] = []
    for root in core_roots:
        for py in root.rglob("*.py"):
            rel = py.relative_to(REPO_ROOT)
            if "domain" in rel.parts:
                continue
            text = py.read_text(encoding="utf-8").lower()
            for pat in forbidden:
                if re.search(pat, text):
                    offenders.append(f"{rel}: matched /{pat}/")
    assert not offenders, "core code leaked industry-specific terms:\n" + "\n".join(offenders)


def test_TC_08_051_core_does_not_read_domain_seeds_directly() -> None:
    """Core persistence/tools/agents must not read `domain/seeds/` directly — only the
    ingestion layer does. This keeps the swap boundary clean.
    """
    core_dirs = ["persistence", "tools", "agents", "server"]
    hits: list[str] = []
    for sub in core_dirs:
        for py in (REPO_ROOT / "src" / "agentic_ai" / sub).rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            if "domain/seeds" in text or "domain.seeds" in text:
                hits.append(str(py.relative_to(REPO_ROOT)))
    assert not hits, f"core code referenced domain/seeds: {hits}"


def test_TC_08_052_domain_swap_only_touches_one_directory() -> None:
    """Structural assertion: everything industry-specific lives under src/agentic_ai/domain/."""
    domain_dir = REPO_ROOT / "src" / "agentic_ai" / "domain"
    assert (domain_dir / "prompts.py").exists()
    assert (domain_dir / "seeds").is_dir()
