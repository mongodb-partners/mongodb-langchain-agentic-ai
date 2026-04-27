"""Sub-phase 5: Agents + graph assembly."""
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


def test_TC_05_071_writing_node_skips_memory_when_no_store(clear_config_cache) -> None:
    """If LangGraph doesn't inject a store (e.g. uncheckpointed graph), writing_node must not raise."""
    with patch("agentic_ai.agents.writing_agent.get_llm") as gl:
        llm = MagicMock()
        llm.invoke.return_value = AIMessage(content="ok")
        gl.return_value = llm
        from agentic_ai.agents.writing_agent import writing_node

        out = writing_node({"messages": [HumanMessage(content="hi")], "user_id": "bob"}, store=None)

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
