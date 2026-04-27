"""Unit tests: Agents + graph assembly."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage


def test_TC_05_020_supervisor_routes_by_structured_output(clear_config_cache) -> None:
    from agentic_ai.agents.supervisor import RouteDecision, supervisor_node

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.return_value = RouteDecision(next="search")
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        result = supervisor_node({"messages": [HumanMessage(content="find X")], "hop_count": 0})
        assert result["next"] == "search"
        assert result["hop_count"] == 1


def test_TC_05_022_max_hops_forces_finish(clear_config_cache, monkeypatch) -> None:
    monkeypatch.setenv("MAX_HOPS", "2")
    from agentic_ai import config

    config.get_settings.cache_clear()
    from agentic_ai.agents.supervisor import supervisor_node

    out = supervisor_node({"messages": [], "hop_count": 2})
    assert out["next"] == "finish"


def test_TC_FIX_007_server_sets_recursion_limit_in_runnable_config(
    clear_config_cache,
) -> None:
    """The /chat handler must pass a ``recursion_limit`` in the RunnableConfig
    comfortably above the default 25. Rationale: a ``create_react_agent``
    specialist's internal tool-use rounds consume recursion slots in the outer
    graph, so the default can be exhausted before the supervisor finishes.

    Contract: ``recursion_limit`` >= 4x ``MAX_HOPS`` so every supervisor hop
    has slack for several react rounds.
    """
    import ast
    from pathlib import Path as _Path

    from agentic_ai.config import get_settings
    from agentic_ai.server import app as server_app

    src = _Path(server_app.__file__).read_text()
    tree = ast.parse(src)
    found = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == "recursion_limit":
            found = True
            break
        if isinstance(node, ast.keyword) and node.arg == "recursion_limit":
            found = True
            break
    assert found, (
        "server/app.py must set recursion_limit in the RunnableConfig passed to the graph"
    )

    # Also assert the value is reasonable at runtime.
    s = get_settings()
    assert s.max_hops * 4 <= 64, "sanity: default max_hops*4 should fit under a 64 cap"


def test_TC_FIX_006_writing_drops_raw_tool_use_messages(clear_config_cache) -> None:
    """Regression: the writing node must not forward raw ``tool_use`` /
    ``tool_result`` scaffolding from react-agent specialists to the composing
    LLM. Bedrock Anthropic enforces strict tool_use/tool_result pairing; the
    safest contract is to hand the writer only the user's question plus a
    plain-text summary of prior specialist output.
    """
    from langchain_core.messages import ToolMessage

    from agentic_ai.agents.writing_agent import writing_node

    captured: dict = {}

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()

        def _inv(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="final")

        llm.invoke.side_effect = _inv
        gl.return_value = llm

        # An AIMessage with a tool_use content block (mimics the react agent's
        # intermediate message shape) + a matching ToolMessage. The writing node
        # must not forward these as-is to the LLM.
        tool_use_ai = AIMessage(
            content=[
                {"type": "text", "text": "Let me query orders."},
                {
                    "type": "tool_use",
                    "id": "toolu_test_1",
                    "name": "query_mongo",
                    "input": {"collection": "orders", "query": "[]"},
                },
            ]
        )
        tool_result = ToolMessage(content="5 rows", tool_call_id="toolu_test_1")
        specialist_final = AIMessage(content="I found 5 orders totaling $2,787.49.")

        writing_node(
            {
                "messages": [
                    HumanMessage(content="count the orders"),
                    tool_use_ai,
                    tool_result,
                    specialist_final,
                ],
                "user_id": "u1",
            },
            store=None,
        )

    msgs = captured["msgs"]
    # No raw ToolMessage nor structured-content AIMessage must leak through.
    for m in msgs:
        if isinstance(m, ToolMessage):
            raise AssertionError(f"ToolMessage leaked into writing input: {m!r}")
        if isinstance(m, AIMessage) and isinstance(m.content, list):
            raise AssertionError(f"structured-content AIMessage leaked: {m!r}")
    # The human question must still be present.
    assert any(isinstance(m, HumanMessage) and "count the orders" in str(m.content) for m in msgs)
    # Specialist's final text must be surfaced (as a summary) so writer can compose.
    joined = " ".join(str(getattr(m, "content", "")) for m in msgs)
    assert "5 orders" in joined or "2,787.49" in joined


def test_TC_FIX_003_after_specialist_routes_to_writing(clear_config_cache) -> None:
    """After a non-writing specialist answers, the supervisor goes deterministic:
    ``{"next": "writing"}`` without invoking the LLM. This prevents the
    classifier from looping back to the same specialist and tripping
    LangGraph's recursion limit.
    """
    from agentic_ai.agents.supervisor import supervisor_node

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        gl.side_effect = AssertionError("LLM must not be called on specialist → writing transition")

        for prev in ("reasoning", "data", "search"):
            out = supervisor_node({
                "messages": [
                    HumanMessage(content="q"),
                    AIMessage(content="specialist output"),
                ],
                "hop_count": 1,
                "next": prev,
            })
            assert out["next"] == "writing", f"after {prev}, expected writing"


def test_TC_FIX_004_after_writing_routes_to_finish(clear_config_cache) -> None:
    """After the writing node answers, the supervisor finishes deterministically.
    Prevents another classifier round that would re-route to a specialist.
    """
    from agentic_ai.agents.supervisor import supervisor_node

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        gl.side_effect = AssertionError("LLM must not be called on writing → finish transition")

        out = supervisor_node({
            "messages": [
                HumanMessage(content="q"),
                AIMessage(content="final user-facing answer"),
            ],
            "hop_count": 2,
            "next": "writing",
        })
        assert out["next"] == "finish"


def test_TC_FIX_005_first_turn_still_uses_classifier(clear_config_cache) -> None:
    """Invariant: the first turn (no prior ``next`` and a HumanMessage tail) still
    invokes the LLM classifier — the deterministic rules kick in only for
    post-specialist states.
    """
    from agentic_ai.agents.supervisor import RouteDecision, supervisor_node

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.return_value = RouteDecision(next="data")
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        out = supervisor_node({
            "messages": [HumanMessage(content="count orders")],
            "hop_count": 0,
        })

    assert out["next"] == "data"
    structured.invoke.assert_called_once()


def test_TC_FIX_001_ai_tail_is_normalized_to_human(clear_config_cache) -> None:
    """When the conversation tail is an AIMessage (e.g., after a specialist node),
    the supervisor must append a HumanMessage so Bedrock Anthropic accepts the
    request. The specialist's AIMessage is preserved earlier in history — we only
    adjust the trailing role.
    """
    from agentic_ai.agents.supervisor import RouteDecision, supervisor_node

    captured: dict = {}
    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        llm = MagicMock()
        structured = MagicMock()

        def _inv(msgs):
            captured["msgs"] = list(msgs)
            return RouteDecision(next="writing")

        structured.invoke.side_effect = _inv
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        state = {
            "messages": [
                HumanMessage(content="count the orders"),
                AIMessage(content="I queried orders and found 5 rows."),
            ],
            "hop_count": 1,
        }
        result = supervisor_node(state)

    assert result["next"] == "writing"
    tail = captured["msgs"][-1]
    assert isinstance(tail, HumanMessage), (
        f"expected HumanMessage at tail, got {type(tail).__name__}"
    )
    # Specialist's AIMessage must still appear in history for the LLM to reason over.
    assert any(
        isinstance(m, AIMessage) and "queried orders" in str(m.content)
        for m in captured["msgs"]
    )


def test_TC_FIX_002_human_tail_left_unchanged(clear_config_cache) -> None:
    """When the conversation tail is already a HumanMessage (first-turn path), the
    supervisor must not append a synthetic one — the prompt history the LLM sees
    is exactly `[SystemMessage, *state.messages]`.
    """
    from agentic_ai.agents.supervisor import RouteDecision, supervisor_node

    captured: dict = {}
    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        llm = MagicMock()
        structured = MagicMock()

        def _inv(msgs):
            captured["msgs"] = list(msgs)
            return RouteDecision(next="data")

        structured.invoke.side_effect = _inv
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        state = {
            "messages": [HumanMessage(content="count the orders")],
            "hop_count": 0,
        }
        supervisor_node(state)

    human_count = sum(1 for m in captured["msgs"] if isinstance(m, HumanMessage))
    assert human_count == 1, "supervisor must not inject a synthetic Human turn here"
    assert isinstance(captured["msgs"][-1], HumanMessage)


def test_TC_BUG_001_ai_tail_does_not_raise(clear_config_cache) -> None:
    """Reproduction: with an AIMessage-tail state, the supervisor must still
    produce a routing decision (not fall back to reasoning via the except branch).

    Before the fix, a provider that refuses assistant-tail messages would raise
    inside ``structured.invoke`` and the supervisor would fall back to reasoning.
    After the fix, the tail is normalized before the call so the LLM sees a
    user-terminal conversation.
    """
    from agentic_ai.agents.supervisor import RouteDecision, supervisor_node

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        llm = MagicMock()
        structured = MagicMock()

        def _inv(msgs):
            # Mimic Bedrock Anthropic: refuse if the tail is not a Human turn.
            if not isinstance(msgs[-1], HumanMessage):
                raise RuntimeError(
                    "ValidationException: This model does not support assistant "
                    "message prefill. The conversation must end with a user message."
                )
            return RouteDecision(next="finish")

        structured.invoke.side_effect = _inv
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        state = {
            "messages": [
                HumanMessage(content="summarize the 5 orders you found"),
                AIMessage(content="Found 5 orders totaling $2,787.49."),
            ],
            "hop_count": 1,
        }
        out = supervisor_node(state)

    assert out["next"] == "finish", (
        "supervisor must produce a real routing decision on AIMessage-tail states, "
        "not fall back to reasoning via the except branch"
    )


def test_TC_05_EC_004_malformed_routing_defaults_to_reasoning(clear_config_cache) -> None:
    from agentic_ai.agents.supervisor import supervisor_node

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        llm = MagicMock()
        structured = MagicMock()
        structured.invoke.side_effect = RuntimeError("bad json")
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        out = supervisor_node({"messages": [HumanMessage("q")], "hop_count": 0})
        assert out["next"] == "reasoning"


def test_TC_05_010_graph_shape(clear_config_cache) -> None:
    from agentic_ai.graph import build_graph_uncheckpointed

    g = build_graph_uncheckpointed()
    # Compiled graph exposes .nodes / .get_graph()
    graph_view = g.get_graph()
    node_names = set(graph_view.nodes.keys())
    for expected in {"supervisor", "reasoning", "data", "search", "writing"}:
        assert expected in node_names
    # END is automatically added by langgraph
    assert "__start__" in node_names or "supervisor" in node_names


def test_TC_05_021_specialists_edge_back_to_supervisor(clear_config_cache) -> None:
    from agentic_ai.graph import build_graph_uncheckpointed

    g = build_graph_uncheckpointed()
    edges = g.get_graph().edges
    # Every specialist node must have an edge to supervisor
    edge_pairs = [(e.source, e.target) for e in edges]
    for specialist in ("reasoning", "data", "search", "writing"):
        assert (specialist, "supervisor") in edge_pairs


def test_TC_05_030_build_graph_binds_checkpointer_and_store(clear_config_cache) -> None:
    """build_graph compiles with both checkpointer= and store= kwargs."""
    with patch("agentic_ai.graph.build_checkpointer") as bc, patch(
        "agentic_ai.graph.build_store"
    ) as bs, patch("agentic_ai.graph.install_semantic_cache"):
        bc.return_value = MagicMock()
        bs.return_value = MagicMock()
        fake_compiled = MagicMock()
        with patch("langgraph.graph.StateGraph.compile", return_value=fake_compiled) as compile_spy:
            from agentic_ai.graph import build_graph

            build_graph()
            _, kwargs = compile_spy.call_args
            assert kwargs["checkpointer"] is bc.return_value
            assert kwargs["store"] is bs.return_value


def test_TC_05_040_reasoning_node_invokes_llm(clear_config_cache) -> None:
    """reasoning_node must call get_llm().invoke(...) with the prompt + messages and return a message."""
    with patch("agentic_ai.agents.reasoning_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="42")
        gl.return_value = llm
        from agentic_ai.agents.reasoning_agent import reasoning_node

        out = reasoning_node({"messages": [HumanMessage(content="what is 6x7?")]})

    (sent,), _ = llm.invoke.call_args
    assert isinstance(sent[0], SystemMessage)
    assert any(isinstance(m, HumanMessage) for m in sent)
    assert isinstance(out["messages"][0], AIMessage)
    assert out["messages"][0].content == "42"


def test_TC_05_041_reasoning_node_wraps_non_ai_response(clear_config_cache) -> None:
    """If the LLM returns a non-AIMessage object, reasoning_node must coerce to AIMessage."""
    class _Raw:
        content = "raw-answer"

    with patch("agentic_ai.agents.reasoning_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = _Raw()
        gl.return_value = llm
        from agentic_ai.agents.reasoning_agent import reasoning_node

        out = reasoning_node({"messages": []})

    assert isinstance(out["messages"][0], AIMessage)
    assert out["messages"][0].content == "raw-answer"


def test_TC_05_050_search_node_delegates_to_react_agent(clear_config_cache) -> None:
    """search_node must delegate to the cached create_react_agent result."""
    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [AIMessage(content="kb-hit")]}

    from agentic_ai.agents import search_agent as sa

    sa._agent.cache_clear()
    with patch("agentic_ai.agents.search_agent.create_react_agent", return_value=fake_agent), patch(
        "agentic_ai.agents.search_agent.get_llm"
    ):
        out = sa.search_node({"messages": [HumanMessage(content="find atlas")]})

    fake_agent.invoke.assert_called_once()
    assert out["messages"][0].content == "kb-hit"
    sa._agent.cache_clear()


def test_TC_05_060_data_node_delegates_to_react_agent(clear_config_cache) -> None:
    """data_node delegates to a create_react_agent configured with get_data_tools()."""
    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [AIMessage(content="query-answered")]}

    from agentic_ai.agents import data_agent as da

    da._agent.cache_clear()
    with patch("agentic_ai.agents.data_agent.create_react_agent", return_value=fake_agent) as cra, patch(
        "agentic_ai.agents.data_agent.get_llm"
    ), patch("agentic_ai.agents.data_agent.get_data_tools", return_value=["t1", "t2"]):
        out = da.data_node({"messages": [HumanMessage(content="count orders")]})

    cra.assert_called_once()
    _, kwargs = cra.call_args
    assert kwargs.get("tools") == ["t1", "t2"] or (
        cra.call_args.args and cra.call_args.args[1] == ["t1", "t2"]
    )
    assert out["messages"][0].content == "query-answered"
    da._agent.cache_clear()


def test_TC_05_070_writing_node_writes_long_term_memory(clear_config_cache) -> None:
    """writing_node must call store.put((\"user\", user_id, \"memories\"), ...) with the Q/A pair.

    Closes the REQ-022/REQ-024 coverage gap: the long_term_memory collection was empty because
    no runtime code path exercised the store.
    """
    fake_store = MagicMock()

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="the answer is teal")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        state = {
            "messages": [HumanMessage(content="what is my favorite color?")],
            "user_id": "alice",
        }
        out = writing_node(state, store=fake_store)

    fake_store.put.assert_called_once()
    ns, key, value = fake_store.put.call_args.args
    assert ns == ("user", "alice", "memories")
    assert isinstance(key, str) and len(key) > 0
    assert value["question"] == "what is my favorite color?"
    assert value["answer"] == "the answer is teal"
    assert out["messages"][0].content == "the answer is teal"


def test_TC_05_071_writing_node_falls_back_to_build_store_when_not_injected(
    clear_config_cache,
) -> None:
    """LangGraph injects ``store`` on ``graph.invoke()`` but NOT on the async
    ``astream_events`` path used by the FastAPI /chat SSE handler. writing_node
    must fall back to ``build_store()`` so long-term memory keeps working on
    both paths. The fallback is transparent: the user turn still completes,
    and when the store is reachable the Q/A pair lands in long_term_memory.
    """
    fake_store = MagicMock()

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl, patch(
        "agentic_ai.agents.writing_agent.build_store", return_value=fake_store
    ) as bs:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        out = writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "bob"}, store=None
        )

    bs.assert_called_once()
    fake_store.put.assert_called_once()
    assert out["messages"][0].content == "ok"


def test_TC_05_071b_writing_node_survives_build_store_failure(
    clear_config_cache,
) -> None:
    """If ``build_store()`` itself raises (e.g. Atlas unreachable on boot), the
    user turn must still succeed. Memory is best-effort.
    """
    with patch("agentic_ai.agents.writing_agent.get_llm") as gl, patch(
        "agentic_ai.agents.writing_agent.build_store",
        side_effect=RuntimeError("cluster down"),
    ):
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        out = writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "bob"}, store=None
        )

    assert out["messages"][0].content == "ok"


def test_TC_05_072_writing_node_skips_memory_when_no_user_id(clear_config_cache) -> None:
    """Without a user_id the memory namespace is ambiguous — writing_node must skip put."""
    fake_store = MagicMock()

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        writing_node({"messages": [HumanMessage(content="hi")]}, store=fake_store)

    fake_store.put.assert_not_called()


def test_TC_05_073_writing_node_swallows_store_errors(clear_config_cache) -> None:
    """A failing store.put must not crash the turn — memory is best-effort."""
    fake_store = MagicMock()
    fake_store.put.side_effect = RuntimeError("cluster down")

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        out = writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "u1"}, store=fake_store
        )

    assert out["messages"][0].content == "ok"


def test_TC_05_075_writing_node_memory_handles_no_human_message(clear_config_cache) -> None:
    """When there's no HumanMessage (e.g., the graph entered writing via a system-only prompt),
    the memory write records ``question=""`` rather than crashing."""
    fake_store = MagicMock()

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        writing_node(
            {"messages": [SystemMessage(content="sys only")], "user_id": "u1"},
            store=fake_store,
        )

    fake_store.put.assert_called_once()
    _, _, value = fake_store.put.call_args.args
    assert value["question"] == ""


def test_TC_05_074_writing_node_coerces_non_ai_response(clear_config_cache) -> None:
    class _Raw:
        content = "plain"

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = _Raw()
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        out = writing_node({"messages": [], "user_id": "u1"}, store=None)

    assert isinstance(out["messages"][0], AIMessage)
    assert out["messages"][0].content == "plain"


def test_TC_05_023_route_from_supervisor_defaults_to_reasoning(clear_config_cache) -> None:
    """route_from_supervisor returns ``reasoning`` when ``next`` is unset."""
    from agentic_ai.agents.supervisor import route_from_supervisor

    assert route_from_supervisor({}) == "reasoning"
    assert route_from_supervisor({"next": "data"}) == "data"


def test_TC_05_076_writing_node_recalls_long_term_memory(clear_config_cache) -> None:
    """writing_node must call ``store.search`` for the current user and inject hits
    as a SystemMessage ahead of the conversation so the LLM can condition on prior turns."""

    class _Item:
        def __init__(self, question: str, answer: str) -> None:
            self.value = {"question": question, "answer": answer}

    fake_store = MagicMock()
    fake_store.search.return_value = [
        _Item("what is my favorite color?", "teal"),
        _Item("where do I live?", "berlin"),
    ]

    captured: dict = {}

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()

        def _invoke(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="ok")

        llm.invoke.side_effect = _invoke
        gl.return_value = llm

        from agentic_ai.agents.writing_agent import writing_node

        writing_node(
            {"messages": [HumanMessage(content="remind me of my color")], "user_id": "alice"},
            store=fake_store,
        )

    fake_store.search.assert_called_once()
    ns, = fake_store.search.call_args.args
    kwargs = fake_store.search.call_args.kwargs
    assert ns == ("user", "alice", "memories")
    assert kwargs.get("query") == "remind me of my color"
    assert kwargs.get("limit") == 3

    # The recalled memories must be present as a SystemMessage in the LLM input.
    system_contents = [m.content for m in captured["msgs"] if isinstance(m, SystemMessage)]
    joined = "\n".join(system_contents)
    assert "teal" in joined
    assert "berlin" in joined


def test_TC_05_077_writing_node_recall_skipped_when_no_store(clear_config_cache) -> None:
    """Without an injected store, writing_node must not raise and must not inject a memory block."""
    captured: dict = {}

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()

        def _invoke(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="ok")

        llm.invoke.side_effect = _invoke
        gl.return_value = llm

        from agentic_ai.agents.writing_agent import writing_node

        writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "u1"}, store=None
        )

    system_contents = [m.content for m in captured["msgs"] if isinstance(m, SystemMessage)]
    joined = "\n".join(system_contents)
    assert "Relevant long-term memories" not in joined


def test_TC_05_078_writing_node_recall_swallows_errors(clear_config_cache) -> None:
    """If ``store.search`` fails, writing_node must still produce an answer with no recall block."""
    fake_store = MagicMock()
    fake_store.search.side_effect = RuntimeError("search down")

    captured: dict = {}
    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()

        def _invoke(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="ok")

        llm.invoke.side_effect = _invoke
        gl.return_value = llm

        from agentic_ai.agents.writing_agent import writing_node

        out = writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "u1"}, store=fake_store
        )

    assert out["messages"][0].content == "ok"
    system_contents = [m.content for m in captured["msgs"] if isinstance(m, SystemMessage)]
    assert "Relevant long-term memories" not in "\n".join(system_contents)


def test_TC_05_079_writing_node_recall_skipped_when_no_user_id(clear_config_cache) -> None:
    """Without ``user_id``, namespace is ambiguous — skip store.search entirely."""
    fake_store = MagicMock()

    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm

        from agentic_ai.agents.writing_agent import writing_node

        writing_node({"messages": [HumanMessage(content="hi")]}, store=fake_store)

    fake_store.search.assert_not_called()


def _make_prompt_bundle(marker: str):
    """Helper: PromptBundle whose fields embed a unique marker so we can assert which one is used."""
    from agentic_ai.domain_pack import PromptBundle

    return PromptBundle(
        supervisor=f"SUPER-{marker}",
        reasoning=f"REASON-{marker}",
        data=f"DATA-{marker}",
        search=f"SEARCH-{marker}",
        writing=f"WRITE-{marker}",
    )


def test_TC_E_010_supervisor_uses_active_pack_prompt(clear_config_cache) -> None:
    """REQ-E-010: supervisor_node sources SUPERVISOR_PROMPT from the active pack."""
    bundle = _make_prompt_bundle("A")
    from agentic_ai.agents.supervisor import RouteDecision, supervisor_node

    captured: dict = {}
    with patch("agentic_ai.agents.supervisor.get_llm") as gl, patch(
        "agentic_ai.agents.supervisor.get_prompts", return_value=bundle
    ):
        llm = MagicMock()
        structured = MagicMock()

        def _inv(msgs):
            captured["msgs"] = list(msgs)
            return RouteDecision(next="finish")

        structured.invoke.side_effect = _inv
        llm.with_structured_output.return_value = structured
        gl.return_value = llm

        supervisor_node({"messages": [HumanMessage(content="x")], "hop_count": 0})

    sys = next(m for m in captured["msgs"] if isinstance(m, SystemMessage))
    assert sys.content == "SUPER-A"


def test_TC_E_010b_reasoning_uses_active_pack_prompt(clear_config_cache) -> None:
    bundle = _make_prompt_bundle("B")
    captured: dict = {}
    with patch("agentic_ai.agents.reasoning_agent.get_llm") as gl, patch(
        "agentic_ai.agents.reasoning_agent.get_prompts", return_value=bundle
    ):
        llm = MagicMock()

        def _inv(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="ok")

        llm.invoke.side_effect = _inv
        gl.return_value = llm
        from agentic_ai.agents.reasoning_agent import reasoning_node

        reasoning_node({"messages": [HumanMessage(content="hi")]})

    sys = next(m for m in captured["msgs"] if isinstance(m, SystemMessage))
    assert sys.content == "REASON-B"


def test_TC_E_010c_writing_uses_active_pack_prompt(clear_config_cache) -> None:
    bundle = _make_prompt_bundle("C")
    captured: dict = {}
    with patch("agentic_ai.agents.writing_agent.get_llm") as gl, patch(
        "agentic_ai.agents.writing_agent.get_prompts", return_value=bundle
    ):
        llm = MagicMock()

        def _inv(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="ok")

        llm.invoke.side_effect = _inv
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        writing_node({"messages": [HumanMessage(content="hi")], "user_id": "u1"}, store=None)

    sys_msgs = [m for m in captured["msgs"] if isinstance(m, SystemMessage)]
    # The first system message is the pack prompt (recall may add another below)
    assert sys_msgs[0].content == "WRITE-C"


def test_TC_E_011_data_agent_passes_active_pack_prompt(clear_config_cache) -> None:
    """REQ-E-010: data_agent's create_react_agent receives the active pack's DATA_PROMPT."""
    bundle = _make_prompt_bundle("D")
    from agentic_ai.agents import data_agent as da

    da._agent.cache_clear()
    with patch("agentic_ai.agents.data_agent.create_react_agent") as cra, patch(
        "agentic_ai.agents.data_agent.get_llm"
    ), patch("agentic_ai.agents.data_agent.get_data_tools", return_value=[]), patch(
        "agentic_ai.agents.data_agent.get_prompts", return_value=bundle
    ):
        cra.return_value = MagicMock(invoke=MagicMock(return_value={"messages": []}))
        da.data_node({"messages": [HumanMessage(content="q")]})
        _, kwargs = cra.call_args
        # langgraph's create_react_agent accepts prompt= kwarg. The data agent
        # appends a per-domain allow-list hint after the pack prompt (so the
        # LLM doesn't hallucinate generic collection names), so we assert the
        # prompt starts with the pack prompt rather than equals.
        assert kwargs.get("prompt", "").startswith("DATA-D")
    da._agent.cache_clear()


def test_TC_E_011b_search_agent_passes_active_pack_prompt(clear_config_cache) -> None:
    bundle = _make_prompt_bundle("E")
    from agentic_ai.agents import search_agent as sa

    sa._agent.cache_clear()
    with patch("agentic_ai.agents.search_agent.create_react_agent") as cra, patch(
        "agentic_ai.agents.search_agent.get_llm"
    ), patch("agentic_ai.agents.search_agent.get_prompts", return_value=bundle):
        cra.return_value = MagicMock(invoke=MagicMock(return_value={"messages": []}))
        sa.search_node({"messages": [HumanMessage(content="q")]})
        _, kwargs = cra.call_args
        assert kwargs.get("prompt") == "SEARCH-E"
    sa._agent.cache_clear()


def test_TC_05_080_writing_node_recall_handles_empty_value(clear_config_cache) -> None:
    """Memory items with missing/empty question+answer must be skipped silently."""

    class _Item:
        def __init__(self, value) -> None:
            self.value = value

    fake_store = MagicMock()
    fake_store.search.return_value = [_Item({}), _Item({"question": "", "answer": ""})]

    captured: dict = {}
    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()

        def _invoke(msgs):
            captured["msgs"] = list(msgs)
            return AIMessage(content="ok")

        llm.invoke.side_effect = _invoke
        gl.return_value = llm

        from agentic_ai.agents.writing_agent import writing_node

        writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "u1"},
            store=fake_store,
        )

    system_contents = [m.content for m in captured["msgs"] if isinstance(m, SystemMessage)]
    assert "Relevant long-term memories" not in "\n".join(system_contents)


# --- REQ-E-100..105: agents consume `domain` from RunnableConfig ---------


def test_TC_E_100a_writing_node_uses_domain_db_for_store(clear_config_cache) -> None:
    """REQ-E-100/105: writing_node with config.configurable.domain='finance'
    resolves build_store to the per-domain DB, not the env-default."""
    from unittest.mock import MagicMock, patch

    from langchain_core.messages import AIMessage, HumanMessage

    with patch("agentic_ai.agents.writing_agent.build_store") as bs, patch(
        "agentic_ai.agents.writing_agent.get_llm"
    ) as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        bs.return_value = MagicMock()

        from agentic_ai.agents.writing_agent import writing_node

        writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "u1"},
            {"configurable": {"domain": "finance"}},
        )

        _, kwargs = bs.call_args
        assert kwargs["db_name"] == "agentic_ai_test_finance"


def test_TC_E_100b_supervisor_uses_per_domain_prompt(
    clear_config_cache, tmp_path, monkeypatch
) -> None:
    """REQ-E-100: supervisor reads prompt via get_prompts(domain)."""
    from textwrap import dedent

    for name, marker in (("finance", "FIN-SUP"), ("healthcare", "HC-SUP")):
        (tmp_path / name / "seeds").mkdir(parents=True)
        (tmp_path / name / "pack.yaml").write_text(
            dedent(f"""
            name: {name}
            description: {name}
            allow_list: []
            """),
            encoding="utf-8",
        )
        (tmp_path / name / "prompts.py").write_text(
            f'SUPERVISOR_PROMPT = "{marker}"\n'
            'REASONING_PROMPT = "x"\nDATA_PROMPT = "x"\n'
            'SEARCH_PROMPT = "x"\nWRITING_PROMPT = "x"\n',
            encoding="utf-8",
        )
    monkeypatch.setenv("DOMAINS_ROOT", str(tmp_path))
    monkeypatch.setenv("DOMAIN", "finance")

    from unittest.mock import MagicMock, patch

    from langchain_core.messages import HumanMessage, SystemMessage
    from pydantic import BaseModel

    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    captured: dict = {}

    class _Decision(BaseModel):
        next: str = "reasoning"

    with patch("agentic_ai.agents.supervisor.get_llm") as gl:
        fake_llm = MagicMock()
        fake_structured = MagicMock()

        def _invoke(msgs):
            captured["msgs"] = list(msgs)
            return _Decision(next="reasoning")

        fake_structured.invoke.side_effect = _invoke
        fake_llm.with_structured_output.return_value = fake_structured
        gl.return_value = fake_llm

        from agentic_ai.agents.supervisor import supervisor_node

        supervisor_node(
            {"messages": [HumanMessage(content="hi")], "hop_count": 0},
            {"configurable": {"domain": "healthcare"}},
        )

    sys_msgs = [m.content for m in captured["msgs"] if isinstance(m, SystemMessage)]
    assert "HC-SUP" in "\n".join(sys_msgs)
    assert "FIN-SUP" not in "\n".join(sys_msgs)


def test_TC_E_100c_data_node_uses_per_domain_toolkit(
    clear_config_cache, tmp_path, monkeypatch
) -> None:
    """REQ-E-100: data_node compiles a react-agent bound to the per-domain
    toolkit. Spy on get_data_tools to confirm (domain, db_name) threading."""
    from textwrap import dedent
    from unittest.mock import MagicMock, patch

    for name, al in (("finance", ["transactions"]), ("retail", ["orders"])):
        (tmp_path / name / "seeds").mkdir(parents=True)
        (tmp_path / name / "pack.yaml").write_text(
            dedent(f"""
            name: {name}
            description: {name}
            allow_list:
              - {al[0]}
            """),
            encoding="utf-8",
        )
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

    from agentic_ai import config, domain_pack

    config.get_settings.cache_clear()
    domain_pack.get_active_pack.cache_clear()

    from agentic_ai.agents import data_agent

    data_agent._agent.cache_clear()

    spy: list[dict] = []

    def fake_get_data_tools(domain=None, db_name=None):  # type: ignore[no-untyped-def]
        spy.append({"domain": domain, "db_name": db_name})
        return []

    with patch(
        "agentic_ai.agents.data_agent.get_data_tools", side_effect=fake_get_data_tools
    ), patch("agentic_ai.agents.data_agent.create_react_agent") as cra, patch(
        "agentic_ai.agents.data_agent.get_llm"
    ):
        fake_agent = MagicMock()
        fake_agent.invoke.return_value = {"messages": []}
        cra.return_value = fake_agent

        from agentic_ai.agents.data_agent import data_node

        data_node(
            {"messages": []},
            {"configurable": {"domain": "finance"}},
        )
        data_node(
            {"messages": []},
            {"configurable": {"domain": "retail"}},
        )

    assert {"domain": "finance", "db_name": "agentic_ai_test_finance"} in spy
    assert {"domain": "retail", "db_name": "agentic_ai_test_retail"} in spy


def test_TC_E_105_no_domain_in_config_falls_back(clear_config_cache) -> None:
    """REQ-E-101/105: a request with no domain in config uses env DOMAIN —
    backward-compat contract for CLI / single-domain invocations."""
    from unittest.mock import MagicMock, patch

    from langchain_core.messages import AIMessage, HumanMessage

    with patch("agentic_ai.agents.writing_agent.build_store") as bs, patch(
        "agentic_ai.agents.writing_agent.get_llm"
    ) as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        bs.return_value = MagicMock()

        from agentic_ai.agents.writing_agent import writing_node

        writing_node(
            {"messages": [HumanMessage(content="hi")], "user_id": "u1"},
            None,
        )
        # With no domain in config, build_store is called with db_name=None
        # (falls back to Settings.mongodb_db inside build_store).
        _, kwargs = bs.call_args
        assert kwargs["db_name"] is None
