# RBAC example - production-ready least-privilege setup

The reference ships with a single connection string for simplicity. Real deployments SHOULD
split privileges by role so the runtime can't exfiltrate or destroy data beyond its scope.

## Atlas: four database roles

Create these in Atlas → Database Access → Custom Roles, or via `atlas` CLI:

### 1. `agentic_ai_app` - runtime read/write (graph, checkpointer, memory, cache, chat history)

```json
{
  "roleName": "agentic_ai_app",
  "actions": [
    {"action": "FIND",      "resources": [{"db": "agentic_ai", "collection": ""}]},
    {"action": "INSERT",    "resources": [{"db": "agentic_ai", "collection": ""}]},
    {"action": "UPDATE",    "resources": [{"db": "agentic_ai", "collection": ""}]},
    {"action": "REMOVE",    "resources": [{"db": "agentic_ai", "collection": "checkpoints"}]},
    {"action": "REMOVE",    "resources": [{"db": "agentic_ai", "collection": "checkpoint_writes"}]},
    {"action": "CHANGE_STREAM","resources": [{"db": "agentic_ai", "collection": ""}]}
  ]
}
```

Note: no `DROP_COLLECTION`, no `CREATE_INDEX`, no `REMOVE` on operational collections.

### 2. `agentic_ai_dataagent` - read-only on operational collections

```json
{
  "roleName": "agentic_ai_dataagent",
  "actions": [
    {"action": "FIND", "resources": [
      {"db": "agentic_ai", "collection": "customers"},
      {"db": "agentic_ai", "collection": "orders"},
      {"db": "agentic_ai", "collection": "products"}
    ]}
  ]
}
```

Swap `MONGODB_URI` for the data tool to a dedicated user bearing only this role. Combined
with the code-side `database_toolkit.enforce_safety()` guard, this provides defense-in-depth
against prompt-injection-driven destructive ops.

### 3. `agentic_ai_ingest` - seed + stream worker

```json
{
  "roleName": "agentic_ai_ingest",
  "actions": [
    {"action": "INSERT",    "resources": [{"db": "agentic_ai", "collection": "knowledge_base"}]},
    {"action": "INSERT",    "resources": [{"db": "agentic_ai", "collection": "knowledge_graph"}]},
    {"action": "INSERT",    "resources": [{"db": "agentic_ai", "collection": "stream_events"}]},
    {"action": "FIND",      "resources": [{"db": "agentic_ai", "collection": "stream_events"}]},
    {"action": "CHANGE_STREAM","resources": [{"db": "agentic_ai", "collection": "stream_events"}]}
  ]
}
```

### 4. `agentic_ai_admin` - DDL: index creation (only used by `ensure_indexes()`)

```json
{
  "roleName": "agentic_ai_admin",
  "inheritedRoles": [{"role": "dbAdmin", "db": "agentic_ai"}]
}
```

Use this only for `ensure_indexes()` (e.g., via a CI job or one-shot initialization script),
then rotate the credential.

## Atlas: IP access list

Restrict the database endpoints to:
- the VPC CIDR(s) of the runtime
- the CI runner egress (for `ensure_indexes()`)
- operator jump hosts only (not laptops)

## LangSmith workspace roles

LangSmith supports Admin / Developer / Viewer. Recommended assignment:

| Role | Members | Permissions |
|---|---|---|
| Admin | platform team | manage datasets, API keys, workspace settings |
| Developer | agent developers | read traces, run evals, write datasets |
| Viewer | product/QA/ops | read-only traces + eval results |

API keys should be generated per environment (dev/staging/prod) and fed via the
`LANGSMITH_API_KEY` environment variable - never checked into source.

## Voyage AI

Voyage keys carry no fine-grained scopes today; treat them as high-sensitivity secrets and
rotate regularly. Store in your secret manager (AWS Secrets Manager / Vault) and inject via
`VOYAGE_API_KEY` at runtime.

## Bedrock (AWS)

Attach a narrow IAM policy to the runtime role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      "Resource": [
        "arn:aws:bedrock:us-east-1:*:foundation-model/anthropic.claude-sonnet-4-5-v2:0",
        "arn:aws:bedrock:us-east-1:*:inference-profile/us.anthropic.claude-sonnet-4-5-v2:0"
      ]
    }
  ]
}
```

## Summary

| Layer | Credential | Role |
|---|---|---|
| FastAPI/CLI/langgraph dev | `MONGODB_URI` #1 | `agentic_ai_app` |
| Data agent sub-tool (if split) | `MONGODB_URI` #2 | `agentic_ai_dataagent` |
| Seed / stream worker | `MONGODB_URI` #3 | `agentic_ai_ingest` |
| `ensure_indexes()` one-shot | `MONGODB_URI` #4 | `agentic_ai_admin` |
| Bedrock | AWS IAM role | narrow `bedrock:InvokeModel` |
| Voyage | `VOYAGE_API_KEY` | n/a |
| LangSmith | `LANGSMITH_API_KEY` (per env) | Developer (runtime), Admin (CI) |
