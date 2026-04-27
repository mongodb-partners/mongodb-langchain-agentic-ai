# Architecture

This document explains the shape of the system: the supervisor graph, how
state flows between agents, and which MongoDB Atlas surfaces back each layer.

## System context

`mongodb-langchain-agentic-ai` is a reference implementation that composes
LangChain, LangGraph, MongoDB Atlas, and Voyage AI into an agentic RAG system.
At the edges it speaks HTTP (FastAPI with SSE), a CLI, and the LangGraph Studio
playground. At the core it compiles a `StateGraph` whose nodes are specialist
agents, and every persistent surface (checkpoints, memory, chat history, vector
store, knowledge graph, semantic cache) is backed by MongoDB Atlas.

```
                 ┌────────────────────────────┐
                 │  CLI / FastAPI / LG Studio │
                 └──────────────┬─────────────┘
                                │
                                ▼
                      ┌───────────────────┐
                      │   Compiled Graph  │
                      │  (supervisor +    │
                      │   4 specialists)  │
                      └──────┬────────────┘
                             │
      ┌──────────────────────┼────────────────────────┐
      │                      │                        │
      ▼                      ▼                        ▼
┌───────────┐          ┌──────────────┐        ┌────────────────┐
│ AWS       │          │ Voyage AI    │        │ MongoDB Atlas  │
│ Bedrock   │          │ embeddings + │        │ • Vector search │
│ (Claude)  │          │ rerank-2.5   │        │ • $search (BM25)│
└───────────┘          └──────────────┘        │ • Change streams│
                                               │ • GraphRAG      │
                                               │ • Stream Proc.  │
                                               └────────────────┘
```

The LLM, embedder, and reranker are provider-swappable. The persistence layer
is not - every component depends on Atlas features (Vector Search, `$search`,
change streams, Atlas Stream Processing).

## Supervisor graph

The compiled graph is built by `agentic_ai.graph.build_graph`
(`src/agentic_ai/graph.py:37`). It is a `langgraph.graph.StateGraph` with one
supervisor and four specialists:

```
                     ┌──────────────┐
        ┌───────────▶│  supervisor  │◀───────────┐
        │            └───────┬──────┘            │
        │                    │ conditional edge  │
        │        ┌───────────┼───────────┐       │
        │        │           │           │       │
        ▼        ▼           ▼           ▼       ▼
   reasoning   data       search      writing   END
```

- **Entry point**: `supervisor`
- **Routing**: `route_from_supervisor` reads `state["next"]` which the supervisor sets
  each turn by asking the LLM for structured output (`RouteDecision`).
- **Return edges**: every specialist unconditionally returns to the supervisor.
- **Termination**: the supervisor emits `"finish"`, which maps to `END`.
- **Safety bound**: `MAX_HOPS` (default 8) forces `"finish"` if the supervisor
  has already run that many times.

### Specialist responsibilities

| Node | File | Tools | Purpose |
|---|---|---|---|
| `supervisor` | `agents/supervisor.py` | structured LLM output | Classify intent, increment `hop_count` |
| `reasoning` | `agents/reasoning_agent.py` | none | Pure multi-step reasoning, no I/O |
| `data` | `agents/data_agent.py` | `MongoDBDatabaseToolkit` (safety-wrapped) | NL → MQL over operational collections |
| `search` | `agents/search_agent.py` | `knowledge_base_search`, `knowledge_base_hybrid_search`, `knowledge_graph_search` | Retrieve from vector KB and graph KB |
| `writing` | `agents/writing_agent.py` | cross-thread memory read/write | Compose the final user-facing answer |

The `data` and `search` nodes are built with `langgraph.prebuilt.create_react_agent`
and cached with `@lru_cache(maxsize=1)` so each process pays the tool-binding cost once.

### Supervisor resilience

`supervisor_node` wraps the structured-output call in a broad `try/except` and
falls back to `"reasoning"` on any provider error or parse failure
(`src/agentic_ai/agents/supervisor.py:40`). This keeps the graph alive when the
LLM returns malformed JSON or the provider hiccups. The hop counter still
advances, so runaway recoveries still terminate at `MAX_HOPS`.

