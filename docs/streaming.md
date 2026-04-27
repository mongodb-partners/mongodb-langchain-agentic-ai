# Streaming

The streaming path wires Kafka events through Atlas Stream Processing into
the knowledge base so freshly ingested data becomes searchable in near-real
time. This is optional — the core graph works without it.

## Flow

```
 streaming/producer.py    (synthetic; docker-compose)
        │
        ▼
   Kafka topic "events"
        │
        ▼
   Atlas Stream Processing
     $source          — reads from Kafka
     $tumblingWindow  — 10s window, group by event_type
     $merge           — upsert into agentic_ai.stream_events
        │
        ▼
   stream_events collection
        │
        │ change stream
        ▼
   agentic_ai.ingestion.stream_worker.run_once
        │
        ▼
   knowledge_base (vector + $search)
```

## Components

| File | Purpose |
|---|---|
| `streaming/docker-compose.yml` | Local Kafka broker + Zookeeper + synthetic producer |
| `streaming/producer.py` | Emits JSON events at `EVENT_RATE_HZ` (default 2 Hz) |
| `streaming/atlas_sp_pipeline.js` | Canonical `sp.createStreamProcessor` spec, runnable via mongosh |
| `src/agentic_ai/ingestion/asp.py` | Python helpers: `default_pipeline_spec`, `register_pipeline`, `stop_pipeline` |
| `src/agentic_ai/ingestion/stream_worker.py` | Change-stream consumer with resume tokens and backoff |

## Running the demo

### 1. Start local Kafka + producer

```bash
cd streaming
docker compose up -d
```

This brings up:

- Zookeeper on `2181`
- Kafka on `9092` (host) / `29092` (in-network)
- The producer container, publishing to topic `events` at 2 Hz

### 2. Register the stream processor

The canonical pipeline lives at `streaming/atlas_sp_pipeline.js`. Apply it
from mongosh connected to your Atlas Stream Processing instance:

```bash
mongosh "<SP-URI>" streaming/atlas_sp_pipeline.js
```

The pipeline requires two connections in the SP instance's connection registry:

| Connection name | Points to |
|---|---|
| `kafka_conn` | Your Kafka broker (matches `streaming/docker-compose.yml`) |
| `atlas_conn` | Your Atlas cluster, database `agentic_ai` |

Alternatively, register the same pipeline from Python:

```python
from agentic_ai.ingestion import asp

spec = asp.default_pipeline_spec(
    kafka_topic="events",
    atlas_db="agentic_ai",
    atlas_coll="stream_events",
)
asp.register_pipeline("<SP-URI>", pipeline_name="agentic_ai_events_to_atlas", pipeline_spec=spec)
```

`register_pipeline` is idempotent — re-registering an existing processor is a
no-op.

### 3. Run the change-stream worker

```bash
uv run python -m agentic_ai.ingestion.stream_worker
```

The worker:

- Watches `stream_events` via `coll.watch()`.
- On each insert/update/replace, reads `fullDocument.text` and bulk-inserts it
  into `knowledge_base` via `MongoDBAtlasVectorSearch`.
- Persists the change-stream resume token after each event so restarts resume
  mid-stream.
- Reconnects with exponential backoff (base 1 s, cap 60 s) on `PyMongoError`.

Resume token location precedence (`resume_token_path()`):

1. `$AGENTIC_AI_STATE_DIR/stream_resume_token.json`
2. `$XDG_STATE_HOME/agentic_ai/stream_resume_token.json`
3. `~/.agentic_ai/stream_resume_token.json`

## Pipeline semantics

The shipped pipeline groups events by `event_type` within a 10-second tumbling
window and upserts the rollup keyed by `_id = event_type`:

```javascript
sp.createStreamProcessor("agentic_ai_events_to_atlas", [
  { $source: { connectionName: "kafka_conn", topic: "events",
               timeField: { $dateFromString: { dateString: "$ts" } } } },
  { $tumblingWindow: {
      interval: { size: NumberInt(10), unit: "second" },
      pipeline: [{
        $group: { _id: "$event_type", count: { $sum: 1 }, last: { $last: "$$ROOT" } }
      }]
    }
  },
  { $merge: { into: { connectionName: "atlas_conn", db: "agentic_ai", coll: "stream_events" },
              on: "_id", whenMatched: "merge", whenNotMatched: "insert" } }
]);
```

Downstream, the worker only indexes documents that have a non-empty `text`
field. Everything else on the document becomes `metadata`.

## Synthetic producer reference

`streaming/producer.py` emits events like:

```json
{
  "event_id": "9d1…",
  "event_type": "support.ticket.created",
  "ts": "2026-04-27T12:34:56+00:00",
  "text": "Customer reports slow response times in the dashboard after the 3.2 release.",
  "source": "synthetic-producer"
}
```

Tunables (environment):

| Var | Default |
|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` |
| `KAFKA_TOPIC` | `events` |
| `EVENT_RATE_HZ` | `2` |

## Tearing down

```bash
python -c "from agentic_ai.ingestion.asp import stop_pipeline; stop_pipeline('<SP-URI>', 'agentic_ai_events_to_atlas')"

# or from mongosh
# sp.agentic_ai_events_to_atlas.stop()
# sp.agentic_ai_events_to_atlas.drop()

cd streaming && docker compose down
```

`stop_pipeline` is idempotent; missing processors are a no-op.

## Integration coverage

`tests/integration/test_stream_processing.py` runs the full path end-to-end
against live infrastructure. It requires `ATLAS_URI`, `ASP_URI`, and a running
Kafka broker. The test registers a test-scoped processor, produces one event,
and polls `knowledge_base` for up to 60 s for the marker to become searchable.
Cleanup runs in a `finally` block regardless of pass/fail.

`tests/integration/test_e2e.py:test_TC_08_020_stream_to_search` exercises only
the change-stream → KB segment (bypassing ASP by inserting directly into
`stream_events`), which is useful when ASP is not yet provisioned.
