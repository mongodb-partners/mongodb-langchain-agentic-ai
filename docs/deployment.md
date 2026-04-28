# Deployment

The reference ships a single deploy script (`scripts/deploy.sh`) that covers
Docker Compose, multi-domain, and Kanopy deployments. A separate Drone CI
pipeline automates Kanopy builds and rollouts on every push to `main`.

## Quick start

```bash
# Single domain (Docker Compose)
scripts/deploy.sh healthcare

# All five domains at once
scripts/deploy.sh --all

# Deploy to Kanopy staging (git push + Drone CI)
scripts/deploy.sh --kanopy

# Tear down
scripts/deploy.sh --down
```

Every mode performs preflight checks (`.env` exists, required keys are set,
Docker is available), builds fresh images, waits for a passing health check,
creates Atlas indexes, and seeds the knowledge base, knowledge graph, and
operational data. If anything fails mid-flight, the script tears down the
stack and prints a troubleshooting guide.

## Prerequisites

- Docker with Compose v2 (`docker compose` or `docker-compose`)
- A `.env` file with at minimum `MONGODB_URI` and `VOYAGE_API_KEY`
  (copy from `.env.example`)
- For Kanopy: `git`, `gh` CLI, and `kubectl` with a valid staging kubeconfig

## Deploy modes

### Single domain (Docker)

```bash
scripts/deploy.sh healthcare
```

This runs the full sequence:

1. **Preflight** - validates `.env`, Docker, curl
2. **Build** - `docker compose build` (skip with `NO_BUILD=1`)
3. **Start** - `docker compose up -d` with `DOMAIN=healthcare` and
   `MONGODB_DB=agentic_ai_healthcare`
4. **Health gate** - polls `GET /health` every 2 s (180 s timeout)
5. **Seed** - `agentic-ai seed` inside the container (creates Atlas indexes
   then loads KB, KG, and operational data)
6. **Summary** - prints the backend, frontend, and chat API URLs

If the health check or seed fails, the stack is torn down automatically.

### All domains (Docker)

```bash
scripts/deploy.sh --all
```

Same sequence, but:

- The backend starts in multi-domain mode (no pinned `DOMAIN`; the web UI
  picks the active pack via the `X-Domain` header)
- Seeding uses `agentic-ai seed --all`, which iterates every pack under
  `domains/`, creates indexes in each per-domain database
  (`agentic_ai_finance`, `agentic_ai_healthcare`, ...), and loads all seeds
- The frontend sidebar lets users switch between domains

### Kanopy (MongoDB internal)

```bash
# Build + deploy (triggers Drone CI)
scripts/deploy.sh --kanopy

# Build + deploy + seed a specific domain
scripts/deploy.sh --kanopy healthcare
```

The Kanopy path:

1. Verifies you are on `main` with no uncommitted changes
2. `git push origin main` - triggers the Drone pipeline
3. Monitors GitHub Actions CI until it passes (or fails)
4. Prints the staging URLs and a `kubectl exec` command to seed

The Drone pipeline (`.drone.yml`) runs four steps:

| Step | What it does |
|------|-------------|
| `publish-backend` | Kaniko ECR build of `Dockerfile` |
| `publish-frontend` | Kaniko ECR build of `frontend/Dockerfile.k8s` |
| `deploy-backend-staging` | Helm upgrade `langchain-agentic-ai-backend` |
| `deploy-frontend-staging` | Helm upgrade `langchain-agentic-ai-frontend` |

Images are tagged `git-<sha>` and `latest`. The Helm chart is
`mongodb/web-app` v4.25.0.

**Seeding on Kanopy** (one-time, after first deploy):

```bash
kubectl exec -n maap deploy/langchain-agentic-ai-backend-web-app -- \
  agentic-ai seed --all
```

The backend's `agentic-ai serve` startup already calls
`ensure_all_domain_indexes()`, so indexes exist before the first `/chat`
request. Seeding adds the knowledge base documents and operational data.

### Utility commands

```bash
# Show running Docker + Kanopy services
scripts/deploy.sh --status

# Tear down the Docker Compose stack
scripts/deploy.sh --down
```

## Environment overrides

| Variable | Default | Purpose |
|----------|---------|---------|
| `COMPOSE` | `docker compose` | Override the compose CLI binary |
| `AGENTIC_AI_PORT` | `8011` | Host port for backend (maps to container 8000) |
| `FRONTEND_PORT` | `3000` | Host port for frontend |
| `HEALTH_URL` | `http://localhost:${AGENTIC_AI_PORT}/health` | Health probe target |
| `TIMEOUT` | `180` | Seconds to wait for health check |
| `MONGODB_DB_PREFIX` | `agentic_ai` | DB-name prefix; final DB = `<prefix>_<domain>` |
| `NO_BUILD` | `0` | Set to `1` to skip `docker compose build` |
| `NO_SEED` | `0` | Set to `1` to skip seeding |
| `NO_FRONTEND` | `0` | Set to `1` to start backend only |

## How indexes and seeding work

The system is designed so deployers never need to manually create indexes:

1. **Server startup** (`agentic-ai serve`) calls `ensure_all_domain_indexes()`,
   which iterates every domain pack and creates Atlas Vector Search, `$search`,
   and TTL indexes in each per-domain database. This is idempotent.

2. **`agentic-ai seed`** (single domain) calls `ensure_indexes()` for the
   active domain's DB before loading seeds.

3. **`agentic-ai seed --all`** iterates every domain pack and does
   `ensure_indexes(db_name=...)` + seed for each.

The three seeders per domain:

| Seeder | Source file | Target collection |
|--------|------------|-------------------|
| Knowledge base | `seeds/knowledge_base.json` | `knowledge_base` (vector-embedded) |
| Knowledge graph | `seeds/knowledge_graph.json` | Graph store (entity triples) |
| Operational data | `seeds/operational/*.json` | One collection per JSON file name |

## Docker image

The Dockerfile is a two-stage build:

| Stage | Base image | Purpose |
|-------|-----------|---------|
| `build` | `ghcr.io/astral-sh/uv:python3.11-bookworm-slim` | Hydrate venv from `uv.lock` (no dev deps) |
| `runtime` | `python:3.11-slim-bookworm` | Non-root UID 1000, venv copy, port 8000 |

```bash
# Manual build
docker build -t agentic_ai:local .

# Manual run (single domain)
docker run --rm -p 8011:8000 --env-file .env \
  -e DOMAIN=healthcare \
  -v "$PWD/domains:/app/domains:ro" \
  agentic_ai:local

# Seed inside a running container
docker exec agentic_ai agentic-ai seed --all
```

## Docker Compose

`docker-compose.yml` defines two services:

| Service | Host port | Purpose |
|---------|----------|---------|
| `agentic_ai` | `${AGENTIC_AI_PORT:-8011}` -> 8000 | FastAPI + SSE backend |
| `frontend` | `${FRONTEND_PORT:-3000}` -> 3000 | nginx React/Vite SPA; proxies `/api/*` |

`./domains` is bind-mounted so pack changes take effect on restart (no
rebuild). The frontend waits for the backend health gate via
`depends_on: condition: service_healthy`.

## Multi-domain architecture

A single backend serves every installed pack concurrently:

- The web UI sends an `X-Domain` HTTP header with each request
- The backend resolves the pack and routes to a per-domain database
  (`agentic_ai_finance`, `agentic_ai_healthcare`, etc.)
- Checkpoint state, chat history, and long-term memory are scoped per
  domain so they never bleed across packs
- `GET /domains` returns the list of available packs for the UI sidebar

## Kanopy environment files

| File | Service | Notable settings |
|------|---------|-----------------|
| `environments/backend.yaml` | Backend | Secrets from K8s secret `langchain-agentic-ai-secrets`; LLM = `global.anthropic.claude-sonnet-4-6`; Voyage = `voyage-4` / `voyage-4-lite` |
| `environments/frontend.yaml` | Frontend | Minimal (static files only) |

## Streaming stack

A separate compose file at `streaming/docker-compose.yml` brings up Kafka,
Zookeeper, and the synthetic event producer for the Atlas Stream Processing
demo. See [streaming.md](streaming.md).

```bash
cd streaming && docker compose up -d
```

## LangGraph Studio

```bash
uv run langgraph dev
```

Opens the LangGraph playground for stepping through the graph and inspecting
state at each super-step.

## Production checklist

- **Cluster tier**: M10 or higher (Vector Search + Stream Processing)
- **Indexes**: handled automatically by `agentic-ai serve` and
  `agentic-ai seed` -- no manual `ensure_indexes()` call needed
- **RBAC**: see [operators/rbac-example.md](operators/rbac-example.md)
- **IP access list**: restrict to runtime VPC CIDRs and CI egress
- **Secrets**: provide via AWS Secrets Manager, Vault, or K8s secrets;
  `docker-compose` uses `env_file` for local dev only
- **TLS**: never set `ALLOW_INSECURE=true` outside local dev
- **Observability**: enable LangSmith tracing in every non-dev environment
- **Cache**: `SEMANTIC_CACHE_THRESHOLD` defaults to 0.9; lower after
  measuring false-positive rates
- **Hops**: `MAX_HOPS` defaults to 8; alert on the `hop_count > MAX_HOPS`
  warning log

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Health check times out | Container can't reach Atlas | Check `MONGODB_URI` in `.env`; verify network/VPN |
| Seed fails with "permission denied" | Atlas user lacks write permissions | Use an admin role for initial seed; see [rbac-example.md](operators/rbac-example.md) |
| Empty search results after deploy | Indexes not created or data not seeded | Run `agentic-ai seed --all` inside the container |
| `QUERY REFUSED: disallowed collection ''` | Stale backend image without collection-parsing fix | Rebuild: `NO_BUILD=0 scripts/deploy.sh --all` |
| SSE stream shows internal reasoning | Stale backend image without SSE filter fix | Rebuild and redeploy |
| Kanopy deploy doesn't trigger | Not on `main` branch or push failed | Check `git log --oneline -1` matches remote |
| `kubectl exec` fails with Unauthorized | OIDC token expired | Run `kubectl oidc-login` or re-auth via browser |