## Shared state

`AgentState` (`src/agentic_ai/agents/state.py`) is a `TypedDict` with four fields:

| Field | Type | Reducer | Who writes it |
|---|---|---|---|
| `messages` | `list[BaseMessage]` | `add_messages` (append-only) | every node |
| `next` | `Destination` literal | last-write-wins | supervisor only |
| `hop_count` | `int` | last-write-wins | supervisor only |
| `user_id` | `str` | last-write-wins | entrypoint (CLI/server) |

`Destination` is `Literal["reasoning", "data", "search", "writing", "finish"]`.

`user_id` is threaded from the caller into the state and into the
`RunnableConfig.configurable` dict so LangGraph stores it on the checkpoint and
the `writing` node can scope long-term memory lookups.

## Persistence surfaces

Every persistence component is a MongoDB Atlas collection. `ensure_indexes()`
(`src/agentic_ai/persistence/indexes.py`) creates every index idempotently.

| Surface | Class | Collection(s) | Index |
|---|---|---|---|
| Short-term checkpoints | `MongoDBSaver` (`langgraph-checkpoint-mongodb`) | `checkpoints`, `checkpoint_writes` | _(created by MongoDBSaver)_ |
| Cross-thread memory | `MongoDBStore` (`langgraph-store-mongodb`) | `long_term_memory` | `memory_semantic_index` (vector, cosine, 1024-dim) |
| Conversation log | `MongoDBChatMessageHistory` | `chat_history` | compound `SessionId` |
| LLM cache | `MongoDBAtlasSemanticCache` | `llm_cache` | `llm_cache_semantic_index` (vector + filter on `llm_string`) |
| Vector KB | `MongoDBAtlasVectorSearch` | `knowledge_base` | `vector_index` + filterable `metadata.source` |
| Lexical KB | Atlas `$search` | `knowledge_base` | `search_index` (dynamic mappings) |
| Knowledge graph | `MongoDBGraphStore` | `knowledge_graph` | _(managed by langchain-mongodb graphrag)_ |
| Stream sink | change stream | `stream_events` | TTL 30d on `ts` |
| Feedback | plain insert | `feedback` | _(none)_ |

Collection names are configurable via `Settings` (`src/agentic_ai/config.py`).
Swap them to run multi-tenant or share a cluster.

### Short-term state (checkpointer)

`MongoDBSaver` persists one document per super-step to `checkpoints` and pending
intra-step writes to `checkpoint_writes`. Every time `graph.invoke` returns,
LangGraph has already committed the new state. Reopening the same `thread_id`
via `graph.get_state(config)` replays the prior run.

### Long-term memory (store)

`build_store()` (`src/agentic_ai/persistence/store.py`) returns a `MongoDBStore`
configured with a Voyage AI vector index. The `writing_node` is the only writer:

1. **Recall**: on each turn, `store.search(("user", user_id, "memories"), query=...)`
   returns up to three prior `(question, answer)` pairs ranked by semantic similarity.
2. **Persist**: after the LLM responds, the turn is stored as a new memory under
   a fresh UUID key.

Both sides are best-effort - any exception is swallowed and logged. See
`_recall_memories` and `writing_node` in `agents/writing_agent.py`.

### Semantic cache

`install_semantic_cache()` (`src/agentic_ai/persistence/semantic_cache.py`) is
called exactly once per process from `build_graph()` when no `domain=` is
passed — i.e. on the CLI / worker path. It registers a process-global
`MongoDBAtlasSemanticCache` via LangChain's `set_llm_cache`. Any LLM call
whose prompt embedding scores above `SEMANTIC_CACHE_THRESHOLD` (default 0.9)
against a cached entry short-circuits to the cached response.

The cache's vector index declares `llm_string` as a filter field, so cache
hits are scoped to the exact `(provider, model, params)` tuple.

