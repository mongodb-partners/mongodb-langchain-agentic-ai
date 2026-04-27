"""Per-domain integration test: seed → vector-search → knowledge-graph search.

Each run targets a single pack under ``domains/<DOMAIN>/``. The test isolates its
writes into ``agentic_ai_<DOMAIN>`` (overridable via ``MONGODB_DB_PREFIX``) so
domains do not collide on a shared cluster.

Gated on ``ATLAS_URI``. Pick one domain per invocation with
``pytest -m integration --domain=healthcare``.

Covers:
- REQ-E-030 (seed reads from the active pack's seeds/ directory)
- REQ-E-041 (seeds exist for every shipped pack)
- REQ-E-043 (a domain-anchor phrase is retrievable after seeding)
"""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration


DOMAIN_ANCHORS = {
    "reference": {
        "query": "atlas vector search",
        "expected_phrase": "vectorSearch",
    },
    "healthcare": {
        "query": "first-line treatment for non-severe adult C. difficile",
        "expected_phrase": "vancomycin",
    },
    "finance": {
        "query": "Regulation E dispute rights consumer",
        "expected_phrase": "60 days",
    },
    "telco": {
        "query": "Device X ghost-call firmware bug",
        "expected_phrase": "airplane mode",
    },
    "retail": {
        "query": "standard return policy unopened merchandise",
        "expected_phrase": "30 days",
    },
}


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "domain" in metafunc.fixturenames:
        requested = metafunc.config.getoption("--domain") or [
            "reference", "healthcare", "finance", "telco", "retail"
        ]
        metafunc.parametrize("domain", requested)


def test_TC_E_INT_seed_and_search(
    atlas_uri: str, atlas_client, domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seed the chosen pack and prove its domain-anchor phrase is retrievable."""
    repo_root = Path(__file__).resolve().parents[2]
    db_prefix = os.environ.get("MONGODB_DB_PREFIX", "agentic_ai")
    db_name = f"{db_prefix}_{domain}"

    monkeypatch.setenv("DOMAIN", domain)
    monkeypatch.setenv("MONGODB_URI", atlas_uri)
    monkeypatch.setenv("MONGODB_DB", db_name)
    monkeypatch.setenv("DOMAINS_ROOT", str(repo_root / "domains"))

    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    pack = domain_pack.get_active_pack()
    assert pack.name == domain

    from agentic_ai.ingestion.seed import seed_all
    from agentic_ai.persistence.indexes import ensure_indexes
    from agentic_ai.persistence.vector_store import build_vector_store

    ensure_indexes()

    # Clean slate for this domain's DB so the test is repeatable.
    s = config.get_settings()
    db = atlas_client[db_name]
    for coll in (
        s.knowledge_base_collection,
        s.knowledge_graph_collection,
        s.llm_cache_collection,
        *(
            p.stem
            for p in (pack.seeds_dir / "operational").glob("*.json")
        ),
    ):
        db[coll].delete_many({})

    # Run the seeder.
    summary = seed_all()
    assert summary["knowledge_base"] >= 1, f"{domain}: nothing seeded into knowledge_base"
    for op_name, count in summary["operational"].items():
        assert op_name in pack.allow_list, (
            f"seed landed in '{op_name}' which is not in pack '{domain}' allow_list {sorted(pack.allow_list)}"
        )
        assert count > 0, f"{domain}/{op_name}: seed count zero"

    # Spot-check the knowledge base. Atlas Vector Search is eventually
    # consistent — poll for up to 60 s.
    anchor = DOMAIN_ANCHORS[domain]
    vs = build_vector_store()
    deadline = time.time() + 60.0
    matched = False
    last_hits: list[Any] = []
    while time.time() < deadline:
        try:
            last_hits = vs.similarity_search(anchor["query"], k=4)
        except Exception:  # vector index not yet ready
            last_hits = []
            time.sleep(3)
            continue
        if any(anchor["expected_phrase"].lower() in h.page_content.lower() for h in last_hits):
            matched = True
            break
        time.sleep(3)
    assert matched, (
        f"{domain}: query {anchor['query']!r} did not surface expected phrase "
        f"{anchor['expected_phrase']!r}. Last hits: "
        f"{[h.page_content[:80] for h in last_hits]!r}"
    )

    # Sanity: the pack's operational collections exist and have at least one doc.
    for coll_name in pack.allow_list:
        count = db[coll_name].count_documents({})
        assert count > 0, f"{domain}: operational collection {coll_name!r} is empty after seed"

    # Unique marker round-trip (diagnostic only; not strictly required for the above).
    marker = f"per-domain-marker-{uuid.uuid4()}"
    db[s.knowledge_base_collection].insert_one(
        {"text": marker, "source": "diag"}
    )
    # No vector for this direct insert; just confirm writes reach this DB.
    assert db[s.knowledge_base_collection].count_documents({"text": marker}) == 1

    # Leave the domain DB populated for functional tier; tests are isolated by db_name.
