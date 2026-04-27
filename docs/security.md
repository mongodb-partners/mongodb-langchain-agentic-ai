# Security Model

This document covers the security boundaries the reference implements:
transport, secret handling, the data-agent safety wrapper, user-scoped memory,
and least-privilege credentials.

## TLS enforcement

Every `MONGODB_URI` is validated by `Settings._enforce_tls`
(`src/agentic_ai/config.py:86`). The validator rejects the URI unless at least
one of:

- it starts with `mongodb+srv://`, **or**
- it contains `tls=true` or `ssl=true` (case-insensitive)

The override escape hatch is `ALLOW_INSECURE=true`. Treat it as a
developer-only flag; production deployments should never set it.

## Secret redaction

`Settings.__repr__` and `Settings.__str__` return
`<Settings db=<name> provider=<name> [redacted]>`. The `mongodb_uri`,
`data_agent_mongodb_uri`, `voyage_api_key`, and `langsmith_api_key` fields are
`SecretStr` - their values are never interpolated into the representation, so
accidental logging cannot leak them.

Connection errors in `persistence/mongo.py:get_client` re-raise with the URI
redacted: `"Failed to connect to MongoDB: <ExceptionClassName>: [URI redacted]"`.

## Data agent safety wrapper

The data agent binds tools from `MongoDBDatabaseToolkit`, but never raw. Every
tool returned by `get_data_tools()` is wrapped in `_SafeToolWrapper`
(`src/agentic_ai/tools/database_toolkit.py:108`) which runs every call through
`enforce_safety` before delegating.

### Defense layers

`enforce_safety(collection, pipeline_text, allow_list)` applies four checks in
order:

1. **Underscore-prefixed collections** are refused outright
   (`_system`, `_internal`, etc.).
2. **Allow-list**: when a non-empty allow list is supplied, the target
   collection must appear in it. The default allow list is
   `{"orders", "customers", "products", "tickets", "faqs", "operational_data"}`.
3. **Destructive stages**: pipelines matching
   `\$(out|merge|function|where|accumulator)\b` are refused. The second
   keyword regex blocks `drop`, `deleteMany`, `deleteOne`, `updateMany`,
   `updateOne`, `insertMany`, `insertOne` appearing anywhere in the JSON blob.
4. **Implicit `$limit`**: if the pipeline parses as a JSON array of stages and
   does not include `$limit`, a `{"$limit": 1000}` stage is appended.

On any refusal, the wrapped tool returns the string
`"QUERY REFUSED: <reason>"` instead of invoking the underlying toolkit tool.
The agent observes the refusal and can reroute.

### Split credentials

`DATA_AGENT_MONGODB_URI` is an optional override read by
`tools/database_toolkit.py:_database`. When set, the data agent connects with
that URI (typically bound to the `agentic_ai_dataagent` Atlas role, which is
read-only on a narrow set of collections). When unset, the shared
`MONGODB_URI` is reused - convenient for demos but not recommended in
production.

Combined with the in-process wrapper this is defense in depth: a
prompt-injection-driven destructive pipeline is blocked at the Python layer
AND would be denied at the database by the role's lack of write privileges.

## Per-user memory scoping

Every entry into the graph carries a `user_id` in both the `AgentState` and
the `RunnableConfig.configurable` dict. The writing agent uses it to build
the long-term memory namespace:

```python
build_namespace(user_id) -> ("user", user_id, "memories")
```

`MongoDBStore.search(namespace, query=...)` scopes the semantic search to that
user's entries. Users cannot read each other's memories.

The FastAPI `/chat` endpoint declares `user_id` as a required field, so the
HTTP boundary enforces the scope. Omitting it returns HTTP 422.

## LangSmith mirroring

`POST /feedback` mirrors the user score to LangSmith only when
`LANGSMITH_TRACING=true`. Mirror failures are logged and swallowed - the user
request never fails on LangSmith's behalf (`server/app.py:130`).

## Change-stream resume tokens

`stream_worker` persists resume tokens to disk (default
`~/.agentic_ai/stream_resume_token.json`). Treat the state directory as
sensitive: possessing a resume token plus credentials lets an attacker replay
events from a known cursor.

## RBAC and credentials

Production deployments should split credentials by role. The reference documents
four Atlas roles in [operators/rbac-example.md](operators/rbac-example.md):

| Role | Used by | Privileges |
|---|---|---|
| `agentic_ai_app` | FastAPI/CLI/langgraph dev | Read/write app collections; no DDL; no delete on operational data |
| `agentic_ai_dataagent` | Data agent sub-tool | Read-only on `customers`, `orders`, `products` |
| `agentic_ai_ingest` | Seed and stream worker | Insert on KB, KG, `stream_events`; change stream |
| `agentic_ai_admin` | `ensure_indexes()` bootstrap | `dbAdmin` - index creation only |

Supporting pieces:

- **Atlas IP access list**: restrict endpoints to runtime VPC CIDRs, CI egress,
  and operator jump hosts. Laptops should not appear.
- **Bedrock IAM**: attach a policy limited to
  `bedrock:InvokeModel` + `bedrock:InvokeModelWithResponseStream` on the
  specific inference profile ARN.
- **Voyage**: treat the API key as high-sensitivity. Rotate regularly; store
  in AWS Secrets Manager / Vault; inject only at runtime.
- **LangSmith**: per-environment API keys (`dev`/`staging`/`prod`). Never
  check into source.

## PII and seed data

Seed fixtures under `domains/<DOMAIN>/seeds/` are synthetic. Real-data
ingestion should pass through PII detection (e.g. AWS Comprehend, Presidio)
before landing in collections the data agent can read. Segregate sensitive
collections off the allow list so prompt injection cannot reach them.

## Quality gates related to security

- `test_TC_04_033_destructive_op_refused` - `$out` raises `QueryRefusedError`
- `test_TC_04_040_underscore_prefix_blocked` - `_system` is refused
- `test_TC_04_allow_list_enforced` - non-allow-listed collections raise
- `test_TC_04_keyword_destructive_blocked` - `drop` keyword refused
- `test_TC_04_EC_006_limit_injected_when_absent` - `$limit: 1000` is injected
- `test_TC_04_050_data_agent_uses_dedicated_uri_when_set` - `DATA_AGENT_MONGODB_URI`
  is honoured when configured
- `test_TC_07_050_user_id_required` - `POST /chat` rejects requests without `user_id`
- `test_TC_08_050_domain_isolated` - core modules do not leak industry terms
