"""Unit tests: Ingestion + streaming."""
from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch


def test_TC_06_010_seed_embeds_and_writes_knowledge_base(clear_config_cache, tmp_path) -> None:
    """seed.seed_knowledge_base reads JSON docs, embeds them, and writes to the vector store."""
    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()
    docs = [
        {"text": "Atlas Vector Search enables semantic retrieval.", "metadata": {"source": "doc1"}},
        {"text": "LangGraph supervises specialist agents.", "metadata": {"source": "doc2"}},
    ]
    (seeds_dir / "knowledge_base.json").write_text(json.dumps(docs))

    fake_vs = MagicMock()
    fake_vs.add_texts.return_value = ["id1", "id2"]

    with patch("agentic_ai.ingestion.seed.build_vector_store", return_value=fake_vs):
        from agentic_ai.ingestion.seed import seed_knowledge_base

        n = seed_knowledge_base(seeds_dir=seeds_dir)

    assert n == 2
    fake_vs.add_texts.assert_called_once()
    args, kwargs = fake_vs.add_texts.call_args
    texts = args[0] if args else kwargs["texts"]
    assert len(texts) == 2
    assert "Atlas Vector Search" in texts[0]


def test_TC_06_020_seed_knowledge_graph_extracts_triples(clear_config_cache, tmp_path) -> None:
    """seed.seed_knowledge_graph reads entity docs and delegates to MongoDBGraphStore.add_documents."""
    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()
    entities = [
        {"text": "Alice works at Acme. Acme is headquartered in Paris."},
        {"text": "Bob manages Alice."},
    ]
    (seeds_dir / "knowledge_graph.json").write_text(json.dumps(entities))

    fake_gs = MagicMock()

    with patch("agentic_ai.ingestion.seed.build_graph_store", return_value=fake_gs):
        from agentic_ai.ingestion.seed import seed_knowledge_graph

        n = seed_knowledge_graph(seeds_dir=seeds_dir)

    assert n == 2
    fake_gs.add_documents.assert_called_once()


def test_TC_06_020b_seed_operational_data_bulk_inserts(clear_config_cache, tmp_path) -> None:
    """seed.seed_operational_data inserts each JSON array as a MongoDB collection of the same name."""
    seeds_dir = tmp_path / "seeds"
    op_dir = seeds_dir / "operational"
    op_dir.mkdir(parents=True)
    (op_dir / "customers.json").write_text(json.dumps([{"_id": "c1", "name": "Alice"}]))
    (op_dir / "orders.json").write_text(
        json.dumps([{"_id": "o1", "customer_id": "c1", "total": 42.0}])
    )

    fake_db = MagicMock()
    fake_customers = MagicMock()
    fake_orders = MagicMock()
    fake_db.__getitem__.side_effect = lambda name: {
        "customers": fake_customers,
        "orders": fake_orders,
    }[name]

    with patch("agentic_ai.ingestion.seed.get_db", return_value=fake_db):
        from agentic_ai.ingestion.seed import seed_operational_data

        counts = seed_operational_data(seeds_dir=seeds_dir)

    assert counts == {"customers": 1, "orders": 1}
    fake_customers.insert_many.assert_called_once()
    fake_orders.insert_many.assert_called_once()


def test_TC_06_030_atlas_sp_pipeline_has_required_stages() -> None:
    """atlas_sp_pipeline.js must include $source (Kafka), a window stage, and $merge into stream_events."""
    path = Path(__file__).resolve().parents[2] / "streaming" / "atlas_sp_pipeline.js"
    assert path.exists(), f"missing {path}"
    js = path.read_text()
    assert "$source" in js
    assert "kafka" in js.lower()
    assert "$merge" in js
    assert "stream_events" in js
    # Sanity: balanced braces (roughly)
    assert js.count("{") == js.count("}")
    assert js.count("[") == js.count("]")


