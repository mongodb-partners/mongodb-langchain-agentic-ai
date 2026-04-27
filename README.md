# MongoDB Langchain Agentic AI Quickstart

A industry-agnostic agentic-AI reference implementation on the LangChain /
LangSmith + MongoDB Atlas joint architecture. It demonstrates every MongoDB-backed
LangChain surface, a supervisor-routed LangGraph with four specialist agents, a shared
model layer (AWS Bedrock + Voyage AI), Atlas Stream Processing for real-time ingestion,
and LangSmith observability / evals / deployment.

Adapt to **any** industry (telco, logistics, finance, healthcare, etc.) by replacing only
`src/agentic_ai/domain/` no changes to persistence, tools, agents, graph, or interfaces.

![MongoDB Langchain Agentic AI Architecture](docs/langchain_mongodb_arch.png)

---

## What's in the box

| Layer               | MongoDB / LangChain surface                                                   | Module                                                                          |
| ------------------- | ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Short-term state    | `MongoDBSaver` (`langgraph-checkpoint-mongodb`)                               | `agentic_ai.persistence.checkpointer`                                           |
| Cross-thread memory | `MongoDBStore` (`langgraph-store-mongodb`)                                    | `agentic_ai.persistence.store`                                                  |
| Conversation logs   | `MongoDBChatMessageHistory`                                                   | `agentic_ai.persistence.chat_history`                                           |
| LLM dedup cache     | `MongoDBAtlasSemanticCache`                                                   | `agentic_ai.persistence.semantic_cache`                                         |
| Vector KB           | `MongoDBAtlasVectorSearch` + `MongoDBAtlasHybridSearchRetriever` (RRF)        | `agentic_ai.persistence.vector_store`, `agentic_ai.tools.knowledge_base_search` |
| Graph KB            | `MongoDBGraphStore`                                                           | `agentic_ai.persistence.graph_store`                                            |
| NL → MQL            | `MongoDBDatabaseToolkit` (safety-wrapped)                                     | `agentic_ai.tools.database_toolkit`                                             |
| Real-time ingest    | Atlas Stream Processing + Kafka                                               | `streaming/` + `agentic_ai.ingestion.stream_worker`                             |
| LLM + Embeddings    | `init_chat_model` (Bedrock default) + `VoyageAIEmbeddings` + `VoyageAIRerank` | `agentic_ai.models`                                                             |
| Agents              | Supervisor + Reasoning / Data / Search / Writing                              | `agentic_ai.agents.*`                                                           |
| Interfaces          | CLI + FastAPI (SSE) + `langgraph dev` (Studio)                                | `agentic_ai.cli`, `agentic_ai.server`, `langgraph.json`                         |
| Evals               | LangSmith dataset runner                                                      | `agentic_ai.evals`                                                              |

---

## Quickstart

```bash
# 1. Install
uv sync --extra dev

# 2. Configure
cp .env.example .env          # set MONGODB_URI, VOYAGE_API_KEY, AWS creds

# 3. Unit tests (no Atlas needed)
uv run pytest

# 4. Create indexes (idempotent; one-shot)
uv run python -c "from agentic_ai.persistence.indexes import ensure_indexes; ensure_indexes()"

# 5. Seed the knowledge base + knowledge graph + operational collections
uv run python -m agentic_ai.ingestion.seed

# 6. Run
uv run agentic-ai chat --user alice                # CLI REPL
uv run agentic-ai serve --port 8000                 # FastAPI (SSE streaming /chat)
uv run langgraph dev                             # LangGraph Studio / Playground

# 7. Integration suite (requires a running Atlas cluster)
ATLAS_URI="mongodb+srv://..." uv run pytest -m integration
```

### Streaming demo

```bash
cd streaming
docker compose up -d                             # Kafka + Zookeeper + synthetic producer
# In the Atlas UI: create a Stream Processing instance, register Kafka + Atlas connections,
# then apply the mongosh pipeline:
mongosh "<SP-URI>" atlas_sp_pipeline.js
# In another shell, run the change-stream worker (consumes stream_events → knowledge_base):
uv run python -m agentic_ai.ingestion.stream_worker
```

