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


@lru_cache(maxsize=1)
def _database() -> MongoDBDatabase:
    s = get_settings()
    # Prefer the dedicated least-privilege URI if configured; fall back to the
    # runtime credential for zero-config demos.
    uri_secret = s.data_agent_mongodb_uri or s.mongodb_uri
    return MongoDBDatabase.from_connection_string(
        connection_string=uri_secret.get_secret_value(),
        database=s.mongodb_db,
    )


@lru_cache(maxsize=1)
def _toolkit() -> MongoDBDatabaseToolkit:
    return MongoDBDatabaseToolkit(db=_database(), llm=get_llm())


def get_data_tools() -> list[BaseTool]:
    """Return the MongoDBDatabaseToolkit tools wrapped with the safety layer.

    The allow-list is sourced from the active domain pack — each pack declares
    the set of operational collections its data agent is permitted to query.
    """
    allow_list = set(get_active_pack().allow_list)
    tools = list(_toolkit().get_tools())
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
        # For the query tool, kwargs include 'query' (pipeline JSON) and possibly 'collection'.
        pipeline_text = (
            kwargs.get("query")
            or kwargs.get("pipeline")
            or (args[0] if args else "")
        )
        collection = kwargs.get("collection", "")
        if isinstance(pipeline_text, str) and pipeline_text:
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
        return self.inner._run(*args, **kwargs)

    async def _arun(self, *args: Any, **kwargs: Any) -> Any:
        return self._run(*args, **kwargs)
