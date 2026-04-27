# Testing

Three-tier test suite: hermetic unit tests that run anywhere, an Atlas-gated
integration tier that exercises the full stack, and a compose-orchestrated
functional tier that smoke-tests the HTTP surface end-to-end.

## Quick reference

| Tier | Command | Requires |
|---|---|---|
| Unit | `uv run pytest` | Nothing (uses `mongomock` + fakes) |
| Integration | `ATLAS_URI=... uv run pytest -m integration` | Live Atlas cluster |
| Integration (streaming) | add `ASP_URI` + Kafka | Atlas Stream Processing instance |
| Functional | `ATLAS_URI=... uv run pytest -m functional` | Live Atlas cluster + `docker compose` on PATH |
| Lint | `uv run ruff check src tests streaming/producer.py` | ruff |
| Type check | `uv run mypy --strict src` | mypy |

### Per-domain runs

The integration and functional tiers parametrize over domain packs. Pass
`--domain=<pack>` (repeatable) to restrict the run, or omit it to sweep all
five shipped packs:

```bash
# One pack
ATLAS_URI=... uv run pytest -m integration --domain=healthcare
ATLAS_URI=... uv run pytest -m functional  --domain=healthcare

# All five
ATLAS_URI=... uv run pytest -m integration
ATLAS_URI=... uv run pytest -m functional
```

Each run isolates writes to `agentic_ai_<pack>` on the cluster. Override the
database prefix with `MONGODB_DB_PREFIX=my_sandbox` if the default collides
with other workloads.

## pytest configuration

From `pyproject.toml`:

```toml
[tool.pytest.ini_options]
minversion = "8.0"
testpaths = ["tests"]
asyncio_mode = "auto"
markers = [
    "integration: requires ATLAS_URI; skipped by default",
    "functional: full-stack compose smoke; requires docker + ATLAS_URI; skipped by default",
    "slow: long-running test",
]
addopts = "-m 'not integration and not functional' --strict-markers -ra"
```

Tiers are separated by marker. Running `pytest` by default excludes anything
marked `integration` or `functional`.

## Unit tier

Location: `tests/unit/`.

Fixtures and conventions:

- **Hermetic env**: `tests/unit/conftest.py` installs an autouse fixture that
  pins `MONGODB_URI`, `VOYAGE_API_KEY`, and every other variable the code
  reads. Unit tests run even with no `.env` present.
- **`mongomock_client`**: in-memory MongoDB from `mongomock`.
- **`fake_embedder`**: deterministic embeddings derived from a text hash.
- **`fake_llm`**: `unittest.mock.MagicMock` returning a configurable `AIMessage`.
- **`clear_config_cache`**: clears the `lru_cache` on `Settings` and model
  factories so env-variable changes take effect within a test.

Each test ID follows the `test_TC_<subphase>_<slot>_<slug>` pattern used by
the internal spec. The codebase is otherwise conventional pytest.

### Domain-pack quality gates

`tests/unit/test_quality_gates.py` runs structural tests over the pack layout:

- `test_TC_08_040_ruff_clean` - runs `ruff check` in-process.
- `test_TC_08_060_mypy_strict_clean` - runs `mypy --strict src`.
- `test_TC_08_050_domain_isolated` - greps core modules (`src/agentic_ai/`
  excluding the `domain_pack.py` loader) for industry-specific terms (`telco`,
  `gep`, `finance`, `healthcare`, `PHI`). Any match fails.
- `test_TC_08_051_core_does_not_read_pack_seeds_directly` - core modules
  under `persistence/`, `tools/`, `agents/`, `server/` must not contain the
  strings `domain/seeds`, `domain.seeds`, `domains/`, or `domains"`.
- `test_TC_E_040_five_packs_shipped` - the five named packs are present under
  `domains/`.
- `test_TC_E_041_pack_has_required_files` - every shipped pack has
  `pack.yaml`, `prompts.py`, `seeds/knowledge_base.json`,
  `seeds/knowledge_graph.json`, and at least one operational seed file.
- `test_TC_E_042_pack_allow_list_matches_seeds` - `pack.yaml:allow_list`
  equals the set of filename stems in `seeds/operational/`.
- `test_TC_E_043_pack_prompts_reference_domain_vocab` - each pack's prompts
  mention that pack's domain vocabulary.
- `test_TC_REG_005_reference_pack_mirrors_legacy_prompts` - the `reference`
  pack preserves the prompts' load-bearing phrasing so `DOMAIN=reference` is
  byte-equivalent to the pre-refactor default.

