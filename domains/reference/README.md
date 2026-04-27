# Reference Pack

Neutral, self-referential demo that mirrors the pre-refactor default. The
knowledge base documents the components of the reference stack itself
(Atlas Vector Search, LangGraph supervisor, Voyage embeddings). Operational
collections model a generic e-commerce-adjacent data set. Use this pack when
showing the reference "as built" with no industry flavor.

## Demo personas

- **Engineer kicking the tires** - wants to see the graph, the persistence
  surfaces, and the retrieval pipeline all light up without reading an
  industry-specific vocabulary.
- **Solution architect** - wants to walk a stakeholder through the joint
  LangChain + MongoDB architecture on neutral data.

## Operational schema

| Collection  | Key fields                                     |
| ----------- | ---------------------------------------------- |
| `orders`    | `customer_id`, `total`, `status`, `created_at` |
| `customers` | `name`, `tier`, `region`                       |
| `products`  | `name`, `price`, `category`                    |

## Knowledge base themes

- Atlas Vector Search / `$vectorSearch` usage
- LangGraph supervisor + specialist pattern
- `MongoDBSaver` checkpoints and `MongoDBStore` long-term memory
- Atlas semantic cache, Database Toolkit safety wrapper
- Voyage embeddings + rerank-2.5

## Architecture - demo flow

```mermaid
flowchart TD
    U["Operator / architect asks<br/>'explain the reference stack'<br/>or 'who placed the largest order?'"]
    subgraph Graph["Supervisor graph (reference pack)"]
        direction TB
        SUP["supervisor<br/>(routes turn)"]
        R["reasoning<br/>no tools"]
        D["data<br/>(allow_list: orders, customers, products)"]
        S["search<br/>vector + hybrid over reference KB"]
        W["writing<br/>composes neutral answer"]
    end
    subgraph Atlas["MongoDB Atlas - agentic_ai_reference"]
        direction TB
        KB[("knowledge_base<br/>vector + $search")]
        KG[("knowledge_graph")]
        ORD[("orders")]
        CUS[("customers")]
        PRD[("products")]
        MEM[("long_term_memory")]
        CHK[("checkpoints")]
    end
    U --> SUP
    SUP -->|arch question| S
    SUP -->|data question| D
    SUP -->|reasoning| R
    R --> SUP
    D --> SUP
    S --> SUP
    SUP --> W
    W --> SUP
    SUP -->|finish| OUT["Neutral, source-cited answer<br/>streamed via SSE"]
    D -.reads.-> ORD
    D -.reads.-> CUS
    D -.reads.-> PRD
    S -.reads.-> KB
    S -.reads.-> KG
    W -.reads/writes.-> MEM
    SUP -.checkpoint.-> CHK
```

## Example prompts

- "Explain how the supervisor decides between the data agent and the search
  agent."
- "Which customer tier has the highest average order total?"
- "What role does `MongoDBSaver` play in conversation continuity?"
