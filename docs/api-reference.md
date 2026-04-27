# API Reference

Three entry surfaces expose the compiled graph:

- [HTTP API](#http-api) - FastAPI with SSE streaming
- [CLI](#cli) - `agentic-ai` command
- [Python API](#python-api) - factories and tools

## HTTP API

`create_app()` (`src/agentic_ai/server/app.py:42`) returns a `FastAPI` instance.
`get_asgi_app()` is the uvicorn factory and is declared in the CLI as
`agentic_ai.server.app:get_asgi_app`.

Base URL: configurable; defaults to `http://0.0.0.0:8000` (`agentic-ai serve`).

### `POST /chat`

Stream tokens for a single user turn via Server-Sent Events.

**Request body**

| Field | Type | Required | Description |
|---|---|---|---|
| `user_id` | string | yes | Scopes long-term memory and enforces the auth boundary |
| `thread_id` | string | no | LangGraph thread ID for checkpoint resume; defaults to `{user_id}:default` |
| `message` | string | yes | User message content |

**Response**

`Content-Type: text/event-stream`. Each frame is one of:

| `event` | `data` payload | Meaning |
|---|---|---|
| `token` | chunk of text | Partial LLM output; concatenate in order |
| `done` | `[DONE]` | Stream finished successfully |
| `error` | `TypeName: message` | Graph raised; stream ended |

**Side effects**

- Appends the user message to `chat_history` via `MongoDBChatMessageHistory`.
- Appends the concatenated final answer to `chat_history` once streaming
  completes.
- `PyMongoError` on either append is logged and swallowed; the SSE stream is
  never interrupted by a persistence failure.

**Example**

```bash
curl -N -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"user_id":"alice","thread_id":"conv-1","message":"What is MongoDBSaver?"}'
```

Omitting `user_id` returns HTTP 422 (FastAPI validation).

### `POST /feedback`

Persist a run score, optionally mirroring it to LangSmith.

**Request body**

| Field | Type | Required |
|---|---|---|
| `run_id` | string | yes |
| `score` | number | yes |
| `comment` | string \| null | no |
| `user_id` | string | yes |

**Response**

```json
{ "ok": true }
```

**Side effects**

- Inserts `{ run_id, score, comment, user_id, created_at }` into the `feedback`
  collection.
- If `LANGSMITH_TRACING=true`, calls `langsmith.Client().create_feedback(...)`
  with `key="user_score"`. LangSmith mirror failures are logged and swallowed.

**Error cases**

- `PyMongoError` on insert → HTTP 500.
- LangSmith failures do not surface to the caller.

### `GET /health`

Ping MongoDB and return liveness metadata.

**Response**

```json
{
  "mongo": "ok",
  "db": "agentic_ai",
  "ts": "2026-04-27T12:00:00+00:00"
}
```

If the admin ping raises, `mongo` becomes `error: <ExceptionClassName>`. The
endpoint still returns 200.

## CLI

Entry point: `agentic-ai` (`pyproject.toml:48` → `agentic_ai.cli:main`).

```
agentic-ai [-h] {chat,seed,serve} ...
```

### `agentic-ai chat`

Interactive REPL or one-shot graph invocation.

| Flag | Default | Description |
|---|---|---|
| `--once MESSAGE` | _(none)_ | Run a single prompt and exit |
| `--user USER_ID` | `demo-user` | Scopes long-term memory |
| `--thread THREAD_ID` | `cli-default` | Checkpoint key |

**Behaviour**

- Builds the compiled graph and a `MongoDBChatMessageHistory` keyed by
  `--thread`.
- Invokes the graph with `{"messages": [HumanMessage], "hop_count": 0, "user_id": ...}`.
- Prints the last `AIMessage.content` from the returned state.
- In REPL mode, exits on `/quit`, `/exit`, or Ctrl-D.
- `PyMongoError` on history appends is logged and swallowed.

### `agentic-ai seed`

Run `agentic_ai.ingestion.seed.seed_all()` and print the counts:

```json
{"knowledge_base": 12, "knowledge_graph": 8, "operational": {"customers": 5, "orders": 10, "products": 7}}
```

Fixtures come from `src/agentic_ai/domain/seeds/`. Replace that directory to
retarget the reference.

### `agentic-ai serve`

Boot the FastAPI app via uvicorn.

| Flag | Default |
|---|---|
| `--host HOST` | `0.0.0.0` |
| `--port PORT` | `8000` |
| `--reload` | _(off)_ |

The ASGI app is created lazily through `get_asgi_app()` so tests can build it
without the uvicorn boot path.

## Python API

The package exposes a small surface of factories that compose into the graph.
All factories are memoised with `@lru_cache(maxsize=1)` so tests that swap
providers must call `.cache_clear()` first.

### `agentic_ai.graph`

- `build_graph() -> CompiledStateGraph` - Compiles the supervisor graph with
  `MongoDBSaver` as the checkpointer and `MongoDBStore` as the long-term
  memory store. Installs the semantic cache once per process.
- `build_graph_uncheckpointed() -> CompiledStateGraph` - Same graph without
  persistence. Used only by unit tests.

### `agentic_ai.agents.state`

```python
from agentic_ai.agents.state import AgentState, Destination
```

`AgentState(TypedDict)` - see [architecture.md](architecture.md#shared-state).

### `agentic_ai.models`

- `get_llm() -> BaseChatModel`
- `get_embeddings() -> Embeddings` (returns `AsymmetricVoyageEmbeddings`)
- `get_reranker() -> VoyageAIRerank`

### `agentic_ai.persistence`

- `persistence.mongo.get_client() -> MongoClient` - singleton connection
- `persistence.mongo.get_db() -> Database`
- `persistence.mongo.reset_for_tests()` - clears the singleton
- `persistence.indexes.ensure_indexes()` - idempotent DDL for every index
- `persistence.vector_store.build_vector_store() -> MongoDBAtlasVectorSearch`
- `persistence.graph_store.build_graph_store() -> MongoDBGraphStore`
- `persistence.checkpointer.build_checkpointer() -> MongoDBSaver`
- `persistence.store.build_store() -> MongoDBStore`
- `persistence.store.build_namespace(user_id) -> ("user", user_id, "memories")`
- `persistence.chat_history.build_chat_history(session_id) -> MongoDBChatMessageHistory`
- `persistence.semantic_cache.install_semantic_cache() -> MongoDBAtlasSemanticCache`
- `persistence.semantic_cache.is_installed() -> bool`

### `agentic_ai.tools.knowledge_base_search`

Three LangChain tools bound into the `search` agent:

```python
@tool
def knowledge_base_search(query: str, k: int = 4, source: str | None = None) -> list[dict]:
    ...
```

- Runs `$vectorSearch` through `MongoDBAtlasVectorSearch`.
- When `source` is provided, forwards `{"metadata.source": {"$eq": source}}`
  as a `pre_filter` so Atlas narrows candidates during HNSW traversal.
- Fetches `max(k*3, k)` candidates, reranks through Voyage `rerank-2.5`, trims
  to `k`. Rerank failures fall back to vector order.
- Returns `[{"text": str, "metadata": dict}, ...]`.

```python
@tool
def knowledge_base_hybrid_search(query: str) -> list[dict]:
    ...
```

- Uses `MongoDBAtlasHybridSearchRetriever` for Reciprocal Rank Fusion over
  `$vectorSearch` + Atlas `$search`.
- Same rerank/trim post-processing; returns four results.

```python
@tool
def knowledge_graph_search(query: str) -> str:
    ...
```

- Delegates to `MongoDBGraphStore.chat_response`.
- On an `OperationFailure` from the upstream library (e.g. malformed `$in`),
  returns the sentinel string
  `"No matching entities found in the knowledge graph for this query."` so the
  agent can fall back to parametric knowledge.

### `agentic_ai.tools.database_toolkit`

- `enforce_safety(collection, pipeline_text, allow_list) -> str` - validates a
  pipeline against the [safety policy](security.md#data-agent-safety-wrapper)
  and returns a safe version or raises `QueryRefusedError`.
- `get_data_tools() -> list[BaseTool]` - returns every toolkit tool wrapped in
  `_SafeToolWrapper`. This is what `data_agent` binds.
- `DEFAULT_ALLOW_LIST` - `{"orders", "customers", "products", "tickets", "faqs", "operational_data"}`.
- `DEFAULT_PIPELINE_LIMIT` - `1000`. Injected when a pipeline lacks `$limit`.
- `QueryRefusedError` - raised by `enforce_safety` on policy violations.

### `agentic_ai.ingestion`

- `ingestion.seed.seed_all(*, seeds_dir=None) -> dict` - runs the three seeders
  and returns a summary.
- `ingestion.seed.seed_knowledge_base(...) -> int`
- `ingestion.seed.seed_knowledge_graph(...) -> int`
- `ingestion.seed.seed_operational_data(...) -> dict[str, int]`
- `ingestion.stream_worker.run_once(*, max_events=None, resume_after=None) -> int`
- `ingestion.stream_worker.run_with_backoff(*, max_attempts=None, base_delay=1.0, cap=60.0)`
- `ingestion.asp.default_pipeline_spec(*, kafka_topic="events", atlas_db="agentic_ai", atlas_coll="stream_events") -> list[dict]`
- `ingestion.asp.register_pipeline(sp_uri, *, pipeline_name, pipeline_spec)`
- `ingestion.asp.stop_pipeline(sp_uri, pipeline_name)`

### `agentic_ai.evals`

- `run_evaluation(*, dataset_name, experiment_prefix="agentic_ai")` - runs the
  graph against a LangSmith dataset with a substring-match correctness
  evaluator.
- `main([...])` - CLI for the above (`--dataset`, `--prefix`).

### `agentic_ai.config`

- `get_settings() -> Settings` - cached per process
- `Settings` - pydantic model; see [configuration.md](configuration.md)
