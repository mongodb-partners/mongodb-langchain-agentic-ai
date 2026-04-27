"""Functional-tier fixtures.

These tests stand up the full compose stack under a chosen DOMAIN, seed the pack's
fixtures into an isolated Atlas database, smoke-test the HTTP surface, then tear
the stack down.

Requires:
- docker + `docker compose` on PATH
- A real Atlas connection via the project's `.env` (or env vars)
- The functional marker is enabled (`pytest -m functional`)

The `compose_stack` fixture is parameterized over the `--domain` CLI option; pass
one domain at a time so runs stay short and failures point at a single pack.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOST_PORT = os.environ.get("AGENTIC_AI_PORT", "8011")
DEFAULT_BASE_URL = f"http://localhost:{HOST_PORT}"
DEFAULT_HEALTH_URL = f"{DEFAULT_BASE_URL}/health"
DEFAULT_SHIPPED = ("reference", "healthcare", "finance", "telco", "retail")


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "domain" in metafunc.fixturenames:
        requested = metafunc.config.getoption("--domain") or list(DEFAULT_SHIPPED)
        metafunc.parametrize("domain", requested, scope="session")


def _require_tool(name: str) -> None:
    if shutil.which(name) is None:
        pytest.skip(f"{name} is required for functional tests")


def _wait_for_health(url: str, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            last_err = exc
        time.sleep(3)
    raise RuntimeError(f"service did not become healthy at {url} within {timeout}s: {last_err}")


@pytest.fixture(scope="session")
def compose_stack(request: pytest.FixtureRequest, domain: str) -> Iterator[dict[str, str]]:
    """Bring up the compose stack for a single domain and yield the base URL."""
    _require_tool("docker")
    if not os.environ.get("ATLAS_URI") and not (REPO_ROOT / ".env").is_file():
        pytest.skip("no ATLAS_URI or .env; functional tests require real Atlas creds")

    db_prefix = os.environ.get("MONGODB_DB_PREFIX", "agentic_ai")
    env = {
        **os.environ,
        "DOMAIN": domain,
        "MONGODB_DB": f"{db_prefix}_{domain}",
    }

    # Always tear any prior agentic_ai stack down so each parametrized domain
    # starts from a clean slate — previous runs may have left the container up.
    subprocess.run(
        ["docker", "compose", "down"], cwd=REPO_ROOT, env=env, check=False
    )

    up = subprocess.run(
        ["docker", "compose", "up", "-d"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if up.returncode != 0:
        pytest.fail(f"docker compose up failed: {up.stderr}")

    try:
        _wait_for_health(DEFAULT_HEALTH_URL, timeout=180.0)

        # Drop the per-domain DB before seeding. The seeder is not fully
        # idempotent (operational insert_many has no upsert, add_texts appends);
        # integration-tier runs leave data behind, and the intent of functional
        # is a clean, reproducible boot. Integration already exercises the
        # mid-run cleanup path.
        atlas_uri = os.environ.get("ATLAS_URI") or os.environ.get("MONGODB_URI")
        if atlas_uri:
            try:
                from pymongo import MongoClient

                client: MongoClient = MongoClient(atlas_uri)
                client.drop_database(env["MONGODB_DB"])
                client.close()
            except Exception as exc:  # pragma: no cover — diagnostic only
                print(f"warning: could not pre-drop {env['MONGODB_DB']}: {exc}")

        seed = subprocess.run(
            ["docker", "compose", "exec", "-T", "agentic_ai", "agentic-ai", "seed"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )
        if seed.returncode != 0:
            pytest.fail(f"agentic-ai seed failed for {domain}: {seed.stderr}\n{seed.stdout}")

        yield {
            "domain": domain,
            "base_url": DEFAULT_BASE_URL,
            "health_url": DEFAULT_HEALTH_URL,
            "mongodb_db": env["MONGODB_DB"],
        }
    finally:
        if not request.config.getoption("--keep-stack"):
            subprocess.run(
                ["docker", "compose", "down"],
                cwd=REPO_ROOT,
                env=env,
                check=False,
            )