Together these enforce the domain swap boundary documented in
[domain-adaptation.md](domain-adaptation.md).

## Integration tier

Location: `tests/integration/`.

Gated fixtures from `tests/integration/conftest.py`:

| Fixture | Environment variable | Behaviour when unset |
|---|---|---|
| `atlas_uri` | `ATLAS_URI` | `pytest.skip` |
| `atlas_client` | depends on `atlas_uri` | inherits skip |
| `asp_uri` | `ASP_URI` | `pytest.skip` |
| `kafka_bootstrap` | `KAFKA_BOOTSTRAP_SERVERS` (default `localhost:9092`) | never skips |

### Tests

- `test_e2e.py:test_TC_08_010_resume_from_checkpoint` - two graph invocations
  on the same `thread_id` share state. Validates `MongoDBSaver` round-trip.
- `test_e2e.py:test_TC_08_020_stream_to_search` - insert into `stream_events`,
  run the worker once, confirm the marker is searchable in `knowledge_base`
  (polls Atlas Vector Search for up to 30 s to absorb eventual consistency).
- `test_e2e.py:test_TC_08_030_langsmith_trace_emitted` - skipped unless
  `LANGSMITH_API_KEY` is set; asserts at least one run lands in the project.
- `test_graph_rag.py:test_TC_09_010_graph_rag_end_to_end` - seeds the KG,
  asks a question that depends on entity relationships, asserts
  `knowledge_graph_search` was invoked and the final answer cites a seeded
  entity. Tuned to the `reference` pack.
- `test_per_domain_seed_and_search.py:test_TC_E_INT_seed_and_search` -
  parametrized over every domain pack. For each selected pack: sets
  `DOMAIN`, isolates writes to `agentic_ai_<pack>`, runs `seed_all()`,
  verifies all operational collections populated, then polls Atlas Vector
  Search for up to 60 s for a domain-anchor phrase to become retrievable.
- `test_stream_processing.py:test_TC_09_020_kafka_to_kb_via_asp` - registers
  a stream processor, produces one Kafka event, polls for the marker, tears
  down in a `finally`. Requires `ASP_URI` **and** a Kafka broker reachable
  from the test runner.

### Running integration tests

Minimum:

```bash
ATLAS_URI="mongodb+srv://..." \
VOYAGE_API_KEY="pa-..." \
uv run pytest -m integration
```

Full streaming coverage:

```bash
ATLAS_URI="mongodb+srv://..." \
ASP_URI="mongodb://..." \
KAFKA_BOOTSTRAP_SERVERS="localhost:9092" \
VOYAGE_API_KEY="pa-..." \
uv run pytest -m integration
```

Each integration test calls `ensure_indexes()` first, so you do not have to
run the DDL bootstrap separately.

## Functional tier

Location: `tests/functional/`.

The functional tier brings the full compose stack up for each requested
domain, waits for `/health` to return 200, runs `agentic-ai seed` inside the
container, drives an HTTP request against `POST /chat`, parses the SSE
stream, and tears the stack down. It is the top-of-pyramid smoke that proves
the container, the bind-mounted `domains/` directory, the seed loader, and
the FastAPI/SSE surface all work for a given pack.

Gated on the presence of a `.env` (or `ATLAS_URI`) and `docker compose` on
PATH. Tests skip when either is missing.

### Tests

- `test_chat_smoke.py:test_TC_E_050_health_endpoint_reports_domain_db` -
  the running container reports the expected per-domain `MONGODB_DB`.
- `test_chat_smoke.py:test_TC_E_052_chat_endpoint_returns_tokens` - posts a
  chat message, confirms the SSE stream emits `event: token` frames and
  terminates with a clean `event: done` frame (no error frame).

### Running the functional tier

```bash
ATLAS_URI="mongodb+srv://..." \
VOYAGE_API_KEY="pa-..." \
uv run pytest -m functional --domain=healthcare
```

The fixture pre-drops the per-domain database (`agentic_ai_<domain>`) before
seeding so runs are reproducible.

### Host port

The compose file maps container port 8000 to host port 8011 by default to
avoid collisions with the `refarch` container some operators run in parallel.
Override with `AGENTIC_AI_PORT=8020` if 8011 is busy.

## Coverage scope

The suite deliberately does not mock Atlas for integration tests. The entire
argument for this stack is that the MongoDB surfaces are managed - integration
tests that run against mocks prove nothing about production behaviour.
`mongomock` appears only in unit fixtures where it replaces a collection
behind a tool, never behind `MongoDBSaver` or `MongoDBAtlasVectorSearch`.
