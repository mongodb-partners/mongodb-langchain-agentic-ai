"""Unit tests: Interfaces — FastAPI server, CLI, langgraph.json, evals."""
from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ------- TC-07-010: langgraph.json -----------------------------------------------------------------


def test_TC_07_010_langgraph_json_valid() -> None:
    path = Path(__file__).resolve().parents[2] / "langgraph.json"
    assert path.exists(), f"missing {path}"
    cfg = json.loads(path.read_text())
    assert "dependencies" in cfg
    assert "graphs" in cfg
    # At least one graph entry must point into agentic_ai's graph module
    assert any(("agentic_ai/graph" in v) or ("agentic_ai.graph" in v) for v in cfg["graphs"].values())
    assert "env" in cfg


# ------- TC-07-020: FastAPI /chat SSE --------------------------------------------------------------


@pytest.fixture
def test_client():
    """Build the FastAPI TestClient with graph + chat_history patched.

    Yields ``(client, fake_graph, fake_history)``. Patches stay active for the
    entire test scope so streaming endpoints can resolve symbols on demand.
    """
    from fastapi.testclient import TestClient

    fake_graph = MagicMock()

    async def _astream_events(*_args, **_kwargs):
        yield {"event": "on_chat_model_stream", "metadata": {"langgraph_node": "writing"}, "data": {"chunk": MagicMock(content="Hello")}}
        yield {"event": "on_chat_model_stream", "metadata": {"langgraph_node": "writing"}, "data": {"chunk": MagicMock(content=" world")}}

    fake_graph.astream_events = _astream_events
    fake_history = MagicMock()

    with ExitStack() as stack:
        stack.enter_context(patch("agentic_ai.server.app.build_graph", return_value=fake_graph))
        stack.enter_context(
            patch("agentic_ai.server.app.build_chat_history", return_value=fake_history)
        )
        from agentic_ai.server.app import create_app

        app = create_app()
        yield TestClient(app), fake_graph, fake_history


def test_TC_07_020_chat_sse_streams_tokens(clear_config_cache, test_client) -> None:
    client, _, _ = test_client
    payload = {"user_id": "u1", "thread_id": "t1", "message": "hello"}
    with client.stream("POST", "/chat", json=payload) as r:
        assert r.status_code == 200
        assert "text/event-stream" in r.headers["content-type"]
        body = b"".join(r.iter_bytes())
    text = body.decode()
    # SSE frames are prefixed with `data: `
    assert "data:" in text
    assert "Hello" in text
    assert "world" in text


def test_TC_07_022_chat_appends_to_chat_history(clear_config_cache, test_client) -> None:
    """POST /chat must append the user message *and* the final AI answer to chat_history.

    Closes the REQ-030/REQ-031 functional gap: builder exists but wasn't invoked.
    """
    client, _, fake_history = test_client
    with client.stream(
        "POST", "/chat", json={"user_id": "u1", "thread_id": "t1", "message": "hello"}
    ) as r:
        assert r.status_code == 200
        b"".join(r.iter_bytes())

    fake_history.add_user_message.assert_called_once_with("hello")
    fake_history.add_ai_message.assert_called_once_with("Hello world")


def test_TC_07_023_cli_appends_to_chat_history(clear_config_cache, capsys) -> None:
    """`agentic_ai chat --once` must also append both turns to chat_history."""
    from langchain_core.messages import AIMessage

    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {
        "messages": [AIMessage(content="Hi there!")],
        "hop_count": 1,
        "user_id": "u1",
    }
    fake_history = MagicMock()

    with patch("agentic_ai.cli.build_graph", return_value=fake_graph), patch(
        "agentic_ai.cli.build_chat_history", return_value=fake_history
    ) as bch:
        from agentic_ai.cli import main

        rc = main(["chat", "--once", "hello", "--user", "u1", "--thread", "t1"])

    assert rc == 0
    bch.assert_called_once_with("t1", db_name="agentic_ai_test_reference")
    fake_history.add_user_message.assert_called_once_with("hello")
    fake_history.add_ai_message.assert_called_once_with("Hi there!")


