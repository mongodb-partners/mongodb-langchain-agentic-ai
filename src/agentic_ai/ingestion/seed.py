"""Seed loader — idempotently populates the knowledge base, knowledge graph, and operational data.

Reads JSON fixtures from the active domain pack's ``seeds/`` directory (resolved via
``DOMAIN`` + ``DOMAINS_ROOT`` through :mod:`agentic_ai.domain_pack`). Swapping packs
is a pure environment change — no code edits, no rebuild.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from langchain_core.documents import Document

from ..domain_pack import db_for, get_active_pack
from ..persistence.graph_store import build_graph_store
from ..persistence.mongo import get_db
from ..persistence.vector_store import build_vector_store

log = logging.getLogger(__name__)


def _default_seeds_dir() -> Path:
    return get_active_pack().seeds_dir


def _read_json(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a JSON array")
    return data


def seed_knowledge_base(*, seeds_dir: Path | None = None, db_name: str | None = None) -> int:
    """Load ``knowledge_base.json`` and write each doc as an embedded chunk."""
    seeds_dir = seeds_dir or _default_seeds_dir()
    path = seeds_dir / "knowledge_base.json"
    if not path.exists():
        log.info("no knowledge_base.json at %s; skipping", path)
        return 0
    docs = _read_json(path)
    texts = [d["text"] for d in docs]
    metadatas = [d.get("metadata", {}) for d in docs]
    vs = build_vector_store(db_name=db_name)
    vs.add_texts(texts, metadatas=metadatas)
    log.info("seeded %d knowledge_base chunks", len(texts))
    return len(texts)


def seed_knowledge_graph(*, seeds_dir: Path | None = None, db_name: str | None = None) -> int:
    """Load ``knowledge_graph.json`` and extract triples via :class:`MongoDBGraphStore`."""
    seeds_dir = seeds_dir or _default_seeds_dir()
    path = seeds_dir / "knowledge_graph.json"
    if not path.exists():
        log.info("no knowledge_graph.json at %s; skipping", path)
        return 0
    rows = _read_json(path)
    documents = [Document(page_content=r["text"], metadata=r.get("metadata", {})) for r in rows]
    gs = build_graph_store(db_name=db_name)
    gs.add_documents(documents)
    log.info("seeded %d knowledge_graph docs", len(documents))
    return len(documents)


def seed_operational_data(*, seeds_dir: Path | None = None, db_name: str | None = None) -> dict[str, int]:
    """Bulk-insert each ``operational/<name>.json`` into the collection named ``<name>``."""
    seeds_dir = seeds_dir or _default_seeds_dir()
    op_dir = seeds_dir / "operational"
    if not op_dir.exists():
        log.info("no operational seeds at %s; skipping", op_dir)
        return {}
    counts: dict[str, int] = {}
    db = get_db(db_name)
    for fp in sorted(op_dir.glob("*.json")):
        rows = _read_json(fp)
        if not rows:
            counts[fp.stem] = 0
            continue
        db[fp.stem].insert_many(rows)
        counts[fp.stem] = len(rows)
    log.info("seeded operational collections: %s", counts)
    return counts


def seed_all(*, seeds_dir: Path | None = None) -> dict[str, Any]:
    """Run the three seeders in order and return a summary.

    Uses ``db_for(DOMAIN)`` so that each domain pack seeds into its own
    database (e.g. ``agentic_ai_healthcare``) rather than the shared default.
    """
    from ..config import get_settings

    domain = get_settings().domain
    db_name = db_for(domain)
    log.info("seeding domain=%s into db=%s", domain, db_name)
    return {
        "knowledge_base": seed_knowledge_base(seeds_dir=seeds_dir, db_name=db_name),
        "knowledge_graph": seed_knowledge_graph(seeds_dir=seeds_dir, db_name=db_name),
        "operational": seed_operational_data(seeds_dir=seeds_dir, db_name=db_name),
    }


def seed_all_domains() -> dict[str, dict[str, Any]]:
    """Seed every available domain pack in a single invocation.

    Iterates :func:`~agentic_ai.domain_pack.list_available`, ensures indexes for
    each domain's database, then runs the three seeders.  Returns a mapping of
    ``{domain_name: seed_all_result}``.
    """
    from ..domain_pack import db_for, get_active_pack, list_available
    from ..persistence.indexes import ensure_indexes

    results: dict[str, dict[str, Any]] = {}
    for pack_meta in list_available():
        domain = pack_meta["name"]
        pack = get_active_pack(domain)
        db_name = db_for(domain)
        log.info("seed --all: domain=%s db=%s", domain, db_name)
        ensure_indexes(db_name=db_name)
        results[domain] = {
            "knowledge_base": seed_knowledge_base(seeds_dir=pack.seeds_dir, db_name=db_name),
            "knowledge_graph": seed_knowledge_graph(seeds_dir=pack.seeds_dir, db_name=db_name),
            "operational": seed_operational_data(seeds_dir=pack.seeds_dir, db_name=db_name),
        }
    return results


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(seed_all())
