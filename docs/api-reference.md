# API Reference

Four entry surfaces expose the compiled graph:

- [HTTP API](#http-api) - FastAPI with SSE streaming
- [Web UI](#web-ui) - React/Vite SPA (`frontend/`)
- [CLI](#cli) - `agentic-ai` command
- [Python API](#python-api) - factories and tools

## HTTP API

`create_app()` (`src/agentic_ai/server/app.py`) returns a `FastAPI` instance.
`get_asgi_app()` is the uvicorn factory and is declared in the CLI as
`agentic_ai.server.app:get_asgi_app`.

Base URL: configurable; defaults to `http://0.0.0.0:8000` (`agentic-ai serve`).

### Domain resolution

Every endpoint except `POST /feedback` resolves a **domain pack** per request:

| Source | Priority |
|---|---|
| `X-Domain: <pack>` header | highest |
| `DOMAIN` env (fallback) | lowest |

Unknown or malformed domain names (path separators, `..`) → HTTP 400 with a
body listing the installed packs. Domain resolution happens in
`src/agentic_ai/server/domain.py:resolve_domain()`.

### `GET /domains`

Enumerate the installed domain packs for UI selectors / deep links.

**Response**

```json
{
  "domains": [
    {"name": "finance", "description": "Retail-banking pack..."},
    {"name": "healthcare", "description": "Clinical-operations pack..."},
    {"name": "reference", "description": "Neutral reference pack..."},
    {"name": "retail", "description": "Retail operations pack..."},
    {"name": "telco", "description": "Telecom support pack..."}
  ]
}
```

Pack directories that fail to load (malformed YAML, missing `prompts.py`, etc.)
are silently skipped with a WARNING logged; a single broken pack never fails
the whole endpoint.

### `POST /chat`

Stream tokens for a single user turn via Server-Sent Events.

**Headers**

| Header | Required | Description |
|---|---|---|
| `Content-Type: application/json` | yes | |
| `X-Domain: <pack>` | no | Active domain for this request. Falls back to env `DOMAIN` if absent. Unknown pack → HTTP 400. |

**Request body**

| Field | Type | Required | Description |
|---|---|---|---|
| `user_id` | string | yes | Scopes long-term memory and enforces the auth boundary |
| `thread_id` | string | no | Sub-thread for checkpoint resume; defaults to `default` |
| `message` | string | yes | User message content |

The canonical LangGraph `thread_id` used for checkpoint / chat-history writes
is `{user_id}:{domain}:{thread_id or "default"}`. The domain component
prevents state from bleeding across packs when one user chats under
multiple domains.

**Response**

`Content-Type: text/event-stream`. Each frame is one of:

| `event` | `data` payload | Meaning |
|---|---|---|
| `token` | chunk of text | Partial LLM output; concatenate in order |
| `done` | `[DONE]` | Stream finished successfully |
| `error` | `TypeName: message` | Graph raised; stream ended |

Only plain-text content from `AIMessageChunk.content` is forwarded as
`token` frames. Tool-use scaffolding (structured-output blocks, parallel
tool-call chunks) is filtered server-side so the browser never renders
Python-repr garbage.

**Side effects**

- Appends the user message to `chat_history` (per-domain DB) via
  `MongoDBChatMessageHistory`.
- Appends the concatenated final answer to `chat_history` once streaming
  completes.
- `PyMongoError` on either append is logged and swallowed; the SSE stream is
  never interrupted by a persistence failure.

**Example**

```bash
curl -N -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -H 'X-Domain: healthcare' \
  -d '{"user_id":"alice","thread_id":"conv-1","message":"Summarize HA-CDI policy."}'
```

Omitting `user_id` returns HTTP 422 (FastAPI validation). `X-Domain: bogus`
returns HTTP 400.

### `POST /feedback`

Persist a run score to the per-domain DB, optionally mirroring it to LangSmith.

**Headers**

Accepts `X-Domain` to route the insert to the correct per-domain DB; falls
back to env `DOMAIN`.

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

- Inserts `{ run_id, score, comment, user_id, domain, created_at }` into the
  `feedback` collection of the per-domain DB.
- If `LANGSMITH_TRACING=true`, calls `langsmith.Client().create_feedback(...)`
  with `key="user_score"`. LangSmith mirror failures are logged and swallowed.

**Error cases**

- `PyMongoError` on insert → HTTP 500.
- LangSmith failures do not surface to the caller.

### `GET /health`

Ping MongoDB and return liveness metadata (domain-aware).

**Response**

```json
{
  "mongo": "ok",
  "db": "agentic_ai_reference",
  "domain": "reference",
  "ts": "2026-04-27T12:00:00+00:00"
}
```

If the admin ping raises, `mongo` becomes `error: <ExceptionClassName>`. The
endpoint still returns 200.

### CORS

`CORSMiddleware` is installed in `create_app()`:

- `ALLOW_INSECURE=true` → `Access-Control-Allow-Origin: *` (dev / CI).
- Otherwise → `Access-Control-Allow-Origin: ${FRONTEND_ORIGIN:-http://localhost:3000}`.

## Web UI

`frontend/` is a React/Vite SPA modelled on MongoDB LeafyGreen. It's a pure
client of the HTTP API above - all domain routing flows through the
`X-Domain` header.

### Components

```
frontend/src/
├── main.tsx
├── App.tsx
├── api/client.ts          fetchDomains() + streaming fetch SSE parser
├── context/ChatContext.tsx useReducer store; domain, userId, messages, SSE state
├── components/
│   ├── Header.tsx         Brand + read-only model badge ("Bedrock Claude Sonnet")
│   ├── Sidebar.tsx        user_id input, domain list, New Conversation
│   ├── ChatArea.tsx       Empty state with per-domain starter prompts
│   ├── ChatMessage.tsx    Markdown rendering (react-markdown + remark-gfm)
│   └── ChatInput.tsx      Textarea + Send; disables when !domain || !user_id
└── styles/global.css
```

### Deep-link contract

- On mount, reads `?domain=<name>` from `window.location` and pre-selects that
  pack if present in `GET /domains`, else the first available pack.
- On domain change, updates the URL via `history.replaceState` so the active
  pack is always shareable.
- Switching domains calls `CLEAR` on the message reducer — the current chat
  is discarded so the new pack starts fresh.

### SSE parser caveat

`sse_starlette` emits frames separated by `\r\n\r\n` (CRLF per the EventSource
spec). The hand-rolled reader in `frontend/src/api/client.ts` normalizes
`\r\n` → `\n` before splitting, and strips at most one leading space after
`data:` so intentional leading spaces in streamed tokens (e.g. `" there!"`)
survive.

### Running

- Dev: `cd frontend && npm install --legacy-peer-deps && npm run dev`
  (proxies `/api/*` to `http://localhost:8000` via Vite).
- Compose: `docker compose up -d` starts both backend and nginx-served SPA;
  nginx proxies `/api/*` to the backend service with `proxy_buffering off`
  so SSE streams unbuffered.

## CLI

Entry point: `agentic-ai` (`pyproject.toml:48` → `agentic_ai.cli:main`).

```
agentic-ai [-h] {chat,seed,serve} ...
```

The CLI is a single-domain client: it reads `DOMAIN` from env once at
startup and routes the graph to that pack's DB. Multi-domain concurrent
access is the web server's job, not the CLI's.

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

Fixtures come from the active pack's `domains/<DOMAIN>/seeds/` directory
(resolved via the `DOMAIN` env var; defaults to `reference`). See
[domain-adaptation.md](domain-adaptation.md) for the pack layout.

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

Most factories are memoised with `@lru_cache`. Per-domain factories
(`get_active_pack`, `build_store`, `build_checkpointer`, `_database`,
`_toolkit`, `build_graph`) accept an optional `domain`/`db_name` argument and
cache per distinct value so the web server can hold multiple packs
simultaneously. Env-driven callers (CLI, worker) omit the argument and get
the single-pack path.

### `agentic_ai.graph`

- `build_graph(domain=None) -> CompiledStateGraph` - Compiles the supervisor
  graph with `MongoDBSaver` as the checkpointer and `MongoDBStore` as the
  long-term memory store. Both are bound to the domain's DB. When
  `domain=None`, installs the semantic cache once per process.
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
- `persistence.mongo.get_db(db_name=None) -> Database`
- `persistence.mongo.reset_for_tests()` - clears the singleton
- `persistence.indexes.ensure_indexes()` - idempotent DDL for every index
- `persistence.vector_store.build_vector_store(db_name=None) -> MongoDBAtlasVectorSearch`
- `persistence.graph_store.build_graph_store(db_name=None) -> MongoDBGraphStore`
- `persistence.checkpointer.build_checkpointer(db_name=None) -> MongoDBSaver`
- `persistence.store.build_store(db_name=None) -> MongoDBStore`
- `persistence.store.build_namespace(user_id) -> ("user", user_id, "memories")`
- `persistence.chat_history.build_chat_history(session_id, db_name=None) -> MongoDBChatMessageHistory`
- `persistence.semantic_cache.install_semantic_cache() -> MongoDBAtlasSemanticCache` (CLI/worker path)
- `persistence.semantic_cache.scoped_semantic_cache(db_name)` / `ascoped_semantic_cache(db_name)`
  \- context managers that install and restore LangChain's global LLM cache
  around a single block. Note: the web server path does NOT use these (see
  [configuration.md](configuration.md#semantic-cache-on-the-server)).
- `persistence.semantic_cache.is_installed() -> bool`

### `agentic_ai.domain_pack`

- `get_active_pack(domain=None) -> DomainPack` - cached per distinct domain.
- `get_prompts(domain=None) -> PromptBundle`
- `list_available() -> list[dict[str, str]]` - `{name, description}` for every
  valid pack under `DOMAINS_ROOT`. Malformed packs are skipped with a warning.
- `db_for(domain=None) -> str` - resolves the per-domain DB name
  (`{Settings.mongodb_db}_{domain}` when `domain` is set; `Settings.mongodb_db`
  verbatim otherwise).

### `agentic_ai.tools.knowledge_base_search`

Three LangChain tools bound into the `search` agent via
`make_kb_search_tools(db_name)` / `make_kg_search_tool(db_name)`. Each tool
has the target DB baked into its closure so the react-agent doesn't need to
rely on LangGraph propagating `RunnableConfig` to the tool.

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
- On zero hits, returns a single marker row rather than an empty list — an
  empty tool_result content array trips Bedrock Anthropic's strict pairing
  validator (langchain-aws substitutes a placeholder `.` that orphans the
  paired tool_use block).

```python
@tool
def knowledge_base_hybrid_search(query: str) -> list[dict]:
    ...
```

- Uses `MongoDBAtlasHybridSearchRetriever` for Reciprocal Rank Fusion over
  `$vectorSearch` + Atlas `$search`.
- Same rerank/trim post-processing; returns four results. Same empty-hit
  marker-row contract.

```python
@tool
def knowledge_graph_search(query: str) -> str:
    ...
```

- Delegates to `MongoDBGraphStore.chat_response`.
- On any exception from the upstream library (`OperationFailure`,
  `JSONDecodeError`, `AssertionError`, etc.), returns the sentinel string
  `"No matching entities found in the knowledge graph for this query."` so
  the agent can fall back to parametric knowledge.

Factories:

- `make_kb_search_tools(db_name=None) -> tuple[BaseTool, BaseTool]` - returns
  `(knowledge_base_search, knowledge_base_hybrid_search)` bound to `db_name`.
- `make_kg_search_tool(db_name=None) -> BaseTool`
- Module-level `knowledge_base_search`, `knowledge_base_hybrid_search`,
  `knowledge_graph_search` are the default (env-bound) tools, preserved so
  existing callers keep working.

### `agentic_ai.tools.database_toolkit`

- `enforce_safety(collection, pipeline_text, allow_list) -> str` - validates a
  pipeline against the [safety policy](security.md#data-agent-safety-wrapper)
  and returns a safe version or raises `QueryRefusedError`.
- `get_data_tools(domain=None, db_name=None) -> list[BaseTool]` - returns
  every toolkit tool wrapped in `_SafeToolWrapper`. This is what `data_agent`
  binds. The allow-list comes from the named pack; the underlying
  `MongoDBDatabase` connects to `db_name`.
- `_SafeToolWrapper._run` catches tool-side exceptions (e.g. `ValueError:
  collection_names not found` when the LLM hallucinates a nonexistent
  collection) and returns them as tool_result strings with an allow-list
  hint, so the react-agent can retry without crashing the whole turn.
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