def test_TC_07_021_feedback_endpoint(clear_config_cache, test_client) -> None:
    client, _, _ = test_client
    with patch("agentic_ai.server.app.get_db") as get_db_mock:
        fake_coll = MagicMock()
        fake_db = MagicMock()
        fake_db.__getitem__.return_value = fake_coll
        get_db_mock.return_value = fake_db

        r = client.post(
            "/feedback",
            json={"run_id": "abc-123", "score": 1.0, "comment": "great", "user_id": "u1"},
        )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    fake_coll.insert_one.assert_called_once()


def test_TC_07_050_user_id_required(clear_config_cache, test_client) -> None:
    """POST /chat without user_id must 422."""
    client, _, _ = test_client
    r = client.post("/chat", json={"message": "hi"})
    assert r.status_code == 422


def test_TC_07_health_endpoint(clear_config_cache, test_client) -> None:
    client, _, _ = test_client
    with patch("agentic_ai.server.app.get_client") as gc:
        gc.return_value.admin.command.return_value = {"ok": 1}
        r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["mongo"] == "ok"


def test_TC_07_051_health_surfaces_pymongo_error(clear_config_cache, test_client) -> None:
    """Health endpoint must report the ping failure class instead of raising."""
    from pymongo.errors import PyMongoError

    client, _, _ = test_client
    with patch("agentic_ai.server.app.get_client") as gc:
        gc.return_value.admin.command.side_effect = PyMongoError("unreachable")
        r = client.get("/health")

    assert r.status_code == 200
    assert "error" in r.json()["mongo"]
    assert "PyMongoError" in r.json()["mongo"]


def test_TC_07_052_chat_swallows_history_append_errors(clear_config_cache) -> None:
    """PyMongoError when persisting chat_history (user or ai) must not break the SSE stream."""
    from contextlib import ExitStack

    from fastapi.testclient import TestClient
    from pymongo.errors import PyMongoError

    fake_graph = MagicMock()

    async def _astream_events(*_args, **_kwargs):
        yield {"event": "on_chat_model_stream", "metadata": {"langgraph_node": "writing"}, "data": {"chunk": MagicMock(content="ok")}}

    fake_graph.astream_events = _astream_events
    fake_history = MagicMock()
    fake_history.add_user_message.side_effect = PyMongoError("down")
    fake_history.add_ai_message.side_effect = PyMongoError("down")

    with ExitStack() as stack:
        stack.enter_context(patch("agentic_ai.server.app.build_graph", return_value=fake_graph))
        stack.enter_context(
            patch("agentic_ai.server.app.build_chat_history", return_value=fake_history)
        )
        from agentic_ai.server.app import create_app

        client = TestClient(create_app())
        with client.stream(
            "POST", "/chat", json={"user_id": "u1", "thread_id": "t1", "message": "hi"}
        ) as r:
            assert r.status_code == 200
            body = b"".join(r.iter_bytes()).decode()

    # Stream must complete and carry the token despite both append failures
    assert "ok" in body
    assert "[DONE]" in body


def test_TC_07_053_chat_stream_error_surfaced_as_sse_error(clear_config_cache) -> None:
    """Any exception raised while consuming the graph stream must be turned into an SSE ``error`` frame."""
    from contextlib import ExitStack

    from fastapi.testclient import TestClient

    fake_graph = MagicMock()

    async def _boom(*_args, **_kwargs):
        if False:
            yield {}  # pragma: no cover
        raise RuntimeError("graph exploded")

    fake_graph.astream_events = _boom

    with ExitStack() as stack:
        stack.enter_context(patch("agentic_ai.server.app.build_graph", return_value=fake_graph))
        stack.enter_context(
            patch("agentic_ai.server.app.build_chat_history", return_value=MagicMock())
        )
        from agentic_ai.server.app import create_app

        client = TestClient(create_app())
        with client.stream(
            "POST", "/chat", json={"user_id": "u1", "thread_id": "t1", "message": "hi"}
        ) as r:
            body = b"".join(r.iter_bytes()).decode()

    assert "event: error" in body
    assert "RuntimeError" in body


