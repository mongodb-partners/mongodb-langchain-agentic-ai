# Testing

Two-tier test suite: hermetic unit tests that run anywhere, plus an Atlas-gated
integration tier that exercises the full stack.

## Quick reference

| Tier | Command | Requires |
|---|---|---|
| Unit | `uv run pytest` | Nothing (uses `mongomock` + fakes) |
| Integration | `ATLAS_URI=... uv run pytest -m integration` | Live Atlas cluster |
| Integration (streaming) | add `ASP_URI` + Kafka | Atlas Stream Processing instance |
| Lint | `uv run ruff check src tests streaming/producer.py` | ruff |
| Type check | `uv run mypy --strict src` | mypy |

## pytest configuration

From `pyproject.toml`:

```toml
[tool.pytest.ini_options]
minversion = "8.0"
testpaths = ["tests"]
asyncio_mode = "auto"
markers = [
    "integration: requires ATLAS_URI; skipped by default",
    "slow: long-running test",
]
addopts = "-m 'not integration' --strict-markers -ra"
```

Unit and integration tiers are separated by the `integration` marker. Running
`pytest` by default excludes anything marked `integration`.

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

### Domain-isolation gates

`tests/unit/test_quality_gates.py` runs three structural tests:

- `test_TC_08_040_ruff_clean` — runs `ruff check` in-process.
- `test_TC_08_060_mypy_strict_clean` — runs `mypy --strict src`.
- `test_TC_08_050_domain_isolated` — greps core modules (`persistence/`,
  `tools/`, `agents/`, `graph.py`, `server/`, `cli.py`, `ingestion/`) for
  industry-specific terms (`telco`, `gep`, `finance`, `healthcare`, `PHI`).
  Any match fails the test.
- `test_TC_08_051_core_does_not_read_domain_seeds_directly` — no core module
  imports from `domain/seeds`.
- `test_TC_08_052_domain_swap_only_touches_one_directory` — `domain/prompts.py`
  and `domain/seeds/` exist.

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

- `test_e2e.py:test_TC_08_010_resume_from_checkpoint` — two graph invocations
  on the same `thread_id` share state. Validates `MongoDBSaver` round-trip.
- `test_e2e.py:test_TC_08_020_stream_to_search` — insert into `stream_events`,
  run the worker once, confirm the marker is searchable in `knowledge_base`
  (polls Atlas Vector Search for up to 30 s to absorb eventual consistency).
- `test_e2e.py:test_TC_08_030_langsmith_trace_emitted` — skipped unless
  `LANGSMITH_API_KEY` is set; asserts at least one run lands in the project.
- `test_graph_rag.py:test_TC_09_010_graph_rag_end_to_end` — seeds the KG,
  asks a question that depends on entity relationships, asserts
  `knowledge_graph_search` was invoked and the final answer cites a seeded
  entity.
- `test_stream_processing.py:test_TC_09_020_kafka_to_kb_via_asp` — registers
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

## Coverage scope

The suite deliberately does not mock Atlas for integration tests. The entire
argument for this stack is that the MongoDB surfaces are managed — integration
tests that run against mocks prove nothing about production behaviour.
`mongomock` appears only in unit fixtures where it replaces a collection
behind a tool, never behind `MongoDBSaver` or `MongoDBAtlasVectorSearch`.
