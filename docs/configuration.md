# Configuration

All runtime configuration is centralised in `Settings` (`src/agentic_ai/config.py`).
Fields read from environment variables, `.env`, or defaults in that order.
`get_settings()` caches the resolved instance for the process lifetime.

## Environment variables

| Variable | Required | Default | Notes |
|---|---|---|---|
| `MONGODB_URI` | yes | - | Must be `mongodb+srv://` or include `tls=true` (see [TLS enforcement](#tls-enforcement)) |
| `MONGODB_DB` | no | `agentic_ai` | Database name inside the Atlas cluster |
| `DATA_AGENT_MONGODB_URI` | no | falls back to `MONGODB_URI` | Least-privilege URI for the data agent; see [security.md](security.md) |
| `LLM_PROVIDER` | no | `bedrock` | Any provider supported by `langchain.chat_models.init_chat_model` |
| `LLM_MODEL` | no | `us.anthropic.claude-sonnet-4-5-v2:0` | Model ID for the configured provider |
| `AWS_DEFAULT_REGION` | no | `us-east-1` | Used only when `LLM_PROVIDER=bedrock` |
| `VOYAGE_API_KEY` | yes | - | Voyage AI API key (secret) |
| `VOYAGE_DOCUMENT_MODEL` | no | `voyage-4` | High-capacity model used for ingestion |
| `VOYAGE_QUERY_MODEL` | no | `voyage-4-lite` | Latency-optimised model used for queries |
| `VOYAGE_MODEL` | no | `voyage-4` | Deprecated; retained for migration paths |
| `VOYAGE_DIMENSIONS` | no | `1024` | Must match the Atlas Vector Search index `numDimensions` |
| `VOYAGE_RERANK_MODEL` | no | `rerank-2.5` | Model used by `VoyageAIRerank` |
| `VOYAGE_BASE_URL` | no | _(unset)_ | Gateway URL (e.g. MongoDB AI Gateway); ends at `/v1` |
| `LANGSMITH_TRACING` | no | `false` | When `true`, tracing is enabled and `/feedback` mirrors to LangSmith |
| `LANGSMITH_API_KEY` | no | _(unset)_ | Required when tracing is enabled |
| `LANGSMITH_PROJECT` | no | `agentic_ai` | Project name shown in LangSmith |
| `SEMANTIC_CACHE_THRESHOLD` | no | `0.9` | Cosine similarity threshold for cache hits |
| `MAX_HOPS` | no | `8` | Supervisor terminates after this many classifications |
| `ALLOW_INSECURE` | no | `false` | Bypass the TLS check for local development only |
| `DOMAIN` | no | `reference` | Default domain pack under `domains/<DOMAIN>/` for the CLI/worker and as the fallback when `POST /chat` arrives without an `X-Domain` header. Rejected if it contains `/`, `\`, or `..`. |
| `DOMAINS_ROOT` | no | `<repo>/domains` | Directory that holds domain packs. The container image sets this to `/app/domains`. |
| `FRONTEND_ORIGIN` | no | `http://localhost:3000` | Origin allowed by the backend's CORS policy when `ALLOW_INSECURE=false`. Compose sets this to the ingress URL. |
| `FRONTEND_PORT` | no | `3000` | Host port the nginx-served SPA container binds to. Read by compose only. |
| `AGENTIC_AI_PORT` | no | `8011` | Host port the backend container binds to. Read by compose only. |

Unit tests set a stable subset of these via an autouse `monkeypatch` fixture
(`tests/unit/conftest.py:12`).

### Streaming worker variables

The change-stream worker reads resume tokens from disk. Precedence order
(`src/agentic_ai/ingestion/stream_worker.py:29`):

1. `AGENTIC_AI_STATE_DIR` - explicit override
2. `XDG_STATE_HOME` → `$XDG_STATE_HOME/agentic_ai`
3. Fallback: `~/.agentic_ai`

The token file is `<state dir>/stream_resume_token.json`.

### Kafka producer variables

Used only by `streaming/producer.py` (the synthetic demo producer):

| Variable | Default |
|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` |
| `KAFKA_TOPIC` | `events` |
| `EVENT_RATE_HZ` | `2` |

## Collection names

Collection names default to what production deployments typically use, but
every one is overridable through `Settings` (not through env vars). Override
by subclassing `Settings` or by setting a field before the `lru_cache` resolves.

| Attribute | Default | Purpose |
|---|---|---|
| `checkpoints_collection` | `checkpoints` | `MongoDBSaver` state snapshots |
| `checkpoint_writes_collection` | `checkpoint_writes` | Pending intra-step writes |
| `long_term_memory_collection` | `long_term_memory` | `MongoDBStore` vector memory |
| `chat_history_collection` | `chat_history` | `MongoDBChatMessageHistory` logs |
| `llm_cache_collection` | `llm_cache` | `MongoDBAtlasSemanticCache` entries |
| `knowledge_base_collection` | `knowledge_base` | Vector KB + `$search` lexical KB |
| `knowledge_graph_collection` | `knowledge_graph` | `MongoDBGraphStore` entities |
| `stream_events_collection` | `stream_events` | Atlas Stream Processing `$merge` sink |
| `feedback_collection` | `feedback` | Run scores from `POST /feedback` |

## Index names

| Attribute | Default | Type |
|---|---|---|
| `knowledge_base_vector_index` | `vector_index` | Atlas `vectorSearch` (1024-dim cosine + `metadata.source` filter) |
| `knowledge_base_search_index` | `search_index` | Atlas `search` (dynamic mappings) |
| `llm_cache_vector_index` | `llm_cache_semantic_index` | Atlas `vectorSearch` + `llm_string` filter |
| `long_term_memory_vector_index` | `memory_semantic_index` | Atlas `vectorSearch` |

## Tunables

### `SEMANTIC_CACHE_THRESHOLD`

Minimum cosine similarity for a semantic cache hit. Lower values increase hit
rate at the cost of freshness; higher values make the cache conservative.
Tests and integration suites clear `llm_cache` between runs to bypass the
cache deterministically.

### `MAX_HOPS`

Upper bound on supervisor classifications per turn. The supervisor increments
`hop_count` on every pass; once `hop_count > MAX_HOPS`, the supervisor forces
`"finish"` and the graph terminates. This is a loop-guard, not a quality knob.

The HTTP handler and CLI also set LangGraph's `recursion_limit` in the
`RunnableConfig` to `max(4 * MAX_HOPS, 50)` so that `create_react_agent`
specialists have room for several tool-use rounds before the outer graph's
recursion counter trips. LangGraph's default `recursion_limit` (25) is too low
for supervised react-agent specialists and would surface as `GraphRecursionError`
before the supervisor could finish.

## Domain packs

### `DOMAIN`

Selects which pack under `domains/<DOMAIN>/` backs the running process.
Defaults to `reference`. Values must be simple identifiers - the pydantic
validator rejects anything containing `/`, `\`, or `..` (path-traversal
guard). The loader (`agentic_ai.domain_pack.get_active_pack`) raises
`DomainPackError` at startup if the directory, `pack.yaml`, or `prompts.py`
is missing, or if `pack.yaml` is missing any of `name` / `description` /
`allow_list`, or if `prompts.py` is missing any of the five required
constants.

### `DOMAINS_ROOT`

Where the loader looks for packs. Defaults to the repository root's
`domains/` directory (resolved from `agentic_ai/config.py`'s install
location). The container image pins it to `/app/domains`; the compose file
bind-mounts `./domains` there so host-side edits are visible without a
rebuild.

### `MONGODB_DB_PREFIX` (test tooling only)

Used by `scripts/deploy.sh`, the per-domain integration tests, and the
functional tier to map `DOMAIN` to an isolated database. Not read by
runtime code. Defaults to `agentic_ai`, producing `agentic_ai_healthcare`,
`agentic_ai_finance`, etc.

### Multi-domain runtime DB routing

`src/agentic_ai/domain_pack.py:db_for(domain)` is the single source of
truth:

- `db_for(None)` → `Settings.mongodb_db` verbatim (CLI / worker path).
- `db_for("finance")` → `{Settings.mongodb_db}_finance` with any trailing
  underscore stripped. So `MONGODB_DB=agentic_ai` yields
  `agentic_ai_finance` when the web server receives `X-Domain: finance`.

Every per-domain caller (`build_store`, `build_checkpointer`, `get_db`,
`get_data_tools`, the KB / KG tool factories) accepts an optional
`db_name` argument that defaults to `Settings.mongodb_db` so existing
single-domain callers keep working.

## Semantic cache on the server

The LangChain `MongoDBAtlasSemanticCache` is installed as a
**process-global** LLM cache via `set_llm_cache()`. That global cannot be
scoped per request without serializing concurrent requests at an
`asyncio.Lock`. Measured cost for a 5-domain parallel workload: **~4.3x**
wall-time regression.

Policy:

- **CLI / worker path** — `install_semantic_cache()` runs once at startup
  and the cache is bound to `Settings.mongodb_db`. Active.
- **Web server path** (`POST /chat`) — the cache is **not** installed
  server-side. The tradeoff is documented in `src/agentic_ai/server/app.py`
  above the `astream_events` loop.

If you want the cache on the server path, the cleanest fix is to thread
per-call `cache=` via `llm.with_config({"cache": ...})` rather than a
global swap. That's a deliberate refactor, not a config flag.

## TLS enforcement

`Settings._enforce_tls` (`src/agentic_ai/config.py:86`) runs as a pydantic
`model_validator`. It rejects any `MONGODB_URI` that:

- does **not** start with `mongodb+srv://`, **and**
- does **not** contain `tls=true` or `ssl=true`

`ALLOW_INSECURE=true` bypasses the check - intended only for local development
against unauthenticated test clusters.

## Secret redaction

`Settings.__repr__` and `__str__` return `<Settings db=... provider=... [redacted]>`.
Accidental logging of a settings object cannot leak credentials.

## Example `.env`

```bash
MONGODB_URI=mongodb+srv://user:pass@agentic-ai.xxx.mongodb.net/?retryWrites=true&w=majority
MONGODB_DB=agentic_ai
VOYAGE_API_KEY=pa-...

LLM_PROVIDER=bedrock
LLM_MODEL=us.anthropic.claude-sonnet-4-5-v2:0
AWS_DEFAULT_REGION=us-east-1

VOYAGE_DOCUMENT_MODEL=voyage-4
VOYAGE_QUERY_MODEL=voyage-4-lite
VOYAGE_DIMENSIONS=1024
VOYAGE_RERANK_MODEL=rerank-2.5

LANGSMITH_TRACING=true
LANGSMITH_API_KEY=ls_...
LANGSMITH_PROJECT=agentic_ai

SEMANTIC_CACHE_THRESHOLD=0.9
MAX_HOPS=8

# Active domain pack (one of the five shipped packs or your own).
# Leave unset (or set to "reference") for the neutral demo.
DOMAIN=reference
```
