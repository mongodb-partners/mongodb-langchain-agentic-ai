# Deployment

The reference ships two deployment surfaces: a production-ready Docker image
for the FastAPI app, and a `docker-compose` harness for the streaming demo.
This guide covers both, plus the one-shot Atlas bootstrap.

## Atlas bootstrap

See [operators/atlas-cli-setup.md](operators/atlas-cli-setup.md) for the full Atlas
CLI sequence. In summary:

```bash
atlas clusters create agentic_ai \
  --projectId "$ATLAS_PROJECT_ID" \
  --provider AWS --region US_EAST_1 \
  --tier M10 --mdbVersion 8.0

atlas clusters connectionStrings describe agentic_ai \
  --projectId "$ATLAS_PROJECT_ID" -o json | jq -r '.standardSrv'
# → set as MONGODB_URI in .env
```

Then create every index the graph needs:

```bash
uv run python -c "from agentic_ai.persistence.indexes import ensure_indexes; ensure_indexes()"
```

`ensure_indexes()` is idempotent and can be re-run safely.

## Docker image

The Dockerfile is a two-stage build that produces a minimal runtime image:

| Stage | Base image | Purpose |
|---|---|---|
| `build` | `ghcr.io/astral-sh/uv:python3.11-bookworm-slim` | Hydrate a venv from `uv.lock` with runtime deps only |
| `runtime` | `python:3.11-slim-bookworm` | Non-root user, venv copy, FastAPI default command |

Key characteristics:

- `--no-dev` so pytest/ruff/mypy never ship in the image.
- `UV_COMPILE_BYTECODE=1` precompiles `.pyc` files at build time.
- Runs as the `agentic_ai` UID 1000 user.
- Exposes `8000`.
- Default command: `agentic_ai serve --host 0.0.0.0 --port 8000`.

### Build

```bash
docker build -t agentic_ai:local .
```

### Run

```bash
docker run --rm -p 8010:8000 --env-file .env agentic_ai:local
```

### Override the command

Run the seed loader instead of the server:

```bash
docker run --rm --env-file .env agentic_ai:local agentic_ai seed
```

Run the streaming worker:

```bash
docker run --rm --env-file .env agentic_ai:local \
  python -m agentic_ai.ingestion.stream_worker
```

### `docker-compose` (top level)

`docker-compose.yml` at the repo root wraps the image with a health check:

```bash
docker compose up -d
```

The health check polls `http://127.0.0.1:8000/health` every 10 s. The
container listens on port `8010` on the host (`8010:8000`).

## Streaming stack

A separate compose file at `streaming/docker-compose.yml` brings up Kafka,
Zookeeper, and the synthetic event producer. See [streaming.md](streaming.md)
for the full setup.

```bash
cd streaming && docker compose up -d
```

## LangGraph deploy

The `langgraph.json` manifest at the repo root declares a single graph:

```json
{
  "dependencies": ["."],
  "graphs": { "agentic_ai": "./src/agentic_ai/graph.py:build_graph" },
  "env": ".env",
  "python_version": "3.11"
}
```

Run it locally with `uv run langgraph dev` (opens the LangGraph Studio
playground). Deploy to LangGraph Platform by following the platform's deploy
workflow — the manifest is already compatible.

## Production checklist

- **Cluster tier**: M10 or higher. Lower tiers cannot host Vector Search
  dedicated nodes or Atlas Stream Processing.
- **Indexes**: run `ensure_indexes()` once from a bootstrap job bound to the
  `agentic_ai_admin` Atlas role, then rotate the admin credential.
- **RBAC**: follow [operators/rbac-example.md](operators/rbac-example.md) —
  separate credentials for app runtime, data agent, ingestion, and DDL.
- **IP access list**: restrict to runtime VPC CIDRs and CI egress. No laptops.
- **Secrets**: keep `.env` out of images. Provide via AWS Secrets Manager,
  Vault, or the platform's secret store; `docker-compose` uses `env_file`
  only for local dev.
- **LLM cache**: `SEMANTIC_CACHE_THRESHOLD` defaults to 0.9. Drop it lower
  only after measuring cache-hit false-positive rates.
- **Hops**: `MAX_HOPS` defaults to 8. Instrument and alert on the
  `hop_count > MAX_HOPS` warning log — it indicates the supervisor is
  looping on user traffic.
- **Health check**: the Docker health check is a Python one-liner hitting
  `/health`. Behind a load balancer, point the LB probe at `/health` too.
- **Observability**: enable LangSmith tracing (`LANGSMITH_TRACING=true`
  plus `LANGSMITH_API_KEY`) in every non-dev environment.
- **TLS**: never set `ALLOW_INSECURE=true` outside local dev.