def test_TC_07_054_chat_default_thread_id(clear_config_cache) -> None:
    """When ``thread_id`` is omitted, the server defaults to
    ``{user_id}:{domain}:default`` — the domain component scopes checkpoint
    and chat-history rows per pack so concurrent users across domains can't
    see each other's state.
    """
    from contextlib import ExitStack

    from fastapi.testclient import TestClient

    fake_graph = MagicMock()

    async def _astream_events(*_args, **_kwargs):
        yield {"event": "on_chat_model_stream", "metadata": {"langgraph_node": "writing"}, "data": {"chunk": MagicMock(content="x")}}

    fake_graph.astream_events = _astream_events
    fake_history = MagicMock()

    with ExitStack() as stack:
        stack.enter_context(patch("agentic_ai.server.app.build_graph", return_value=fake_graph))
        bch = stack.enter_context(
            patch("agentic_ai.server.app.build_chat_history", return_value=fake_history)
        )
        stack.enter_context(
            patch(
                "agentic_ai.server.app.list_available",
                return_value=[{"name": "reference", "description": "r"}],
            )
        )
        from agentic_ai.server.app import create_app

        client = TestClient(create_app())
        # No X-Domain header → server falls back to env DOMAIN (unset → default
        # from Settings is "reference").
        with client.stream("POST", "/chat", json={"user_id": "u1", "message": "hi"}) as r:
            b"".join(r.iter_bytes())

    # thread_id = {user}:{domain}:{sub}; chat_history collection scoped to
    # agentic_ai_test_reference so concurrent domains stay isolated.
    args, kwargs = bch.call_args
    assert args[0] == "u1:reference:default"
    assert kwargs.get("db_name") == "agentic_ai_test_reference"


def test_TC_07_055_feedback_surfaces_persistence_error(clear_config_cache, test_client) -> None:
    """A PyMongoError persisting feedback must surface as HTTP 500."""
    from pymongo.errors import PyMongoError

    client, _, _ = test_client
    with patch("agentic_ai.server.app.get_db") as gd:
        coll = MagicMock()
        coll.insert_one.side_effect = PyMongoError("down")
        db = MagicMock()
        db.__getitem__.return_value = coll
        gd.return_value = db

        r = client.post(
            "/feedback",
            json={"run_id": "r1", "score": 0.0, "comment": None, "user_id": "u1"},
        )

    assert r.status_code == 500


def test_TC_07_056_feedback_mirrors_to_langsmith_when_enabled(
    clear_config_cache, test_client, monkeypatch
) -> None:
    """With ``LANGSMITH_TRACING=true``, feedback is mirrored via ``langsmith.Client.create_feedback``."""
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    from agentic_ai import config

    config.get_settings.cache_clear()

    client, _, _ = test_client
    with patch("agentic_ai.server.app.get_db") as gd, patch("langsmith.Client") as lc:
        coll = MagicMock()
        db = MagicMock()
        db.__getitem__.return_value = coll
        gd.return_value = db
        lc.return_value.create_feedback = MagicMock()

        r = client.post(
            "/feedback",
            json={"run_id": "r1", "score": 0.5, "comment": "c", "user_id": "u1"},
        )

    assert r.status_code == 200
    lc.return_value.create_feedback.assert_called_once()


def test_TC_07_057_feedback_swallows_langsmith_mirror_error(
    clear_config_cache, test_client, monkeypatch
) -> None:
    """LangSmith mirror failures must never fail the user feedback request."""
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    from agentic_ai import config

    config.get_settings.cache_clear()

    client, _, _ = test_client
    with patch("agentic_ai.server.app.get_db") as gd, patch("langsmith.Client") as lc:
        coll = MagicMock()
        db = MagicMock()
        db.__getitem__.return_value = coll
        gd.return_value = db
        lc.side_effect = RuntimeError("ls down")

        r = client.post(
            "/feedback",
            json={"run_id": "r1", "score": 0.5, "comment": None, "user_id": "u1"},
        )

    assert r.status_code == 200
    assert r.json()["ok"] is True


