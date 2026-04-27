# Developer Guide

This guide covers the local development loop: how to install, how to run
checks, and which quality gates CI enforces.

## Setup

```bash
uv sync --extra dev
cp .env.example .env   # fill in MONGODB_URI, VOYAGE_API_KEY, AWS creds
```

`uv` resolves from `uv.lock`. Do not edit dependencies directly in
`pyproject.toml`; use `uv add`/`uv remove` and commit the lockfile.

## Layout

```
src/agentic_ai/
├── agents/          # supervisor + four specialists
├── domain/          # industry-specific prompts and seed fixtures (swappable)
│   ├── prompts.py
│   └── seeds/
├── ingestion/       # seed loader, change-stream worker, ASP helpers
├── persistence/     # MongoDB surfaces (saver, store, cache, indexes, vector store, graph store)
├── server/          # FastAPI app
├── tools/           # LangChain tools (KB search, KG search, DB toolkit)
├── cli.py
├── config.py
├── evals.py
├── graph.py         # build_graph()
└── models.py        # get_llm / get_embeddings / get_reranker

tests/
├── unit/            # hermetic; pytest fixtures pin env
└── integration/     # gated on ATLAS_URI

streaming/           # Kafka + producer + ASP pipeline
docs/                # this directory (includes operators/ runbooks)
```

## Everyday commands

```bash
uv run pytest                                  # unit suite (hermetic)
uv run ruff check src tests streaming/producer.py
uv run mypy --strict src
uv run agentic-ai chat --once "hi" --user me   # smoke-test the graph
uv run agentic-ai serve --port 8000 --reload   # FastAPI with hot reload
uv run langgraph dev                           # LangGraph Studio
```

Run all three gates together:

```bash
uv run ruff check src tests streaming/producer.py && \
uv run mypy --strict src && \
uv run pytest
```

## Quality gates

These are hard gates in CI (and mirrored as unit tests so pytest alone fails
when they trip):

| Gate | How it's enforced |
|---|---|
| `ruff check` clean | `test_TC_08_040_ruff_clean` shells out and asserts exit 0 |
| `mypy --strict src` clean | `test_TC_08_060_mypy_strict_clean` shells out and asserts exit 0 |
| Domain isolation | `test_TC_08_050_domain_isolated` greps core modules for forbidden terms |
| No core → pack seeds imports | `test_TC_08_051_core_does_not_read_pack_seeds_directly` |
| Every shipped pack is complete | `test_TC_E_041_pack_has_required_files` |
| allow_list equals seeds filenames | `test_TC_E_042_pack_allow_list_matches_seeds` |
| Reference pack preserves legacy prompts | `test_TC_REG_005_reference_pack_mirrors_legacy_prompts` |

Lint config lives in `pyproject.toml`:

```toml
[tool.ruff]
line-length = 100
target-version = "py311"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "UP", "B", "SIM", "RUF"]
ignore = ["E501"]
```

Mypy runs under the pydantic plugin with strict mode. One override disables
`no-untyped-call` on `evals.py` because the LangSmith SDK decorator signatures
are untyped.

## Adding a new specialist

1. Define the node under `src/agentic_ai/agents/<name>_agent.py`. It must
   accept an `AgentState` (plus optional injected args like `store`) and
   return a dict patch.
2. Add the destination literal to `agents/state.py:Destination`.
3. Register the node and its return edge in `graph.py:build_graph` (and also
   `build_graph_uncheckpointed` for tests).
4. Add a branch in `agents/supervisor.py:RouteDecision` routing and in the
   conditional-edge map.
5. Update `SUPERVISOR_PROMPT` in every `domains/<pack>/prompts.py` so the LLM
   knows the new option exists across all shipped packs.
6. Add unit tests in `tests/unit/test_agents.py` and integration tests if the
   agent has real side effects.

## Adding a new MongoDB surface

1. Add a builder function in `src/agentic_ai/persistence/<name>.py`
   (pattern: `build_<name>() -> <SomeConcreteClass>`).
2. If it needs an Atlas index, add the DDL to
   `persistence/indexes.py:ensure_indexes` using `_safe_create_search_index`
   for Vector/Search indexes or `create_index` with `contextlib.suppress` for
   standard indexes.
3. Add a collection name to `Settings` (`config.py`) if configurable.
4. Write a unit test that mocks `get_db`/`get_client` and verifies the builder
   passes the right kwargs.

## Adding a new tool

1. Put the tool in `src/agentic_ai/tools/<name>.py`.
2. Decorate the function with `@langchain_core.tools.tool`.
3. Use `@lru_cache(maxsize=1)` around the backing client if it is expensive to
   construct.
4. Bind it into the appropriate agent's `create_react_agent(tools=[...])` call.
5. Write unit tests that patch the backing store and assert on shape and
   error handling.

## Switching the LLM provider

`get_llm()` delegates to `init_chat_model(model_provider=s.llm_provider, ...)`.
To switch to OpenAI:

```bash
LLM_PROVIDER=openai
LLM_MODEL=gpt-4.1-mini
OPENAI_API_KEY=sk-...
```

Agent/tool code does not need to change. For Bedrock, `region_name` is
automatically passed from `AWS_DEFAULT_REGION`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `ValueError: MONGODB_URI must enforce TLS` | URI is plain `mongodb://` without `tls=true`; use `mongodb+srv://` or set `ALLOW_INSECURE=true` |
| `OperationFailure: ... index ... exists` | Benign on re-runs; `_safe_create_search_index` swallows codes 68/86 |
| Supervisor routes everything to `reasoning` | LLM failed the structured-output classification; check logs for `supervisor classification failed` and your model's JSON-output support |
| `max hops exceeded` warning | Supervisor is looping; reproduce with `MAX_HOPS=2` to capture the shortest trace |
| Integration test stuck on `change stream` | ASP tumbling window is 10 s; the test includes its own watchdogs, but first boot of the processor can take >90 s |
| Data tool returns `QUERY REFUSED` | Inspect the pipeline against `database_toolkit.enforce_safety`'s four rules |

## Pull-request expectations

- `ruff check` and `mypy --strict` must pass.
- `uv run pytest` must pass. New features add tests; new agent/tool modules
  add both unit and integration coverage.
- Domain content stays in `domain/`. Quality gates fail PRs that leak
  industry-specific strings into core modules.
- `uv.lock` must be checked in whenever `pyproject.toml` changes.
