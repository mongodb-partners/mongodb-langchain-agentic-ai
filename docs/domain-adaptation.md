# Domain Adaptation

The reference is industry-agnostic by construction. Retargeting it - telecom,
financial services, healthcare, retail, or your own industry - is a
configuration flip plus an optional pack directory. No code edits in the core,
no Docker rebuild.

## Domain packs

Industry-specific content lives under `domains/<name>/`. Five packs ship with
the reference; each has its own README with an architecture diagram showing
the demo flow:

| Pack | Operational schema | README |
| --- | --- | --- |
| `reference` | orders / customers / products | [domains/reference/README.md](../domains/reference/README.md) |
| `healthcare` | patients / encounters / medications | [domains/healthcare/README.md](../domains/healthcare/README.md) |
| `finance` | accounts / transactions / customers | [domains/finance/README.md](../domains/finance/README.md) |
| `telco` | subscribers / tickets / plans | [domains/telco/README.md](../domains/telco/README.md) |
| `retail` | orders / customers / products | [domains/retail/README.md](../domains/retail/README.md) |

A pack is four files in a single directory:

```
domains/<name>/
├── pack.yaml
├── prompts.py
└── seeds/
    ├── knowledge_base.json
    ├── knowledge_graph.json
    └── operational/
        └── <collection>.json ...
```

| File | Contract |
|---|---|
| `pack.yaml` | Pack metadata. Required keys: `name` (string, matches the directory), `description` (string), `allow_list` (YAML list of operational collection names the data agent is permitted to query). |
| `prompts.py` | Five module-level string constants: `SUPERVISOR_PROMPT`, `REASONING_PROMPT`, `DATA_PROMPT`, `SEARCH_PROMPT`, `WRITING_PROMPT`. The supervisor prompt must enumerate the same five destinations the graph declares (`reasoning`, `data`, `search`, `writing`, `finish`). |
| `seeds/knowledge_base.json` | JSON array. Each item `{"text": "...", "metadata": {...}}`. Written to `knowledge_base` via `MongoDBAtlasVectorSearch.add_texts`. |
| `seeds/knowledge_graph.json` | JSON array. Each item `{"text": "...", "metadata": {...}}`. Passed to `MongoDBGraphStore.add_documents`, which extracts triples via the LLM. |
| `seeds/operational/<name>.json` | JSON array of documents. Bulk-inserted into the collection named `<name>` (file stem → collection name). **Every file stem here must appear in `pack.yaml:allow_list`.** |

## Selecting a pack

Set the `DOMAIN` environment variable to the pack directory name:

```bash
DOMAIN=healthcare uv run agentic-ai seed
DOMAIN=healthcare uv run agentic-ai serve --port 8000
```

Or in `docker-compose.yml` (already wired):

```bash
DOMAIN=healthcare docker compose up -d
```

`DOMAIN` defaults to `reference` when unset. Packs are resolved at runtime by
`src/agentic_ai/domain_pack.py:get_active_pack()`; missing files or keys raise
`DomainPackError` at startup with a message naming what is missing.

`DOMAINS_ROOT` overrides where the loader looks (default: `<repo>/domains/`;
the container sets it to `/app/domains`). The `docker-compose.yml` bind-mounts
the host `domains/` directory, so editing or adding a pack does not require a
rebuild - just restart the container.

## Path-traversal safety