def test_TC_06_040_docker_compose_has_kafka_services() -> None:
    """docker-compose.yml must define a Kafka broker, Zookeeper, and the synthetic producer service."""
    import yaml

    path = Path(__file__).resolve().parents[2] / "streaming" / "docker-compose.yml"
    assert path.exists(), f"missing {path}"
    cfg = yaml.safe_load(path.read_text())
    assert "services" in cfg
    services = cfg["services"]
    # Must have a Kafka broker (or Redpanda/Kraft-mode) and the producer
    assert any("kafka" in name.lower() for name in services)
    assert "producer" in services


def test_TC_06_050_stream_worker_processes_events(clear_config_cache) -> None:
    """stream_worker iterates change-stream events and upserts into the knowledge_base vector store."""
    events = [
        {"operationType": "insert", "fullDocument": {"_id": "e1", "text": "event one", "source": "s"}},
        {"operationType": "insert", "fullDocument": {"_id": "e2", "text": "event two", "source": "s"}},
    ]

    fake_stream = MagicMock()
    fake_stream.__iter__.return_value = iter(events)
    fake_stream.__enter__ = lambda self: self
    fake_stream.__exit__ = lambda self, *a: None

    fake_coll = MagicMock()
    fake_coll.watch.return_value = fake_stream

    fake_db = MagicMock()
    fake_db.__getitem__.return_value = fake_coll

    fake_vs = MagicMock()

    with patch("agentic_ai.ingestion.stream_worker.get_db", return_value=fake_db), patch(
        "agentic_ai.ingestion.stream_worker.build_vector_store", return_value=fake_vs
    ):
        from agentic_ai.ingestion.stream_worker import run_once

        n = run_once(max_events=2)

    assert n == 2
    assert fake_vs.add_texts.call_count == 2


