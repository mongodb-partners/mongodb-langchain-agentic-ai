# MongoDB Langchain Agentic AI Quickstart

A industry-agnostic agentic-AI reference implementation on the LangChain /
LangSmith + MongoDB Atlas joint architecture. It demonstrates every MongoDB-backed
LangChain surface, a supervisor-routed LangGraph with four specialist agents, a shared
model layer (AWS Bedrock + Voyage AI), Atlas Stream Processing for real-time ingestion,
and LangSmith observability / evals / deployment.

Adapt to **any** industry by flipping the `DOMAIN` environment variable to one of
five shipped domain packs (`reference`, `healthcare`, `finance`, `telco`, `retail`)
or by dropping your own pack into `domains/<name>/`. No code edits, no image
rebuild, no changes to persistence, tools, agents, graph, or interfaces.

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
| Interfaces          | CLI + FastAPI (SSE) + React/Vite web UI + `langgraph dev` (Studio)            | `agentic_ai.cli`, `agentic_ai.server`, `frontend/`, `langgraph.json`            |
| Evals               | LangSmith dataset runner                                                      | `agentic_ai.evals`                                                              |

---

## Quickstart

### Single-command deploy

```bash
cp .env.example .env                  # set MONGODB_URI, VOYAGE_API_KEY, AWS creds
scripts/deploy.sh healthcare            # or: reference | finance | telco | retail
```

`scripts/deploy.sh <domain>` brings up the compose stack, waits for `/health`,
seeds the chosen pack into an isolated database (`agentic_ai_<domain>`), and
prints the base URL. Re-run with a different `<domain>` to swap packs; no
rebuild, because `domains/` is bind-mounted into the container.

### Local / development flow

```bash
# 1. Install
uv sync --extra dev

# 2. Configure
cp .env.example .env          # set MONGODB_URI, VOYAGE_API_KEY, AWS creds

# 3. Unit tests (no Atlas needed)
uv run pytest

# 4. Create indexes (idempotent; one-shot)
uv run python -c "from agentic_ai.persistence.indexes import ensure_indexes; ensure_indexes()"

# 5. Seed the chosen domain pack into Atlas
DOMAIN=healthcare uv run agentic-ai seed

# 6. Run
DOMAIN=healthcare uv run agentic-ai chat --user alice           # CLI REPL
DOMAIN=healthcare uv run agentic-ai serve --port 8000            # FastAPI (SSE /chat)
uv run langgraph dev                                             # LangGraph Studio

# 6b. Web UI (all five domains served by ONE backend; pick a pack from the sidebar)
#     - Backend routes each request to agentic_ai_<domain> via X-Domain header
#     - Frontend is a React/Vite SPA (LeafyGreen-styled) under ./frontend/
#     - Deep-linkable: http://localhost:3000/?domain=healthcare
docker compose up -d                                             # backend + frontend (nginx)
open http://localhost:3000                                       # or any browser

# 7. Integration suite (requires a running Atlas cluster)
ATLAS_URI="mongodb+srv://..." uv run pytest -m integration --domain=healthcare

# 8. Functional suite (compose stack + HTTP smoke)
ATLAS_URI="mongodb+srv://..." uv run pytest -m functional --domain=healthcare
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

Flip `DOMAIN` to one of the five shipped packs, or add your own under
`domains/<name>/`:

| Pack | Operational schema | Per-pack architecture diagram |
| --- | --- | --- |
| [`reference`](domains/reference/README.md) | orders / customers / products | neutral demo of the stack |
| [`healthcare`](domains/healthcare/README.md) | patients / encounters / medications | clinical-operations assistant |
| [`finance`](domains/finance/README.md) | accounts / transactions / customers | retail-banking operations assistant |
| [`telco`](domains/telco/README.md) | subscribers / tickets / plans | telecom customer-support assistant |
| [`retail`](domains/retail/README.md) | orders / customers / products | retail operations assistant |

Each pack has:

| File                                 | What it holds                                                                                                                        |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------ |
| `pack.yaml`                          | Pack metadata: `name`, `description`, `allow_list` (the set of operational collections the data agent may query).                    |
| `prompts.py`                         | The five system prompts (`SUPERVISOR_PROMPT`, `REASONING_PROMPT`, `DATA_PROMPT`, `SEARCH_PROMPT`, `WRITING_PROMPT`) in domain voice.  |
| `seeds/knowledge_base.json`          | Industry docs (guidelines, policies, runbooks).                                                                                      |
| `seeds/knowledge_graph.json`         | Entity-relation sentences for your domain.                                                                                           |
| `seeds/operational/*.json`           | Bulk rows for each operational collection - file stem becomes collection name and must appear in `pack.yaml:allow_list`.             |

Core code (`persistence/`, `tools/`, `agents/`, `graph.py`, `server/`, `cli.py`,
`ingestion/`, `streaming/`) is untouched. The loader in
`src/agentic_ai/domain_pack.py` resolves the active pack at runtime from the
`DOMAIN` env var. A CI test (`test_TC_08_050_domain_isolated`) actively verifies
no industry-specific strings leak into core modules.

See [docs/domain-adaptation.md](docs/domain-adaptation.md) for the full recipe.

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

Three-tier:

| Tier        | Command                                              | Requires                                                       |
| ----------- | ---------------------------------------------------- | -------------------------------------------------------------- |
| Unit        | `uv run pytest`                                      | Nothing; uses `mongomock` + fakes                              |
| Integration | `uv run pytest -m integration --domain=<pack>`       | `ATLAS_URI` env var pointing at a live cluster                 |
| Functional  | `uv run pytest -m functional --domain=<pack>`        | `ATLAS_URI` + `docker compose` on PATH (brings up the stack)    |

Both the integration and functional tiers accept a repeatable `--domain=<pack>`
flag and default to sweeping all five shipped packs when omitted. Each run
isolates writes to `agentic_ai_<pack>` so packs do not collide on a shared
cluster (override the prefix with `MONGODB_DB_PREFIX=...`).

Quality gates: `ruff check` and `mypy --strict` gate CI; domain isolation and
per-pack structural invariants are enforced by dedicated unit tests.

---

## License

Apache-2.0.