`Settings` validates `DOMAIN` as a simple identifier: values containing `/`,
`\`, or `..` are rejected at startup. `scripts/deploy.sh` applies the same check
before invoking compose.

## Retargeting recipe

1. **Copy a starter pack** closest to your domain:

   ```bash
   cp -r domains/retail domains/my_industry
   ```

2. **Edit `pack.yaml`:**

   ```yaml
   name: my_industry
   description: >
     One-line description of the industry and who the assistant serves.
   allow_list:
     - my_collection_a
     - my_collection_b
   ```

3. **Rewrite the prompts.** Keep the destination names
   (`reasoning` / `data` / `search` / `writing` / `finish`) and the JSON-only
   output format of the supervisor prompt. Change the voice, examples, hard
   rules (PHI masking for healthcare, regulatory citations for finance, etc.),
   and the schema sketch that `DATA_PROMPT` shows the data agent.

4. **Replace the knowledge base seeds** with whatever documents your domain
   needs - product manuals, runbooks, regulation summaries. Keep the
   `{"text": ..., "metadata": ...}` shape. Choose a stable vocabulary for
   `metadata.source` (`"runbook"`, `"policy"`, `"monograph"`) so callers can
   narrow retrieval predictably via the `knowledge_base_search(source=...)`
   argument.

5. **Rewrite the knowledge graph seeds.** Each item is a paragraph of
   entity-relation prose. Good seeds state relationships explicitly:

   ```json
   {"text": "The mobile app authenticates against the Identity Service, which caches session tokens in Redis and delegates MFA challenges to Auth0.",
    "metadata": {"source": "kg/identity"}}
   ```

6. **Replace the operational seeds.** Add `seeds/operational/<name>.json` for
   each collection you want the data agent to see. The file stem becomes the
   collection name **and must appear in `pack.yaml:allow_list`** or the data
   agent will refuse queries against it.

7. **Run the seed loader for your pack:**

   ```bash
   DOMAIN=my_industry uv run agentic-ai seed
   ```

   The loader isolates you to `agentic_ai_my_industry` when called via
   `scripts/deploy.sh my_industry`, or to whatever `MONGODB_DB` resolves to in
   your shell otherwise.

8. **Validate:**

   ```bash
   uv run ruff check src tests streaming/producer.py
   uv run mypy --strict src
   uv run pytest                              # unit suite with DOMAIN defaulting to reference
   DOMAIN=my_industry uv run pytest           # unit suite with your pack active
   ```

   The structural tests in `tests/unit/test_quality_gates.py` pick up any new
   pack automatically - they parametrize over every directory under
   `domains/`.

## What must not leak into core

Core modules are everything under `src/agentic_ai/` except the
`domain_pack.py` loader: `persistence/`, `tools/`, `agents/`, `graph.py`,
`server/`, `cli.py`, `ingestion/`, `evals.py`, `config.py`, `models.py`.
These may not:

- read from `domains/` directly (the ingestion layer is the only permitted reader, via the loader)
- reference industry-specific vocabulary in strings or identifiers
- hard-code collection names that correspond to a specific industry schema

Quality gates that enforce this:

- `test_TC_08_050_domain_isolated` - greps core `.py` files for `telco`, `gep`,
  `finance`, `healthcare`, `PHI` (case-insensitive).
- `test_TC_08_051_core_does_not_read_pack_seeds_directly` - forbids strings
  like `domain/seeds`, `domain.seeds`, `domains/`, or `domains"` in
  `persistence/`, `tools/`, `agents/`, and `server/`.
- `test_TC_E_040_five_packs_shipped` - asserts the five named packs are
  present.
- `test_TC_E_041_pack_has_required_files` - every shipped pack has
  `pack.yaml`, `prompts.py`, `seeds/knowledge_base.json`,
  `seeds/knowledge_graph.json`, and at least one operational seed file.
- `test_TC_E_042_pack_allow_list_matches_seeds` - the `allow_list` in
  `pack.yaml` equals the set of filename stems in `seeds/operational/`.
- `test_TC_E_043_pack_prompts_reference_domain_vocab` - each pack's prompts
  mention the pack's own domain vocabulary.

If you add a new forbidden term to catch (e.g. your own product name), extend
the regex list in `test_TC_08_050`.

## Deploying a different pack

The docker-compose file reads `DOMAIN` from the environment:

```yaml
environment:
  DOMAIN: ${DOMAIN:-reference}
  MONGODB_DB: ${MONGODB_DB:-agentic_ai}
volumes:
  - ./domains:/app/domains:ro
```

Swap packs by re-starting with a different env:

```bash
docker compose down
DOMAIN=finance MONGODB_DB=agentic_ai_finance docker compose up -d
docker compose exec -T agentic_ai agentic-ai seed
```

`scripts/deploy.sh <domain>` wraps this sequence: it validates the pack exists,
sets `MONGODB_DB=agentic_ai_<domain>` for isolation, brings up compose, waits
for `/health`, and runs the seed command.

## Advanced: customising an existing pack's allow list

Edit `domains/<pack>/pack.yaml:allow_list`. Make sure every operational seed
file stem is listed, and every listed collection has a seed file (a
parametrized unit test enforces this).

Tighten by dropping entries. Widen by adding operational seeds and listing the
new stems. Both paths should be accompanied by updates to the Atlas
`agentic_ai_dataagent` role in [operators/rbac-example.md](operators/rbac-example.md)
so the database layer enforces the same allow list as the application.

## Advanced: changing the number of specialists

Adding or removing a specialist involves four coordinated edits to core code
(not domain packs):

1. The graph topology in `graph.py` (node registration + conditional edges)
2. The destination literal in `agents/state.py`
3. The supervisor's `RouteDecision` and prompt
4. A new `agents/<name>_agent.py` module

See [developer-guide.md](developer-guide.md#adding-a-new-specialist) for the
full checklist. Every pack's `prompts.py` will need an updated supervisor
prompt to include the new destination.
