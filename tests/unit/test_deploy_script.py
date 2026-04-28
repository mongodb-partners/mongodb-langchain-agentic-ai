"""Unit tests for `scripts/deploy.sh` — cheap input-validation surface.

Only the validation branches are tested here; the full compose-up path lives under
`tests/functional/` because it touches docker.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY = REPO_ROOT / "scripts" / "deploy.sh"


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(DEPLOY), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "COMPOSE": "true", "HEALTH_URL": "http://invalid.invalid"},
    )


def test_TC_E_053_no_arg_exits_nonzero() -> None:
    """REQ-E-053: no positional domain → usage + nonzero exit."""
    r = _run([])
    assert r.returncode != 0
    assert "usage" in r.stderr.lower()


def test_TC_E_053b_missing_domain_exits_nonzero() -> None:
    """REQ-E-053: unknown domain → usage + nonzero exit."""
    r = _run(["does_not_exist"])
    assert r.returncode != 0
    assert "not found" in r.stderr.lower()


def test_TC_E_053c_traversal_domain_exits_nonzero() -> None:
    """REQ-E-EC-001 at the script boundary: path separators rejected early."""
    r = _run(["../evil"])
    assert r.returncode != 0
    assert "simple identifier" in r.stderr.lower() or "not found" in r.stderr.lower()
