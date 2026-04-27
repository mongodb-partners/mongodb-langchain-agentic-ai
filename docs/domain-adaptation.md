# Domain Adaptation

The reference is industry-agnostic by construction. To retarget it — telecom,
financial services, healthcare, internal IT support, anything — you edit
exactly one directory: `src/agentic_ai/domain/`.

## What belongs in `domain/`

```
src/agentic_ai/domain/
├── prompts.py
└── seeds/
    ├── knowledge_base.json
    ├── knowledge_graph.json
    └── operational/
        ├── customers.json
        ├── orders.json
        └── products.json
```

| File | Contract |
|---|---|
| `prompts.py` | Five string constants: `SUPERVISOR_PROMPT`, `REASONING_PROMPT`, `DATA_PROMPT`, `SEARCH_PROMPT`, `WRITING_PROMPT`. The supervisor prompt must enumerate the same five destinations the graph declares (`reasoning`, `data`, `search`, `writing`, `finish`). |
| `seeds/knowledge_base.json` | JSON array. Each item: `{"text": "...", "metadata": {...}}`. Written to `knowledge_base` via `MongoDBAtlasVectorSearch.add_texts`. |
| `seeds/knowledge_graph.json` | JSON array. Each item: `{"text": "...", "metadata": {...}}`. Passed to `MongoDBGraphStore.add_documents` which extracts triples via the LLM. |
| `seeds/operational/<name>.json` | JSON array of documents. Bulk-inserted into the collection named `<name>` (file stem → collection name). |

The allow list for the data agent
(`tools/database_toolkit.py:DEFAULT_ALLOW_LIST`) is
`{"orders", "customers", "products", "tickets", "faqs", "operational_data"}`.
If you add operational files with different stems, also update the allow list
or the data agent will refuse queries against them.

## What must not leak into core

Core modules are everything outside `src/agentic_ai/domain/`:
`persistence/`, `tools/`, `agents/`, `graph.py`, `server/`, `cli.py`,
`ingestion/`, `evals.py`, `config.py`, `models.py`. These may not:

- import from `agentic_ai.domain.seeds` (ingestion is the only permitted reader)
- reference industry-specific vocabulary in strings or identifiers
- hard-code collection names that correspond to a specific industry schema

Three quality gates enforce this:

- `test_TC_08_050_domain_isolated` greps core `.py` files for `telco`, `gep`,
  `finance`, `healthcare`, `PHI` (case-insensitive)
- `test_TC_08_051_core_does_not_read_domain_seeds_directly` forbids the
  string `domain/seeds` or `domain.seeds` in `persistence/`, `tools/`,
  `agents/`, and `server/`
- `test_TC_08_052_domain_swap_only_touches_one_directory` asserts
  `domain/prompts.py` exists and `domain/seeds/` is a directory

If you add a new forbidden term to catch (e.g. your own product name), extend
the regex list in `test_TC_08_050`.

## Retargeting recipe

1. **Rewrite the prompts.** Keep the destination names and the JSON-only
   output format of the supervisor prompt. Change the voice, examples, and
   domain references.

   Example: for an IT support reference, the supervisor prompt might describe
   `"data"` as "questions about incidents, change requests, and asset
   inventory", and `"search"` as "questions answered by runbooks or
   architecture docs".

2. **Replace the knowledge base seeds.** Use whatever documents the domain
   needs — product manuals, runbooks, regulation summaries, onboarding FAQs.
   Keep the `{"text": ..., "metadata": ...}` shape.

   Metadata is filterable on the `metadata.source` field via the
   `knowledge_base_search(source="...")` argument. Choose a stable vocabulary
   for `source` (`"runbook"`, `"policy"`, `"product-manual"`) so callers can
   narrow retrieval predictably.

3. **Rewrite the knowledge graph seeds.** Each item is a paragraph of
   entity-relation prose. Good seeds state relationships explicitly:

   ```json
   {"text": "The mobile app authenticates against the Identity Service, which
    caches session tokens in Redis and delegates MFA challenges to Auth0."}
   ```

   The LLM-backed entity extractor will produce triples from this prose;
   vague or implicit text produces weak graphs.

4. **Replace the operational seeds.** Add `seeds/operational/<name>.json`
   for each collection you want the data agent to see. Update
   `DEFAULT_ALLOW_LIST` in `tools/database_toolkit.py` if your collection
   names differ from the defaults.

5. **Run the seed loader.**

   ```bash
   uv run agentic-ai seed
   ```

6. **Validate.**

   ```bash
   uv run ruff check src tests streaming/producer.py
   uv run mypy --strict src
   uv run pytest                     # unit suite must pass
   ```

   Domain-isolation tests should still pass — if they fail, core code has
   leaked into the change.

## Advanced: customising the data-agent allow list

The allow list is a module-level constant in
`tools/database_toolkit.py:DEFAULT_ALLOW_LIST`. It is not currently exposed
through `Settings`. To tighten or widen it per-deployment:

- **Tighten**: create a subclass of `_SafeToolWrapper` with a smaller
  `allow_list` and replace the list comprehension in `get_data_tools`.
- **Widen**: edit the constant and add tests covering the new collections.

Both paths should be accompanied by updates to the Atlas `agentic_ai_dataagent`
role in [operators/rbac-example.md](operators/rbac-example.md) so the database
layer enforces the same allow list as the application.

## Advanced: changing the number of specialists

Adding or removing a specialist involves four coordinated edits:

1. The graph topology in `graph.py` (node registration + conditional edges)
2. The destination literal in `agents/state.py`
3. The supervisor's `RouteDecision` and prompt
4. A new `agents/<name>_agent.py` module

See [developer-guide.md](developer-guide.md#adding-a-new-specialist) for the
full checklist.
