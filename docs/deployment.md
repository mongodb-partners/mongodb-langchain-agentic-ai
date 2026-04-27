# Deployment

The reference ships three deployment surfaces: a `scripts/demo.sh <domain>`
one-command launcher, a production-ready Docker image for the FastAPI app,
and a `docker-compose` harness for the streaming demo. This guide covers all
three, plus the one-shot Atlas bootstrap.

## Single-command demo

```bash
scripts/demo.sh healthcare   # or: reference | finance | telco | retail | <your-pack>
```

`scripts/demo.sh` wraps the full deploy sequence:

1. Validate the `<domain>` argument (rejects path separators / `..`, confirms
   the pack exists under `domains/`).
2. Export `DOMAIN=<domain>` and `MONGODB_DB=${MONGODB_DB_PREFIX:-agentic_ai}_<domain>`
   so each pack maps to an isolated database.
3. `docker compose up -d` (the compose file bind-mounts `./domains` into the
   container, so no rebuild is needed when switching packs).
4. Poll `GET /health` every 2 s until it returns 200 (120 s timeout).
5. `docker compose exec agentic_ai agentic-ai seed` - loads the pack's
   knowledge base, knowledge graph, and operational seeds into the isolated DB.
6. Print the base URL for `/chat`.

Env overrides:

| Variable | Default | Purpose |
|---|---|---|
| `COMPOSE` | `docker compose` | Override the compose CLI |
| `HEALTH_URL` | `http://localhost:${AGENTIC_AI_PORT:-8011}/health` | Health probe target |
| `TIMEOUT` | `120` | Seconds to wait for health |
| `MONGODB_DB_PREFIX` | `agentic_ai` | DB prefix; final DB = `<prefix>_<domain>` |
| `AGENTIC_AI_PORT` | `8011` | Host port mapped to container 8000 |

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
- Default command: `agentic-ai serve --host 0.0.0.0 --port 8000`.
- `COPY domains ./domains` bakes a baseline of every shipped pack; `ENV DOMAINS_ROOT=/app/domains` tells the loader where to look. The compose file overlays this with a bind mount so operators can edit packs without rebuilding.

### Build

```bash
docker build -t agentic_ai:local .
```

### Run

```bash
docker run --rm -p 8011:8000 \
  --env-file .env \
  -e DOMAIN=healthcare \
  -v "$PWD/domains:/app/domains:ro" \
  agentic_ai:local
```

### Override the command

Run the seed loader for the active pack:

```bash
docker run --rm --env-file .env -e DOMAIN=healthcare \
  -v "$PWD/domains:/app/domains:ro" \
  agentic_ai:local agentic-ai seed
```

Run the streaming worker:

```bash
docker run --rm --env-file .env agentic_ai:local \
  python -m agentic_ai.ingestion.stream_worker
```

### `docker-compose` (top level)

`docker-compose.yml` at the repo root defines **two services**:

| Service | Host port | Purpose |
|---|---|---|
| `agentic_ai` | `${AGENTIC_AI_PORT:-8011}` → 8000 | FastAPI + SSE backend |
| `frontend` | `${FRONTEND_PORT:-3000}` → 3000 | nginx-served React/Vite SPA; proxies `/api/*` to the backend |

`DOMAIN` / `MONGODB_DB` / `FRONTEND_ORIGIN` are passed through from the host
and `./domains:/app/domains:ro` is bind-mounted so pack changes take effect on
container restart (no rebuild). `FRONTEND_ORIGIN` defaults to
`http://localhost:3000` and is what the backend's CORS allowlist trusts when
`ALLOW_INSECURE=false`.

```bash
# Single-backend, multi-domain web UI (default: all five packs live via
# the sidebar; backend falls back to DOMAIN when no X-Domain header arrives)
docker compose up -d
open http://localhost:3000

# Override ports if your host has conflicts
AGENTIC_AI_PORT=8015 FRONTEND_PORT=3005 docker compose up -d

# Single-domain demo (backend-only; useful for curl-driven tests)
DOMAIN=healthcare docker compose up -d agentic_ai
docker compose exec -T agentic_ai agentic-ai seed
```

The health check polls `http://127.0.0.1:8000/health` every 10 s. The
frontend container waits for the backend's health gate via
`depends_on: condition: service_healthy`. `scripts/demo.sh <domain>` wraps
the whole sequence for a single domain.

### Multi-domain deployment

A single backend can serve every installed pack concurrently — the web UI
picks the active pack via the `X-Domain` HTTP header and the backend routes
each request to a per-domain DB (`{MONGODB_DB}_{domain}`). See
[api-reference.md](api-reference.md#http-api) and
[configuration.md](configuration.md#multi-domain-runtime-db-routing).
`scripts/demo.sh <domain>` is still the quickest path for a single-pack demo
(it pre-seeds and pins `MONGODB_DB` so the server bypasses the multi-domain
resolver).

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
workflow - the manifest is already compatible.

## Production checklist

- **Cluster tier**: M10 or higher. Lower tiers cannot host Vector Search
  dedicated nodes or Atlas Stream Processing.
- **Indexes**: run `ensure_indexes()` once from a bootstrap job bound to the
  `agentic_ai_admin` Atlas role, then rotate the admin credential.
- **RBAC**: follow [operators/rbac-example.md](operators/rbac-example.md) -
  separate credentials for app runtime, data agent, ingestion, and DDL.
- **IP access list**: restrict to runtime VPC CIDRs and CI egress. No laptops.
- **Secrets**: keep `.env` out of images. Provide via AWS Secrets Manager,
  Vault, or the platform's secret store; `docker-compose` uses `env_file`
  only for local dev.
- **LLM cache**: `SEMANTIC_CACHE_THRESHOLD` defaults to 0.9. Drop it lower
  only after measuring cache-hit false-positive rates.
- **Hops**: `MAX_HOPS` defaults to 8. Instrument and alert on the
  `hop_count > MAX_HOPS` warning log - it indicates the supervisor is
  looping on user traffic.
- **Health check**: the Docker health check is a Python one-liner hitting
  `/health`. Behind a load balancer, point the LB probe at `/health` too.
- **Observability**: enable LangSmith tracing (`LANGSMITH_TRACING=true`
  plus `LANGSMITH_API_KEY`) in every non-dev environment.
- **TLS**: never set `ALLOW_INSECURE=true` outside local dev.
