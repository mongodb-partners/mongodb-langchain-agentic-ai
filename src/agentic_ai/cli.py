"""Command-line entrypoint.

Subcommands:
- ``chat``  — REPL or one-shot invocation against the compiled graph.
- ``seed``  — run the seed loader.
- ``serve`` — boot the FastAPI application via uvicorn.

Examples:

    agentic_ai chat --once "hello" --user alice
    agentic_ai seed
    agentic_ai serve --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import argparse
import logging
import sys

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from pymongo.errors import PyMongoError

from .config import get_settings
from .graph import build_graph
from .persistence.chat_history import build_chat_history

log = logging.getLogger(__name__)


def _run_chat(args: argparse.Namespace) -> int:
    from .domain_pack import db_for

    s = get_settings()
    domain = s.domain
    db_name = db_for(domain)
    graph = build_graph(domain=domain)
    history = build_chat_history(args.thread, db_name=db_name)
    config: RunnableConfig = {
        "configurable": {
            "thread_id": args.thread,
            "user_id": args.user,
            "domain": domain,
            "db_name": db_name,
        },
        "recursion_limit": max(4 * s.max_hops, 50),
    }

    def invoke(message: str) -> str:
        try:
            history.add_user_message(message)
        except PyMongoError:
            log.warning("chat_history append (user) failed", exc_info=True)
        state = graph.invoke(
            {"messages": [HumanMessage(content=message)], "hop_count": 0, "user_id": args.user},
            config=config,
        )
        msgs = state.get("messages", []) if isinstance(state, dict) else []
        answer = ""
        for m in reversed(msgs):
            if isinstance(m, AIMessage):
                answer = str(m.content)
                break
        if answer:
            try:
                history.add_ai_message(answer)
            except PyMongoError:
                log.warning("chat_history append (ai) failed", exc_info=True)
        return answer

    if args.once is not None:
        print(invoke(args.once))
        return 0

    print(f"agentic_ai chat (user={args.user}, thread={args.thread}) — Ctrl-D to exit")
    while True:
        try:
            line = input("> ").strip()
        except EOFError:
            print()
            return 0
        if not line:
            continue
        if line in {"/quit", "/exit"}:
            return 0
        print(invoke(line))


def _run_seed(args: argparse.Namespace) -> int:
    # DDL before DML: ensure_indexes() creates the Atlas Vector Search and
    # $search indexes on knowledge_base (and the semantic cache / long-term
    # memory indexes) before the seeder writes embedded documents. Without
    # this, a freshly-seeded per-domain database would contain vectors with
    # no index to retrieve them. The call is idempotent — safe to re-run.
    if getattr(args, "all", False):
        from .ingestion.seed import seed_all_domains

        print(seed_all_domains())
    else:
        from .domain_pack import db_for
        from .ingestion.seed import seed_all
        from .persistence.indexes import ensure_indexes

        domain = get_settings().domain
        ensure_indexes(db_name=db_for(domain))
        print(seed_all())
    return 0


def _run_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .persistence.indexes import ensure_all_domain_indexes

    # Cold-start safety: the first /chat request will query the knowledge base
    # vector index, the semantic cache index, and the long-term memory index.
    # If the operator has never run `seed` against this database, those indexes
    # do not exist yet. ensure_all_domain_indexes() covers every configured
    # domain pack plus the default database, and is idempotent.
    ensure_all_domain_indexes()
    uvicorn.run(
        "agentic_ai.server.app:get_asgi_app",
        host=args.host,
        port=args.port,
        factory=True,
        reload=args.reload,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agentic_ai")
    sub = p.add_subparsers(dest="cmd", required=True)

    chat = sub.add_parser("chat", help="interactive REPL or --once invocation")
    chat.add_argument("--once", type=str, default=None, help="run a single prompt and exit")
    chat.add_argument("--user", type=str, default="demo-user", help="user_id for memory scoping")
    chat.add_argument("--thread", type=str, default="cli-default", help="thread_id (checkpoint key)")
    chat.set_defaults(func=_run_chat)

    seed = sub.add_parser("seed", help="load domain seeds into Atlas")
    seed.add_argument(
        "--all",
        action="store_true",
        default=False,
        help="seed every available domain pack (iterates DOMAINS_ROOT)",
    )
    seed.set_defaults(func=_run_seed)

    serve = sub.add_parser("serve", help="boot the FastAPI app")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=_run_serve)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