See [docs/operators/atlas-cli-setup.md](docs/operators/atlas-cli-setup.md) for the full one-shot
infrastructure spin-up via the Atlas CLI.

For full reference documentation architecture, API, configuration, deployment,
testing, security, and domain-adaptation guides see [docs/README.md](docs/README.md).

---

## Adapt to another industry

Replace **only** `src/agentic_ai/domain/`:

| File                                | What to change                                                                                                                       |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `domain/prompts.py`                 | Supervisor + agent system prompts in your vocabulary (telco: BSS/OSS, finance: instruments, healthcare: patient-safe phrasing, etc.) |
| `domain/seeds/knowledge_base.json`  | Industry docs (product manuals, runbooks, regulation summaries)                                                                      |
| `domain/seeds/knowledge_graph.json` | Entity-relation sentences for your domain                                                                                            |
| `domain/seeds/operational/*.json`   | Bulk rows to land in operational collections file name becomes the collection name                                                   |

Core code (`persistence/`, `tools/`, `agents/`, `graph.py`, `server/`, `cli.py`,
`ingestion/`, `streaming/`) is untouched. A CI test (`test_TC_08_050_domain_isolated`)
actively verifies no industry-specific strings leak into core modules.

---

## Security & Governance

* **TLS enforced**: `Settings._enforce_tls` rejects any `MONGODB_URI` that isn't `+srv` or
  `tls=true`. `ALLOW_INSECURE=true` is the dev escape hatch.
* **Secrets redacted**: `Settings.__repr__` and `__str__` never emit the URI or API keys.
* **Data agent sandbox**: `database_toolkit.enforce_safety()`:

  * blocks collections starting with `_`
  * rejects pipelines containing `$out` / `$merge` / `$function` / `$where` / `$accumulator`
  * injects `$limit: 1000` if the pipeline has no explicit limit
* **Per-user memory**: every FastAPI `/chat` request requires `user_id`, which scopes the
  `MongoDBStore` namespace so users cannot read each other's long-term memory.
* **RBAC split**: four Atlas database roles are documented in [docs/operators/rbac-example.md](docs/operators/rbac-example.md) so
  the runtime, data agent, ingest worker, and DDL bootstrap each carry least-privilege
  credentials. Set `DATA_AGENT_MONGODB_URI` to route the data agent's `MongoDBDatabaseToolkit`
  through the `agentic_ai_dataagent` role; the shared `MONGODB_URI` remains the default when
  the override is unset.
* **PII**: seed data is synthetic. When ingesting real data, run a PII detection pass first
  (e.g., AWS Comprehend or Presidio) and partition sensitive collections off the data-agent
  allow-list.

---

## Knowledge-base tools

The search agent picks between two vector-backed tools (both in
`agentic_ai.tools.knowledge_base_search`):

| Tool                                             | Backing primitive                                                                | When to prefer                                                                                                                                                                                                                     |
| ------------------------------------------------ | -------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `knowledge_base_search(query, k=4, source=None)` | Atlas `$vectorSearch` via `MongoDBAtlasVectorSearch.similarity_search`           | Pure-semantic queries. Pass `source="runbook"` (or any value present in `metadata.source`) to forward a server-side `pre_filter` on the index's filterable field candidates are narrowed during HNSW traversal, not after ranking. |
| `knowledge_base_hybrid_search(query)`            | `MongoDBAtlasHybridSearchRetriever` (RRF over `$vectorSearch` + Atlas `$search`) | Queries with distinctive keywords / proper nouns where lexical match materially improves recall.                                                                                                                                   |

Both tools return `[{"text": ..., "metadata": ...}]`.

---

## Testing

Two-tier:

| Tier        | Command                        | Requires                                       |
| ----------- | ------------------------------ | ---------------------------------------------- |
| Unit        | `uv run pytest`                | Nothing; uses `mongomock` + fakes               |
| Integration | `uv run pytest -m integration` | `ATLAS_URI` env var pointing at a live cluster |

Quality gates: `ruff check` and `mypy --strict` gate CI; domain isolation is enforced by a
dedicated unit test.

---

## License

Apache-2.0.