The FastAPI server path deliberately does **not** install this cache. Reason:
`set_llm_cache()` is a process-global, and scoping it per-domain per request
forces an `asyncio.Lock` that serializes concurrent cross-domain traffic
(measured ~4.3x wall-time regression on a 5-domain parallel workload). The
async context-managed installers (`scoped_semantic_cache` /
`ascoped_semantic_cache`) remain in the module for callers that accept that
tradeoff, but they're not wired into `POST /chat`. See
[configuration.md](configuration.md#semantic-cache-on-the-server).

## Retrieval pipeline

The Search agent has three retrieval primitives:

| Tool | Backing primitive | When the agent prefers it |
|---|---|---|
| `knowledge_base_search(query, k, source)` | Atlas `$vectorSearch` (`MongoDBAtlasVectorSearch.similarity_search`) | Pure semantic retrieval; optional `source` filter narrows candidates during HNSW traversal |
| `knowledge_base_hybrid_search(query)` | `MongoDBAtlasHybridSearchRetriever` (RRF over `$vectorSearch` + Atlas `$search`) | Queries with distinctive keywords or proper nouns |
| `knowledge_graph_search(query)` | `MongoDBGraphStore.chat_response` | Entity-relation questions |

Both vector/hybrid tools fetch `3*k` candidates and pass them through
`VoyageAIRerank` (`rerank-2.5`) before trimming to the top `k`. A reranker failure
is non-fatal - the tool falls back to vector-store order (`_rerank` in
`tools/knowledge_base_search.py`).

### Asymmetric embeddings

`AsymmetricVoyageEmbeddings` (`src/agentic_ai/models.py`) routes ingestion to
`voyage-4` and queries to `voyage-4-lite`. The two models share a single
embedding space, so documents indexed with the high-capacity model remain
retrievable by lite-model queries. This is a Voyage-recommended pattern for
production retrieval cost.

## Real-time ingestion

The optional streaming path wires Kafka events through Atlas Stream Processing
into the knowledge base:

```
 producer ─▶ Kafka topic "events"
                  │
                  ▼
    ┌──────────────────────────────┐
    │ Atlas Stream Processing      │
    │ $source → $tumblingWindow →  │  (10s window)
    │ $merge → stream_events       │
    └──────────────────────────────┘
                  │
                  ▼
         stream_events collection
                  │ change stream
                  ▼
    ┌──────────────────────────────┐
    │ agentic_ai.ingestion         │
    │   .stream_worker.run_once    │
    └──────────────────────────────┘
                  │
                  ▼
       knowledge_base (vector + text)
```

The worker records resume tokens in the XDG state dir (default
`~/.agentic_ai/stream_resume_token.json`) so restarts pick up mid-stream. The
watcher is wrapped in `run_with_backoff` with an exponential backoff capped at
60 s (`src/agentic_ai/ingestion/stream_worker.py:101`).

See [streaming.md](streaming.md) for the operational steps.

## Model layer

`src/agentic_ai/models.py` exposes three memoized factories:

- `get_llm()` - uses `langchain.chat_models.init_chat_model(model_provider=...)`
  so flipping from Bedrock to OpenAI is a single env-var change.
- `get_embeddings()` - `AsymmetricVoyageEmbeddings(doc, query)`, honouring an
  optional `VOYAGE_BASE_URL` gateway.
- `get_reranker()` - `VoyageAIRerank(model="rerank-2.5", ...)`.

Every agent, tool, retriever, and cache obtains its LLM or embedder through
these factories, so swapping providers touches one module.

## Domain packs

Industry-specific content lives under the top-level `domains/` directory. Five
packs ship with the reference: `reference`, `healthcare`, `finance`, `telco`,
`retail`. Each is a self-contained directory:

```
domains/<pack>/
├── pack.yaml                        # name, description, allow_list
├── prompts.py                       # 5 system prompts in the domain voice
└── seeds/
    ├── knowledge_base.json
    ├── knowledge_graph.json
    └── operational/<collection>.json ...
```

Two ways to pick a pack:

1. **CLI / worker path (single-domain per process)** - `DOMAIN` env var
   selects the pack; `get_active_pack()` caches the result.
2. **Web server path (multi-domain per process)** - the FastAPI handler reads
   an `X-Domain: <pack>` header per request, falls back to env `DOMAIN` when
   absent, and threads the resolved name through the `RunnableConfig` so
   every node (supervisor, reasoning, data, search, writing) reads it out of
   `config["configurable"]["domain"]`.

`src/agentic_ai/domain_pack.py:get_active_pack(domain=None)` resolves the
directory, loads `pack.yaml` (PyYAML), imports `prompts.py` via
`importlib.util`, and returns a frozen `DomainPack` dataclass.
`DomainPackError` is raised if any required file or key is missing. The
result is cached with `functools.lru_cache` keyed on the resolved pack name
so the web server can hold all five packs simultaneously.

All five prompts and the data-agent allow list are sourced from the active
pack at node-invocation time, so the same image serves any domain simply by
setting `DOMAIN` (CLI) or passing `X-Domain` (web). The compose file
bind-mounts `./domains:/app/domains:ro` so operators can edit packs without
rebuilding.

### Multi-domain DB routing

`db_for(domain)` is the single source of truth for which MongoDB database
a request reads and writes:

- `db_for(None)` → `Settings.mongodb_db` verbatim (CLI / worker).
- `db_for("finance")` → `{Settings.mongodb_db}_finance` (web server, keyed
  by the request's domain).

Every per-domain caller (`build_store`, `build_checkpointer`,
`build_chat_history`, `build_vector_store`, `build_graph_store`,
`get_data_tools`, the KB / KG tool factories, and `build_graph` itself)
accepts an optional `db_name` argument keyed on this helper. Thread IDs on
the web path are also domain-scoped as `{user_id}:{domain}:{sub}` so
checkpoint history and chat-history rows never bleed across packs even when
one user chats under multiple domains.

### Node-config injection quirk

Agent node signatures must type `config` as `Optional[RunnableConfig]` (not
`RunnableConfig | None`). LangGraph's node-introspection layer
(`langgraph/_internal/_runnable.py:KWARGS_CONFIG_KEYS`) allowlists a fixed
set of annotation representations when deciding whether to inject the
active `RunnableConfig` at call time; PEP 604 union syntax is not currently
on that list, so `config` silently arrives as `None` and every per-request
route collapses to the env default. Each node file calls this out inline.

Core modules (`persistence/`, `tools/`, `agents/`, `graph.py`, `server/`,
`cli.py`, `ingestion/`) never reference pack content directly. Quality gates
(`tests/unit/test_quality_gates.py`) grep core modules for industry-specific
terms, verify each shipped pack has the required files, and assert that
every pack's `allow_list` exactly matches its `seeds/operational/` filenames.

See [domain-adaptation.md](domain-adaptation.md) for how to author a new
pack.

## Invariants

These are enforced structurally and by tests:

1. **Graph entry**: `supervisor` is always the entry node.
2. **Specialists return to supervisor**: every specialist adds an edge back.
3. **Hop cap**: the supervisor terminates the graph after `MAX_HOPS` classifications.
4. **Checkpoint + store bound at compile**: `build_graph()` wires both before
   returning; the uncheckpointed variant (`build_graph_uncheckpointed`) exists
   only for tests and linters.
5. **TLS required**: `Settings._enforce_tls` rejects any `MONGODB_URI` that is
   neither `mongodb+srv://` nor includes `tls=true` (unless `ALLOW_INSECURE=true`).
6. **Domain isolation**: core modules must not read pack content directly -
   the `agentic_ai.domain_pack` loader is the only permitted reader.
7. **Pack boundary**: each pack's `pack.yaml:allow_list` equals its
   `seeds/operational/` file stems (enforced by a parametrized unit test).
8. **Safety wrapper on data tools**: the data agent binds only the wrapped tools
   returned by `get_data_tools()`, which draws its allow list from the active
   pack at call time.

## Related reading

- [api-reference.md](api-reference.md) - HTTP, CLI, and Python entry points
- [configuration.md](configuration.md) - every `Settings` field
- [security.md](security.md) - safety wrapper and RBAC detail
- [testing.md](testing.md) - how invariants are verified
