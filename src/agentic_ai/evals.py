"""LangSmith-powered evaluation runner.

Usage:

    agentic_ai eval --dataset my-dataset

The graph is wrapped in a thin callable that accepts ``{"message": str}`` inputs and returns
``{"answer": str}`` — matching the dataset schema conventionally used in LangSmith examples.
Evaluators default to a simple ``correctness`` placeholder that adopters override for their
domain.
"""
from __future__ import annotations

import argparse
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langsmith import Client
from langsmith.evaluation import EvaluationResult

from .graph import build_graph


def _default_target():  # type: ignore[no-untyped-def]
    """Return a dataset-compatible target callable: ``{"message": str} -> {"answer": str}``."""
    from .config import get_settings
    from .domain_pack import db_for

    domain = get_settings().domain
    db_name = db_for(domain)
    graph = build_graph(domain=domain)

    def target(inputs: dict[str, Any]) -> dict[str, Any]:
        message = inputs.get("message") or inputs.get("question") or ""
        state = graph.invoke(
            {
                "messages": [HumanMessage(content=str(message))],
                "hop_count": 0,
                "user_id": "evals",
            },
            config={
                "configurable": {
                    "thread_id": "evals",
                    "user_id": "evals",
                    "domain": domain,
                    "db_name": db_name,
                }
            },
        )
        msgs = state.get("messages", []) if isinstance(state, dict) else []
        answer = ""
        for m in reversed(msgs):
            if isinstance(m, AIMessage):
                answer = str(m.content)
                break
        return {"answer": answer}

    return target


def _correctness_evaluator(run, example) -> EvaluationResult:  # type: ignore[no-untyped-def]
    """Placeholder correctness check — matches `answer` substring. Override for real evals."""
    expected = (example.outputs or {}).get("answer", "") if example.outputs else ""
    actual = (run.outputs or {}).get("answer", "") if run.outputs else ""
    score = 1.0 if expected and expected.strip().lower() in actual.lower() else 0.0
    return EvaluationResult(key="correctness", score=score)


def run_evaluation(*, dataset_name: str, experiment_prefix: str = "agentic_ai") -> Any:
    """Run the graph against a LangSmith dataset and return the experiment results."""
    client = Client()
    return client.evaluate(
        _default_target(),
        data=dataset_name,
        evaluators=[_correctness_evaluator],
        experiment_prefix=experiment_prefix,
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agentic_ai-evals")
    p.add_argument("--dataset", required=True, help="LangSmith dataset name or ID")
    p.add_argument("--prefix", default="agentic_ai", help="Experiment name prefix")
    args = p.parse_args(argv)
    run_evaluation(dataset_name=args.dataset, experiment_prefix=args.prefix)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
