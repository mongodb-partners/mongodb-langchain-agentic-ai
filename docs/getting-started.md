# Getting Started

This walkthrough takes you from a clean checkout to a working agent REPL in
about ten minutes. You will install dependencies, provision an Atlas cluster,
seed sample data, and ask the supervisor graph a question.

## Prerequisites

- Python 3.11 or later
- [`uv`](https://github.com/astral-sh/uv) for dependency management
- A MongoDB Atlas cluster at tier **M10 or higher** (free-tier M0 cannot host
  Atlas Vector Search dedicated nodes)
- A [Voyage AI API key](https://docs.voyageai.com/docs/api-key-and-installation)
- AWS credentials with Bedrock access for the default LLM
  (`us.anthropic.claude-sonnet-4-5-v2:0` in `us-east-1`), or another provider
  supported by `langchain.chat_models.init_chat_model`

## 1. Install

```bash
git clone <this-repo>
cd mongodb-langchain-agentic-ai
uv sync --extra dev
```

`uv sync` resolves from `uv.lock` and materializes a `.venv/`. The `--extra dev`
flag pulls in pytest, ruff, mypy, and mongomock.

## 2. Configure

```bash
cp .env.example .env
```

Edit `.env` and set the three required keys:

```bash
MONGODB_URI=mongodb+srv://USER:PASS@your-cluster.mongodb.net/?retryWrites=true&w=majority
MONGODB_DB=agentic_ai
VOYAGE_API_KEY=pa-...
```

AWS credentials come from the standard resolution chain (`AWS_PROFILE`, env
vars, EC2 instance profile, etc.). See [configuration.md](configuration.md)
for every supported variable.

The TLS validator rejects any non-`mongodb+srv://` URI that does not include
`tls=true`. For local testing only, set `ALLOW_INSECURE=true`.

## 3. Provision Atlas indexes

Every index the graph needs is created by `ensure_indexes()`:

```bash
uv run python -c "from agentic_ai.persistence.indexes import ensure_indexes; ensure_indexes()"
```

This is idempotent; it is safe to re-run. Atlas Vector Search indexes take a
minute or two to become queryable.

## 4. Seed sample data

```bash
# Default (reference pack): orders / customers / products
uv run agentic-ai seed

# Pick a different pack - no code or image changes needed
DOMAIN=healthcare uv run agentic-ai seed
```

This loads three fixture files from the active pack's `domains/<DOMAIN>/seeds/`:

- `knowledge_base.json` - embedded into the vector KB
- `knowledge_graph.json` - extracted into the graph KB
- `operational/*.json` - bulk-inserted into the pack's operational collections
  (e.g. `customers` / `orders` / `products` for `retail`;
  `patients` / `encounters` / `medications` for `healthcare`).

`DOMAIN` defaults to `reference`. See
[domain-adaptation.md](domain-adaptation.md) for the full pack model and the
list of shipped packs.

## 5. Ask a question

Interactive REPL:

```bash
uv run agentic-ai chat --user alice
```

```
agentic_ai chat (user=alice, thread=cli-default) - Ctrl-D to exit
> What indexes does Atlas Vector Search require?
```

One-shot invocation (useful in scripts):

```bash
uv run agentic-ai chat --once "Summarize MongoDBSaver's role." --user alice
```

## 6. Run the HTTP server

```bash
uv run agentic-ai serve --port 8000
```

FastAPI is now serving:

- `POST /chat` - SSE stream (send `{ "user_id": "...", "message": "..." }`)
- `POST /feedback` - persist a score and mirror it to LangSmith
- `GET /health` - pings MongoDB

Smoke-test with curl:

```bash
curl -N -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"user_id":"alice","message":"hi"}'
```

SSE frames arrive one `data:` line at a time, ending with `event: done`.

## 6a. Single-command deploy

For the whole sequence (compose up → health → seed → URL), use:

```bash
scripts/demo.sh healthcare
```

Re-run with a different `<domain>` to swap packs. The container does not
rebuild between runs - `domains/` is bind-mounted so changes are picked up on
container restart.

## 7. Explore with LangGraph Studio

The project ships a `langgraph.json` manifest pointing at `build_graph`:

```bash
uv run langgraph dev
```

This opens the LangGraph playground where you can step the graph, inspect
state at each super-step, and replay from a checkpoint.

## What next

- [Architecture](architecture.md) - how the supervisor graph fits together
- [Configuration](configuration.md) - env vars, collection names, tunables
- [Streaming](streaming.md) - wire up Kafka + Atlas Stream Processing
- [Testing](testing.md) - run the test suite
- [Domain Adaptation](domain-adaptation.md) - point the reference at a new industry