# ------- TC-07-030: CLI REPL ----------------------------------------------------------------------


def test_TC_07_030_cli_one_shot_invoke(clear_config_cache, capsys) -> None:
    """`agentic_ai chat --once 'hello'` invokes the graph once and prints the final answer."""
    from langchain_core.messages import AIMessage

    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {
        "messages": [AIMessage(content="Hi there!")],
        "next": "finish",
        "hop_count": 1,
        "user_id": "u1",
    }

    with patch("agentic_ai.cli.build_graph", return_value=fake_graph), patch(
        "agentic_ai.cli.build_chat_history", return_value=MagicMock()
    ):
        from agentic_ai.cli import main

        rc = main(["chat", "--once", "hello", "--user", "u1"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "Hi there!" in out
    fake_graph.invoke.assert_called_once()


def test_TC_07_031_cli_seed_subcommand(clear_config_cache, capsys) -> None:
    """`agentic_ai seed` must call ``seed_all()`` and print its summary."""
    with patch("agentic_ai.persistence.indexes.ensure_indexes"), patch(
        "agentic_ai.ingestion.seed.seed_all", return_value={"knowledge_base": 3}
    ):
        from agentic_ai.cli import main

        rc = main(["seed"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "knowledge_base" in out


def test_TC_FIX_009_cli_serve_creates_indexes_before_boot(clear_config_cache) -> None:
    """Regression: `agentic-ai serve` must call `ensure_all_domain_indexes()`
    before handing over to uvicorn. Without this, a cold-start server (no prior
    seed) has no vector indexes on per-domain databases; the first /chat request
    hits `MongoDBAtlasVectorSearch.similarity_search` against a missing index and
    the semantic cache queries an uncreated cache index. The call is idempotent,
    so repeat boots remain safe.
    """
    with patch(
        "agentic_ai.persistence.indexes.ensure_all_domain_indexes"
    ) as ensure, patch("uvicorn.run") as run:
        from agentic_ai.cli import main

        main(["serve", "--host", "127.0.0.1", "--port", "8000"])

    assert ensure.called, "serve must call ensure_all_domain_indexes() before uvicorn.run"
    assert run.called


def test_TC_FIX_010_stream_worker_creates_indexes_before_consuming(
    clear_config_cache,
) -> None:
    """Regression: `run_with_backoff` must call `ensure_indexes()` before entering
    the change-stream loop. Without this, a stream worker started cold (before
    seed ever ran) writes into `knowledge_base` while the vector index does not
    exist, silently breaking retrieval until the operator notices.
    """
    from agentic_ai.ingestion import stream_worker

    with patch(
        "agentic_ai.persistence.indexes.ensure_indexes"
    ) as ensure, patch.object(stream_worker, "run_once", return_value=0) as ro:
        stream_worker.run_with_backoff(max_attempts=1)

    assert ensure.called, "run_with_backoff must call ensure_indexes() before run_once"
    # Order matters: indexes must exist on the very first change-stream consumption.
    assert ensure.call_count == 1
    assert ro.called


def test_TC_FIX_008_cli_seed_creates_indexes_before_ingest(clear_config_cache) -> None:
    """Regression: `agentic-ai seed` must call `ensure_indexes()` before
    `seed_all()`. Without this, a fresh per-domain DB ends up with embedded
    documents but no vector index to retrieve them against, and domain swaps
    via `scripts/deploy.sh` silently ship an unsearchable knowledge base.

    Ordering matters: the vector and $search indexes must exist when the
    seeder's `add_texts` call fires so Atlas accepts the writes and starts
    building the index synchronously with ingest.
    """
    call_order: list[str] = []

    def _fake_ensure(**_kw) -> None:
        call_order.append("ensure_indexes")

    def _fake_seed(*_a, **_k):
        call_order.append("seed_all")
        return {"knowledge_base": 0, "knowledge_graph": 0, "operational": {}}

    with patch(
        "agentic_ai.persistence.indexes.ensure_indexes", side_effect=_fake_ensure
    ), patch("agentic_ai.ingestion.seed.seed_all", side_effect=_fake_seed):
        from agentic_ai.cli import main

        rc = main(["seed"])

    assert rc == 0
    assert call_order == ["ensure_indexes", "seed_all"], (
        f"expected ensure_indexes to run before seed_all; got {call_order}"
    )


def test_TC_07_032_cli_chat_repl_quit(clear_config_cache, capsys) -> None:
    """Interactive REPL exits cleanly on ``/quit``."""
    from langchain_core.messages import AIMessage

    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {"messages": [AIMessage(content="hi")]}
    fake_history = MagicMock()

    with patch("agentic_ai.cli.build_graph", return_value=fake_graph), patch(
        "agentic_ai.cli.build_chat_history", return_value=fake_history
    ), patch("builtins.input", side_effect=["hello", "", "/quit"]):
        from agentic_ai.cli import main

        rc = main(["chat", "--user", "u1", "--thread", "t1"])

    assert rc == 0
    # The empty line is skipped; only the "hello" line reaches the graph.
    assert fake_graph.invoke.call_count == 1


def test_TC_07_033_cli_chat_repl_eof(clear_config_cache) -> None:
    """Interactive REPL exits cleanly on EOF (Ctrl-D)."""
    fake_graph = MagicMock()
    fake_history = MagicMock()

    with patch("agentic_ai.cli.build_graph", return_value=fake_graph), patch(
        "agentic_ai.cli.build_chat_history", return_value=fake_history
    ), patch("builtins.input", side_effect=EOFError):
        from agentic_ai.cli import main

        rc = main(["chat"])

    assert rc == 0


def test_TC_07_034_cli_swallows_chat_history_pymongo_error(clear_config_cache) -> None:
    """Both chat_history append failures (user + ai) must be logged and swallowed."""
    from langchain_core.messages import AIMessage
    from pymongo.errors import PyMongoError

    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {"messages": [AIMessage(content="final")]}
    fake_history = MagicMock()
    fake_history.add_user_message.side_effect = PyMongoError("down")
    fake_history.add_ai_message.side_effect = PyMongoError("down")

    with patch("agentic_ai.cli.build_graph", return_value=fake_graph), patch(
        "agentic_ai.cli.build_chat_history", return_value=fake_history
    ):
        from agentic_ai.cli import main

        # Must not raise — PyMongoError on both sides is logged and ignored.
        rc = main(["chat", "--once", "hi"])

    assert rc == 0


# ------- TC-07-040: Evals script ------------------------------------------------------------------


def test_TC_07_040_evals_runs_client_evaluate(clear_config_cache) -> None:
    """`agentic_ai.evals.run_evaluation` calls the LangSmith Client's evaluate()."""
    fake_client = MagicMock()
    fake_client.evaluate.return_value = MagicMock()

    fake_graph = MagicMock()

    with patch("agentic_ai.evals.Client", return_value=fake_client), patch(
        "agentic_ai.evals.build_graph", return_value=fake_graph
    ):
        from agentic_ai.evals import run_evaluation

        run_evaluation(dataset_name="my-dataset")

    fake_client.evaluate.assert_called_once()
    _, kwargs = fake_client.evaluate.call_args
    assert kwargs.get("data") == "my-dataset"


def test_TC_07_041_evals_target_extracts_last_ai_message(clear_config_cache) -> None:
    """The dataset target callable invokes the graph and extracts the final AI answer."""
    from langchain_core.messages import AIMessage

    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {
        "messages": [AIMessage(content="answer-text")],
    }

    with patch("agentic_ai.evals.build_graph", return_value=fake_graph):
        from agentic_ai.evals import _default_target

        target = _default_target()
        out = target({"message": "what?"})

    assert out == {"answer": "answer-text"}
    fake_graph.invoke.assert_called_once()


def test_TC_07_042_evals_target_accepts_question_alias(clear_config_cache) -> None:
    """Dataset inputs keyed as ``question`` are treated equivalently to ``message``."""
    from langchain_core.messages import AIMessage

    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {"messages": [AIMessage(content="ok")]}

    with patch("agentic_ai.evals.build_graph", return_value=fake_graph):
        from agentic_ai.evals import _default_target

        assert _default_target()({"question": "q?"}) == {"answer": "ok"}


def test_TC_07_043_evals_target_handles_empty_messages(clear_config_cache) -> None:
    """Graph returning no AIMessages yields an empty answer rather than raising."""
    fake_graph = MagicMock()
    fake_graph.invoke.return_value = {"messages": []}

    with patch("agentic_ai.evals.build_graph", return_value=fake_graph):
        from agentic_ai.evals import _default_target

        assert _default_target()({"message": "x"}) == {"answer": ""}


def test_TC_07_044_evals_correctness_evaluator(clear_config_cache) -> None:
    """``_correctness_evaluator`` scores 1.0 on substring match, 0.0 otherwise."""
    from agentic_ai.evals import _correctness_evaluator

    run_hit = MagicMock(outputs={"answer": "The capital is Paris."})
    example_hit = MagicMock(outputs={"answer": "Paris"})
    assert _correctness_evaluator(run_hit, example_hit).score == 1.0

    run_miss = MagicMock(outputs={"answer": "London"})
    example_miss = MagicMock(outputs={"answer": "Paris"})
    assert _correctness_evaluator(run_miss, example_miss).score == 0.0

    # Missing outputs must default to score 0.0, never raise.
    run_empty = MagicMock(outputs=None)
    example_empty = MagicMock(outputs=None)
    assert _correctness_evaluator(run_empty, example_empty).score == 0.0


def test_TC_07_045_evals_main_parses_dataset_flag(clear_config_cache) -> None:
    """``evals.main`` wires argparse → run_evaluation with the dataset + prefix."""
    with patch("agentic_ai.evals.run_evaluation") as re:
        from agentic_ai.evals import main

        rc = main(["--dataset", "my-ds", "--prefix", "exp"])

    assert rc == 0
    _, kwargs = re.call_args
    assert kwargs["dataset_name"] == "my-ds"
    assert kwargs["experiment_prefix"] == "exp"


# --- REQ-E-100..105, REQ-E-103, REQ-E-EC-100: multi-domain server ---


def _multi_domain_client():  # type: ignore[no-untyped-def]
    """Build a FastAPI TestClient with graph/history patched and
    list_available stubbed to simulate five installed domains."""
    from contextlib import ExitStack

    from fastapi.testclient import TestClient

    stack = ExitStack()
    fake_graph = MagicMock()

    async def _astream_events(*_args, **_kwargs):
        yield {"event": "on_chat_model_stream", "metadata": {"langgraph_node": "writing"}, "data": {"chunk": MagicMock(content="tok")}}

    fake_graph.astream_events = _astream_events
    fake_history = MagicMock()
    bg = stack.enter_context(
        patch("agentic_ai.server.app.build_graph", return_value=fake_graph)
    )
    bch = stack.enter_context(
        patch("agentic_ai.server.app.build_chat_history", return_value=fake_history)
    )
    # Domain resolver runs list_available(); stub it so we don't depend on
    # whatever sits in the real DOMAINS_ROOT at test time.
    stack.enter_context(
        patch(
            "agentic_ai.server.app.list_available",
            return_value=[
                {"name": "reference", "description": "ref"},
                {"name": "healthcare", "description": "hc"},
                {"name": "finance", "description": "fn"},
                {"name": "retail", "description": "rt"},
                {"name": "telco", "description": "tc"},
            ],
        )
    )
    stack.enter_context(
        patch(
            "agentic_ai.server.domain.list_available",
            return_value=[
                {"name": "reference", "description": "ref"},
                {"name": "healthcare", "description": "hc"},
                {"name": "finance", "description": "fn"},
                {"name": "retail", "description": "rt"},
                {"name": "telco", "description": "tc"},
            ],
        )
    )
    from agentic_ai.server.app import create_app

    client = TestClient(create_app())
    return stack, client, bg, bch


def test_TC_E_103_get_domains_returns_pack_list(clear_config_cache) -> None:
    """REQ-E-103: GET /domains returns {'domains': [{name, description}, ...]}."""
    stack, client, _, _ = _multi_domain_client()
    with stack:
        r = client.get("/domains")
    assert r.status_code == 200
    body = r.json()
    names = {p["name"] for p in body["domains"]}
    assert {"reference", "healthcare", "finance", "retail", "telco"}.issubset(names)


def test_TC_E_100_chat_routes_by_x_domain(clear_config_cache) -> None:
    """REQ-E-100/104: POST /chat with X-Domain=healthcare injects domain +
    db_name into the graph RunnableConfig and scopes thread_id."""
    stack, client, bg, bch = _multi_domain_client()
    with stack, client.stream(
        "POST",
        "/chat",
        json={"user_id": "alice", "thread_id": "t1", "message": "hi"},
        headers={"X-Domain": "healthcare"},
    ) as r:
        b"".join(r.iter_bytes())

    # build_graph was called with domain='healthcare'
    _, kwargs = bg.call_args
    assert kwargs["domain"] == "healthcare"
    # chat_history scoped to per-domain DB (agentic_ai_test + _healthcare)
    # and thread_id includes domain.
    args, kw = bch.call_args
    assert args[0] == "alice:healthcare:t1"
    assert kw.get("db_name") == "agentic_ai_test_healthcare"


def test_TC_INV_100_chat_without_header_uses_env_domain(clear_config_cache) -> None:
    """INV-100: no X-Domain header → server falls back to env DOMAIN.

    Env default is 'reference' (Settings default). The thread_id and db_name
    both reflect that domain — matching the pre-multi-domain behavior for
    single-domain deployments.
    """
    stack, client, bg, _ = _multi_domain_client()
    with stack, client.stream(
        "POST",
        "/chat",
        json={"user_id": "bob", "message": "hi"},
    ) as r:
        b"".join(r.iter_bytes())
    _, kwargs = bg.call_args
    assert kwargs["domain"] == "reference"


def test_TC_E_102_unknown_domain_returns_400(clear_config_cache) -> None:
    """REQ-E-102: unknown domain → 400, body lists available domains."""
    stack, client, _, _ = _multi_domain_client()
    with stack:
        r = client.post(
            "/chat",
            json={"user_id": "u1", "message": "hi"},
            headers={"X-Domain": "bogus"},
        )
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "bogus" in detail
    assert "finance" in detail or "reference" in detail


def test_TC_E_EC_100_malformed_x_domain_returns_400(clear_config_cache) -> None:
    """REQ-E-EC-100: path-traversal / separator / '..' in X-Domain → 400."""
    stack, client, _, _ = _multi_domain_client()
    with stack:
        for bad in ("../finance", "foo/bar", "a\\b", ""):
            r = client.post(
                "/chat",
                json={"user_id": "u1", "message": "hi"},
                headers={"X-Domain": bad} if bad else {},
            )
            # Empty header falls back to env (passes); non-empty bad should 400.
            if bad:
                assert r.status_code == 400, f"value {bad!r} should be rejected"


def test_TC_E_NF_102_cors_preflight(clear_config_cache) -> None:
    """REQ-E-NF-102: OPTIONS request returns CORS headers.

    Under the unit-test env (ALLOW_INSECURE=false), the Access-Control-Allow-Origin
    matches the configured FRONTEND_ORIGIN (default http://localhost:3000).
    """
    stack, client, _, _ = _multi_domain_client()
    with stack:
        r = client.options(
            "/chat",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-domain",
            },
        )
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