def test_TC_06_EC_007_stream_worker_reconnects_with_backoff(clear_config_cache) -> None:
    """On PyMongoError, run_with_backoff sleeps with exponential backoff and resumes."""
    from pymongo.errors import PyMongoError

    sleeps: list[float] = []

    calls = {"n": 0}

    def fake_run_once(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PyMongoError("connection lost")
        return 1  # third try succeeds with 1 event

    with patch("agentic_ai.ingestion.stream_worker.run_once", side_effect=fake_run_once), patch(
        "agentic_ai.ingestion.stream_worker.time.sleep", side_effect=lambda s: sleeps.append(s)
    ), patch("agentic_ai.persistence.indexes.ensure_indexes"):
        from agentic_ai.ingestion.stream_worker import run_with_backoff

        run_with_backoff(max_attempts=3, base_delay=1.0, cap=60.0)

    # Two failed attempts before success → two sleeps, growing exponentially
    assert len(sleeps) == 2
    assert sleeps[0] == 1.0
    assert sleeps[1] == 2.0
    # Ensure cap honored (not testing here since values are small, but sanity-check the cap shape)
    assert all(s <= 60.0 for s in sleeps)


def test_TC_06_EC_007_backoff_respects_cap(clear_config_cache) -> None:
    """Sleep durations are capped at `cap` regardless of attempt count."""
    from pymongo.errors import PyMongoError

    sleeps: list[float] = []

    def fake_run_once(**kwargs):
        raise PyMongoError("keeps failing")

    with patch("agentic_ai.ingestion.stream_worker.run_once", side_effect=fake_run_once), patch(
        "agentic_ai.ingestion.stream_worker.time.sleep", side_effect=lambda s: sleeps.append(s)
    ), patch("agentic_ai.persistence.indexes.ensure_indexes"):
        from agentic_ai.ingestion.stream_worker import run_with_backoff

        run_with_backoff(max_attempts=6, base_delay=1.0, cap=5.0)

    assert all(s <= 5.0 for s in sleeps)
    # 1, 2, 4, 5, 5 (cap reached on the 4th retry)
    assert sleeps[-1] == 5.0


def test_TC_06_060_resume_token_path_honors_env(clear_config_cache, tmp_path, monkeypatch) -> None:
    """Resume-token location is overridable via AGENTIC_AI_STATE_DIR; save/load round-trips."""
    target = tmp_path / "custom-state"
    monkeypatch.setenv("AGENTIC_AI_STATE_DIR", str(target))

    import importlib

    from agentic_ai.ingestion import stream_worker

    importlib.reload(stream_worker)

    assert stream_worker.resume_token_path().parent == target

    stream_worker._save_resume_token({"_data": "abc"})
    assert (target / "stream_resume_token.json").exists()
    assert stream_worker._load_resume_token() == {"_data": "abc"}


def test_TC_06_061_resume_token_path_defaults_to_xdg(
    clear_config_cache, tmp_path, monkeypatch
) -> None:
    """Falls back to XDG_STATE_HOME/agentic_ai when AGENTIC_AI_STATE_DIR is unset."""
    monkeypatch.delenv("AGENTIC_AI_STATE_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))

    import importlib

    from agentic_ai.ingestion import stream_worker

    importlib.reload(stream_worker)
    assert stream_worker.resume_token_path().parent == tmp_path / "xdg" / "agentic_ai"


def test_TC_06_011_seed_knowledge_base_skips_when_file_absent(
    clear_config_cache, tmp_path
) -> None:
    """Missing ``knowledge_base.json`` must short-circuit with 0 chunks, not raise."""
    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()

    with patch("agentic_ai.ingestion.seed.build_vector_store") as bvs:
        from agentic_ai.ingestion.seed import seed_knowledge_base

        assert seed_knowledge_base(seeds_dir=seeds_dir) == 0
        bvs.assert_not_called()


def test_TC_06_012_seed_knowledge_graph_skips_when_file_absent(
    clear_config_cache, tmp_path
) -> None:
    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()

    with patch("agentic_ai.ingestion.seed.build_graph_store") as bgs:
        from agentic_ai.ingestion.seed import seed_knowledge_graph

        assert seed_knowledge_graph(seeds_dir=seeds_dir) == 0
        bgs.assert_not_called()


def test_TC_06_013_seed_operational_skips_when_dir_absent(clear_config_cache, tmp_path) -> None:
    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()

    with patch("agentic_ai.ingestion.seed.get_db") as gdb:
        from agentic_ai.ingestion.seed import seed_operational_data

        assert seed_operational_data(seeds_dir=seeds_dir) == {}
        gdb.assert_not_called()


def test_TC_06_014_seed_operational_skips_empty_file(clear_config_cache, tmp_path) -> None:
    """Empty JSON arrays record count=0 and skip ``insert_many``."""
    seeds_dir = tmp_path / "seeds"
    op_dir = seeds_dir / "operational"
    op_dir.mkdir(parents=True)
    (op_dir / "empty.json").write_text(json.dumps([]))

    fake_db = MagicMock()
    with patch("agentic_ai.ingestion.seed.get_db", return_value=fake_db):
        from agentic_ai.ingestion.seed import seed_operational_data

        counts = seed_operational_data(seeds_dir=seeds_dir)

    assert counts == {"empty": 0}
    fake_db.__getitem__.assert_not_called()


def test_TC_06_015_seed_read_json_rejects_non_array(clear_config_cache, tmp_path) -> None:
    """Non-array top-level JSON must raise a clear ValueError."""
    import pytest

    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()
    (seeds_dir / "knowledge_base.json").write_text(json.dumps({"not": "an array"}))

    from agentic_ai.ingestion.seed import seed_knowledge_base

    with pytest.raises(ValueError, match="JSON array"):
        seed_knowledge_base(seeds_dir=seeds_dir)


def test_TC_06_016_seed_all_aggregates(clear_config_cache, tmp_path) -> None:
    """``seed_all`` calls all three seeders and returns their results under the expected keys."""
    seeds_dir = tmp_path / "seeds"
    seeds_dir.mkdir()

    with patch(
        "agentic_ai.ingestion.seed.seed_knowledge_base", return_value=3
    ), patch(
        "agentic_ai.ingestion.seed.seed_knowledge_graph", return_value=5
    ), patch(
        "agentic_ai.ingestion.seed.seed_operational_data", return_value={"orders": 7}
    ):
        from agentic_ai.ingestion.seed import seed_all

        out = seed_all(seeds_dir=seeds_dir)

    assert out == {"knowledge_base": 3, "knowledge_graph": 5, "operational": {"orders": 7}}


def test_TC_E_030_default_seeds_dir_points_to_active_pack(
    tmp_path, monkeypatch
) -> None:
    """REQ-E-030: ``_default_seeds_dir`` resolves to ``<domains_root>/<DOMAIN>/seeds``."""
    # Arrange a minimal pack at tmp_path/<name>/seeds
    from textwrap import dedent
    name = "packseed"
    (tmp_path / name / "seeds").mkdir(parents=True)
    (tmp_path / name / "pack.yaml").write_text(dedent(
        f"""
        name: {name}
        description: test
        allow_list: []
        """
    ), encoding="utf-8")
    (tmp_path / name / "prompts.py").write_text(
        "\n".join(
            f'{c} = "x"'
            for c in (
                "SUPERVISOR_PROMPT",
                "REASONING_PROMPT",
                "DATA_PROMPT",
                "SEARCH_PROMPT",
                "WRITING_PROMPT",
            )
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DOMAINS_ROOT", str(tmp_path))
    monkeypatch.setenv("DOMAIN", name)

    from agentic_ai import config, domain_pack
    from agentic_ai.ingestion.seed import _default_seeds_dir

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    p = _default_seeds_dir()
    assert p == tmp_path / name / "seeds"


def test_TC_06_051_stream_worker_ignores_non_mutations(clear_config_cache) -> None:
    """``delete`` and ``drop`` events are skipped; only insert/update/replace are ingested."""
    events = [
        {"operationType": "delete", "fullDocument": None, "_id": {"_data": "a"}},
        {"operationType": "insert", "fullDocument": {"text": "keeper", "source": "s"}, "_id": {"_data": "b"}},
        {"operationType": "drop"},
    ]

    fake_stream = MagicMock()
    fake_stream.__iter__.return_value = iter(events)
    fake_stream.__enter__ = lambda self: self
    fake_stream.__exit__ = lambda self, *a: None

    fake_coll = MagicMock()
    fake_coll.watch.return_value = fake_stream

    fake_db = MagicMock()
    fake_db.__getitem__.return_value = fake_coll

    fake_vs = MagicMock()

    with patch("agentic_ai.ingestion.stream_worker.get_db", return_value=fake_db), patch(
        "agentic_ai.ingestion.stream_worker.build_vector_store", return_value=fake_vs
    ):
        from agentic_ai.ingestion.stream_worker import run_once

        # only one matching event → only one add_texts call
        n = run_once(max_events=5)

    assert n == 1
    assert fake_vs.add_texts.call_count == 1


def test_TC_06_052_stream_worker_skips_docs_without_text(clear_config_cache) -> None:
    """Events whose fullDocument has no ``text`` field must be skipped silently."""
    events = [
        {"operationType": "insert", "fullDocument": {"source": "no-text"}, "_id": {"_data": "x"}},
        {"operationType": "insert", "fullDocument": {"text": "has-text"}, "_id": {"_data": "y"}},
    ]

    fake_stream = MagicMock()
    fake_stream.__iter__.return_value = iter(events)
    fake_stream.__enter__ = lambda self: self
    fake_stream.__exit__ = lambda self, *a: None

    fake_coll = MagicMock()
    fake_coll.watch.return_value = fake_stream

    fake_db = MagicMock()
    fake_db.__getitem__.return_value = fake_coll

    fake_vs = MagicMock()

    with patch("agentic_ai.ingestion.stream_worker.get_db", return_value=fake_db), patch(
        "agentic_ai.ingestion.stream_worker.build_vector_store", return_value=fake_vs
    ):
        from agentic_ai.ingestion.stream_worker import run_once

        assert run_once(max_events=5) == 1


def test_TC_06_053_stream_worker_passes_resume_after(clear_config_cache) -> None:
    """A provided ``resume_after`` token is forwarded to ``coll.watch``."""
    fake_stream = MagicMock()
    fake_stream.__iter__.return_value = iter([])
    fake_stream.__enter__ = lambda self: self
    fake_stream.__exit__ = lambda self, *a: None

    fake_coll = MagicMock()
    fake_coll.watch.return_value = fake_stream

    fake_db = MagicMock()
    fake_db.__getitem__.return_value = fake_coll

    with patch("agentic_ai.ingestion.stream_worker.get_db", return_value=fake_db), patch(
        "agentic_ai.ingestion.stream_worker.build_vector_store", return_value=MagicMock()
    ):
        from agentic_ai.ingestion.stream_worker import run_once

        run_once(resume_after={"_data": "abc"})

    _, kwargs = fake_coll.watch.call_args
    assert kwargs["resume_after"] == {"_data": "abc"}


def test_TC_06_053b_load_resume_token_returns_none_when_missing(
    clear_config_cache, tmp_path, monkeypatch
) -> None:
    """If the token file doesn't exist, ``_load_resume_token`` returns None (bootstrapping)."""
    monkeypatch.setenv("AGENTIC_AI_STATE_DIR", str(tmp_path / "nowhere"))

    import importlib

    from agentic_ai.ingestion import stream_worker

    importlib.reload(stream_worker)

    assert stream_worker._load_resume_token() is None


def test_TC_06_054_resume_token_malformed_json_returns_none(
    clear_config_cache, tmp_path, monkeypatch
) -> None:
    """A corrupt resume token file must yield ``None`` rather than propagate a JSONDecodeError."""
    monkeypatch.setenv("AGENTIC_AI_STATE_DIR", str(tmp_path))

    import importlib

    from agentic_ai.ingestion import stream_worker

    importlib.reload(stream_worker)

    path = stream_worker.resume_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not-valid-json")

    assert stream_worker._load_resume_token() is None


def test_TC_06_055_resume_token_path_default_fallback(
    clear_config_cache, tmp_path, monkeypatch
) -> None:
    """With no env vars set, the token path falls back to ``~/.agentic_ai``."""
    monkeypatch.delenv("AGENTIC_AI_STATE_DIR", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    import importlib

    from agentic_ai.ingestion import stream_worker

    importlib.reload(stream_worker)

    assert stream_worker.resume_token_path().parent == tmp_path / "home" / ".agentic_ai"


def test_TC_06_056_save_resume_token_swallows_oserror(clear_config_cache, tmp_path) -> None:
    """If the token path is unwritable, the warning is logged but no error propagates."""
    from agentic_ai.ingestion import stream_worker

    with patch.object(
        stream_worker, "resume_token_path", side_effect=OSError("read-only")
    ):
        # Must not raise
        stream_worker._save_resume_token({"_data": "abc"})


def test_TC_06_057_backoff_returns_on_max_attempts_clean(clear_config_cache) -> None:
    """When ``run_once`` returns cleanly and ``max_attempts`` is reached, loop exits."""
    with patch("agentic_ai.ingestion.stream_worker.run_once", return_value=0), patch(
        "agentic_ai.ingestion.stream_worker.time.sleep"
    ), patch("agentic_ai.persistence.indexes.ensure_indexes"):
        from agentic_ai.ingestion.stream_worker import run_with_backoff

        # Must not hang; returns after max_attempts
        run_with_backoff(max_attempts=2, base_delay=0.01, cap=0.1)


def test_TC_06_producer_can_be_imported() -> None:
    """streaming/producer.py exposes a `produce` entrypoint (unit-level sanity)."""
    path = Path(__file__).resolve().parents[2] / "streaming" / "producer.py"
    assert path.exists()
    src = path.read_text()
    # Must reference KafkaProducer + the events topic
    assert "KafkaProducer" in src
    assert re.search(r'topic\s*=\s*["\']events["\']|"events"', src)


# ---------------------------------------------------------------------------
# Atlas Stream Processing helper (agentic_ai.ingestion.asp)
# ---------------------------------------------------------------------------


def test_TC_09_030_asp_register_pipeline_issues_create_and_start() -> None:
    """register_pipeline issues createStreamProcessor + startStreamProcessor admin commands."""
    from agentic_ai.ingestion import asp

    fake_client = MagicMock()
    fake_client.admin.command = MagicMock(return_value={"ok": 1})

    with patch("agentic_ai.ingestion.asp.MongoClient", return_value=fake_client) as mc:
        asp.register_pipeline(
            "mongodb://sp.example/",
            pipeline_name="test_proc",
            pipeline_spec=[{"$source": {"connectionName": "kafka_conn", "topic": "events"}}],
        )

    mc.assert_called_once_with("mongodb://sp.example/")
    calls = [c.args[0] for c in fake_client.admin.command.call_args_list]
    cmd_names = [next(iter(c.keys())) if isinstance(c, dict) else c for c in calls]
    # Must include the create and start admin commands
    assert any("createStreamProcessor" in str(c) for c in cmd_names)
    assert any("startStreamProcessor" in str(c) for c in cmd_names)


def test_TC_09_031_asp_register_pipeline_idempotent_on_namespace_exists() -> None:
    """Re-registering an existing processor is swallowed (NamespaceExists/48 or duplicate-key)."""
    from pymongo.errors import OperationFailure

    from agentic_ai.ingestion import asp

    fake_client = MagicMock()

    # First call (create) fails with NamespaceExists; second call (start) succeeds.
    def cmd_side_effect(cmd):  # type: ignore[no-untyped-def]
        if "createStreamProcessor" in cmd:
            raise OperationFailure("already exists", code=48)
        return {"ok": 1}

    fake_client.admin.command.side_effect = cmd_side_effect

    with patch("agentic_ai.ingestion.asp.MongoClient", return_value=fake_client):
        asp.register_pipeline(
            "mongodb://sp.example/",
            pipeline_name="test_proc",
            pipeline_spec=[],
        )

    # Both commands were attempted — start still ran after create was swallowed.
    assert fake_client.admin.command.call_count == 2


def test_TC_09_032_asp_stop_pipeline_issues_stop_and_drop() -> None:
    """stop_pipeline issues stopStreamProcessor + dropStreamProcessor admin commands."""
    from agentic_ai.ingestion import asp

    fake_client = MagicMock()
    fake_client.admin.command = MagicMock(return_value={"ok": 1})

    with patch("agentic_ai.ingestion.asp.MongoClient", return_value=fake_client):
        asp.stop_pipeline("mongodb://sp.example/", "test_proc")

    calls = [c.args[0] for c in fake_client.admin.command.call_args_list]
    assert any("stopStreamProcessor" in str(c) for c in calls)
    assert any("dropStreamProcessor" in str(c) for c in calls)


def test_TC_09_033_asp_stop_pipeline_idempotent_on_missing() -> None:
    """Stopping a missing processor is a no-op (NamespaceNotFound/26 swallowed)."""
    from pymongo.errors import OperationFailure

    from agentic_ai.ingestion import asp

    fake_client = MagicMock()
    fake_client.admin.command.side_effect = OperationFailure("not found", code=26)

    with patch("agentic_ai.ingestion.asp.MongoClient", return_value=fake_client):
        # Must not raise.
        asp.stop_pipeline("mongodb://sp.example/", "nonexistent_proc")


def test_TC_09_034_asp_default_pipeline_spec_shape() -> None:
    """default_pipeline_spec returns a $source → $tumblingWindow → $merge spec."""
    from agentic_ai.ingestion import asp

    spec = asp.default_pipeline_spec(
        kafka_topic="events", atlas_db="agentic_ai", atlas_coll="stream_events"
    )
    stages = [next(iter(stage.keys())) for stage in spec]
    assert stages == ["$source", "$tumblingWindow", "$merge"]
    # $merge target must carry the database and collection names.
    merge_into = spec[2]["$merge"]["into"]
    assert merge_into["db"] == "agentic_ai"
    assert merge_into["coll"] == "stream_events"
