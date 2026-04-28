"""NL → MQL via :class:`MongoDBDatabaseToolkit` with a defense-in-depth safety wrapper.

Protections layered on top of the native toolkit:

1. **Collection allow-list**: only whitelisted collections are queryable.
2. **Underscore block**: any collection whose name begins with ``_`` is refused (internal / system).
3. **Destructive-op refusal**: pipelines containing ``$out``, ``$merge``, ``$function`` server-side
   JS, or insert/update/delete operators are refused.
4. **Implicit ``$limit``**: pipelines without an explicit ``$limit`` stage are capped at 1000
   documents.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mongodb.agent_toolkit import MongoDBDatabase, MongoDBDatabaseToolkit

from ..config import get_settings
from ..domain_pack import get_active_pack
from ..models import get_llm

DESTRUCTIVE_PATTERNS = re.compile(
    r"\$(out|merge|function|where|accumulator)\b", re.IGNORECASE
)
# Additional word-level guard for insert/update/delete keywords appearing in a pipeline JSON blob
KEYWORD_PATTERNS = re.compile(r"\b(drop|deleteMany|deleteOne|updateMany|updateOne|insertMany|insertOne)\b")

DEFAULT_PIPELINE_LIMIT = 1000

# Regex to extract the collection name from a ``db.<collection>.aggregate(...)`` query string —
# the format produced by langchain-mongodb's ``mongodb_query`` tool.
_COLLECTION_FROM_QUERY_RE = re.compile(r"^db\.(\w+)\.")


class QueryRefusedError(RuntimeError):
    """Raised when a tool-generated query violates safety policy."""


def _looks_destructive(pipeline_text: str) -> str | None:
    if DESTRUCTIVE_PATTERNS.search(pipeline_text):
        return "destructive aggregation stage"
    if KEYWORD_PATTERNS.search(pipeline_text):
        return "destructive keyword"
    return None


def _has_explicit_limit(pipeline_text: str) -> bool:
    return "$limit" in pipeline_text


def _extract_collections(tool_name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> list[str]:
    """Derive the target collection name(s) from the tool invocation.

    The ``langchain-mongodb`` toolkit exposes four tools, each with a different
    parameter layout:

    * ``mongodb_query`` / ``mongodb_query_checker`` — a single ``query`` param
      formatted as ``db.<collection>.aggregate([...])``.
    * ``mongodb_schema`` — a ``collection_names`` kwarg (comma-separated string).
    * ``mongodb_list_collections`` — no collection param; returns empty.
    * Legacy / test paths may still pass ``collection`` as a kwarg.
    """
    # 1) Legacy explicit kwarg (test compatibility).
    coll = kwargs.get("collection")
    if coll:
        return [coll]

    # 2) ``mongodb_schema`` passes comma-separated collection names.
    if tool_name == "mongodb_schema":
        names_str = kwargs.get("collection_names", "")
        if names_str:
            return [n.strip() for n in names_str.split(",") if n.strip()]
        return []

    # 3) ``mongodb_list_collections`` has no collection target — pass through.
    if tool_name == "mongodb_list_collections":
        return []

    # 4) Extract from ``db.<coll>.aggregate(...)`` query string.
    query_str = kwargs.get("query") or kwargs.get("pipeline") or (args[0] if args else "")
    if isinstance(query_str, str):
        m = _COLLECTION_FROM_QUERY_RE.match(query_str.strip())
        if m:
            return [m.group(1)]

    return []


def enforce_safety(
    collection: str,
    pipeline_text: str,
    allow_list: set[str] | frozenset[str],
) -> str:
    """Inspect a pipeline request and return a safe version, or raise.

    - refuses ``_``-prefixed collections
    - refuses every query when ``allow_list`` is empty (explicit opt-out from the
      active pack — REQ-E-021)
    - refuses collections not in ``allow_list``
    - refuses destructive ops
    - injects a default ``$limit`` if none is present
    """
    if collection.startswith("_"):
        raise QueryRefusedError(
            f"refusing query on internal collection '{collection}' (underscore-prefixed)"
        )
    if len(allow_list) == 0:
        raise QueryRefusedError(
            "no collections are allowed: active domain pack's allow-list is empty"
        )
    if collection not in allow_list:
        raise QueryRefusedError(
            f"refusing query on disallowed collection '{collection}'; "
            f"allow-list: {sorted(allow_list)}"
        )
    reason = _looks_destructive(pipeline_text)
    if reason:
        raise QueryRefusedError(f"refusing destructive pipeline ({reason})")
    if not _has_explicit_limit(pipeline_text):
        # Append a limit stage to the JSON payload. This is conservative — we only append if the
        # payload parses as a JSON array of stage objects.
        try:
            stages = json.loads(pipeline_text)
            if isinstance(stages, list):
                stages.append({"$limit": DEFAULT_PIPELINE_LIMIT})
                return json.dumps(stages)
        except json.JSONDecodeError:
            pass
    return pipeline_text


@lru_cache(maxsize=16)
def _database(db_name: str | None = None) -> MongoDBDatabase:
    s = get_settings()
    # Prefer the dedicated least-privilege URI if configured; fall back to the
    # runtime credential for zero-config demos.
    uri_secret = s.data_agent_mongodb_uri or s.mongodb_uri
    return MongoDBDatabase.from_connection_string(
        connection_string=uri_secret.get_secret_value(),
        database=db_name if db_name is not None else s.mongodb_db,
    )


@lru_cache(maxsize=16)
def _toolkit(db_name: str | None = None) -> MongoDBDatabaseToolkit:
    return MongoDBDatabaseToolkit(db=_database(db_name), llm=get_llm())


def get_data_tools(
    domain: str | None = None, db_name: str | None = None
) -> list[BaseTool]:
    """Return the MongoDBDatabaseToolkit tools wrapped with the safety layer.

    The allow-list is sourced from the active domain pack — each pack declares
    the set of operational collections its data agent is permitted to query.
    ``domain`` and ``db_name`` default to ``None`` (env-driven) for the
    CLI / worker path; the multi-domain web server passes both per request so
    tool sets for different packs don't leak into each other.
    """
    allow_list = set(get_active_pack(domain).allow_list)
    tools = list(_toolkit(db_name).get_tools())
    return [_SafeToolWrapper(inner=t, allow_list=allow_list) for t in tools]


class _SafeToolWrapper(BaseTool):
    """Wraps a toolkit tool; inspects every call for unsafe queries.

    ``allow_list`` is the set of MongoDB collections the wrapped tool may query. An
    empty set refuses every query (matches ``pack.yaml: allow_list: []``). Callers
    should source the set from :func:`agentic_ai.domain_pack.get_active_pack`.
    """

    inner: Any
    allow_list: set[str]
    name: str = "mongo_tool"
    description: str = "MongoDB tool (safety-wrapped)"

    def __init__(self, inner: Any, allow_list: set[str]) -> None:
        # Propagating ``args_schema`` is load-bearing: LangGraph/LangChain renders
        # the tool's JSON schema to the model from this field. Without it, the
        # model generates generic ``{args: "..."}`` calls that the concrete inner
        # tool's typed ``_run(collection=..., query=...)`` signature rejects
        # (surfaces as ``TypeError: _run() got an unexpected keyword argument 'args'``
        # during a Bedrock tool-use round).
        init_kwargs: dict[str, Any] = {
            "inner": inner,
            "name": inner.name,
            "description": inner.description + " (safety-wrapped)",
            "allow_list": set(allow_list),
        }
        inner_schema = getattr(inner, "args_schema", None)
        if inner_schema is not None:
            init_kwargs["args_schema"] = inner_schema
        super().__init__(**init_kwargs)

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        # --- collection allow-list enforcement ---
        collections = _extract_collections(self.inner.name, args, kwargs)
        for coll in collections:
            if coll.startswith("_"):
                return (
                    f"QUERY REFUSED: refusing query on internal collection "
                    f"'{coll}' (underscore-prefixed)"
                )
            if len(self.allow_list) == 0:
                return (
                    "QUERY REFUSED: no collections are allowed: "
                    "active domain pack's allow-list is empty"
                )
            if coll not in self.allow_list:
                return (
                    f"QUERY REFUSED: refusing query on disallowed collection "
                    f"'{coll}'; allow-list: {sorted(self.allow_list)}"
                )

        # --- pipeline safety (destructive-op refusal + implicit $limit) ---
        pipeline_text = (
            kwargs.get("query")
            or kwargs.get("pipeline")
            or (args[0] if args else "")
        )
        if isinstance(pipeline_text, str) and pipeline_text:
            # Use the first extracted collection (or empty string for legacy enforce_safety path).
            collection = collections[0] if collections else ""
            try:
                pipeline_text = enforce_safety(collection, pipeline_text, self.allow_list)
            except QueryRefusedError as exc:
                return f"QUERY REFUSED: {exc}"
            if kwargs.get("query") is not None:
                kwargs["query"] = pipeline_text
            elif kwargs.get("pipeline") is not None:
                kwargs["pipeline"] = pipeline_text
            elif args:
                args = (pipeline_text, *args[1:])
        # Swallow tool-side errors so the react-agent can recover. The
        # MongoDBDatabaseToolkit's info tool in particular raises ValueError
        # when the LLM guesses a nonexistent collection name; letting that
        # propagate crashes the whole turn instead of letting the model retry
        # with an allow-listed collection. Returning the error as a
        # tool_result string closes the loop: the LLM reads the error and
        # corrects itself.
        try:
            return self.inner._run(*args, **kwargs)
        except Exception as exc:
            allow_list_hint = (
                f" Collections you may query for this domain: {sorted(self.allow_list)}"
            )
            return f"TOOL ERROR: {type(exc).__name__}: {exc}.{allow_list_hint}"

    async def _arun(self, *args: Any, **kwargs: Any) -> Any:
        return self._run(*args, **kwargs)
