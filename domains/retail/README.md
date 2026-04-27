# Retail Pack

Retail / e-commerce operations assistant for customer-service agents,
merchandising coordinators, and fulfillment supervisors. The knowledge base
holds return policies, shipping SLAs, promotion rules, and loyalty-tier
documentation; operational collections model orders (with line items),
customers, and the product catalog. Prompts prevent the assistant from
granting refunds, credits, or policy exceptions on its own.

## Demo personas

- **Customer-service agent** fielding a return-eligibility question
- **Merchandising coordinator** checking promotion-stacking rules
- **Fulfillment supervisor** reviewing a fraud-hold order

## Operational schema

| Collection  | Key fields                                                                                                  |
| ----------- | ----------------------------------------------------------------------------------------------------------- |
| `orders`    | `customer_id`, `total`, `currency`, `status`, `created_at`, `items[{sku, qty, unit_price}]`                 |
| `customers` | `name`, `email`, `tier`, `region`, `joined_at`                                                              |
| `products`  | `name`, `price`, `currency`, `category`, `in_stock`                                                         |

## Knowledge base themes

- Standard return policy (30-day window; 15-day electronics + 15% restocking;
  final-sale / personalized exclusions)
- Promotion-stacking rules (percent-off vs. category dollar-off; loyalty
  points on net total)
- Shipping SLAs (standard / expedited / freight)
- Price-match policy and exclusions (marketplace, flash sale)
- Loyalty tiers (Member / Gold / Platinum) and accelerator rates
- Fraud-hold escalation runbook (country mismatch, IP velocity, auth mismatch)

## Hard rules baked into the prompts

- No commitments of refunds, credits, or exceptions beyond documented policy.
- Full payment-instrument numbers masked to last 4 + brand.
- Prices and return-window numbers must come from retrieved sources.

## Architecture - demo flow

```mermaid
flowchart TD
    U["CS agent asks:<br/>'return window for unopened items?'<br/>or 'is order ord_R5006 on fraud hold?'"]
    subgraph Graph["Supervisor graph (retail pack)"]
        direction TB
        SUP["supervisor<br/>route + no-exception guardrails"]
        R["reasoning<br/>return-eligibility / promo-stacking math"]
        D["data<br/>(allow_list: orders, customers, products)<br/>PAN masking"]
        S["search<br/>policies / SLAs / runbooks"]
        W["writing<br/>cites policy, routes exceptions to human"]
    end
    subgraph Atlas["MongoDB Atlas - agentic_ai_retail"]
        direction TB
        KB[("knowledge_base<br/>policies / SLAs /<br/>runbooks")]
        KG[("knowledge_graph<br/>policy ⇄ product family<br/>tier ⇄ benefits")]
        ORD[("orders")]
        CUS[("customers")]
        PRD[("products")]
        MEM[("long_term_memory")]
        CHK[("checkpoints")]
    end
    U --> SUP
    SUP -->|policy question| S
    SUP -->|order / product lookup| D
    SUP -->|returns / promo math| R
    R --> SUP
    D --> SUP
    S --> SUP
    SUP --> W
    W --> SUP
    SUP -->|finish| OUT["Policy-grounded answer<br/>+ next step for the agent"]
    D -.reads.-> ORD
    D -.reads.-> CUS
    D -.reads.-> PRD
    S -.reads.-> KB
    S -.reads.-> KG
    W -.reads/writes.-> MEM
    SUP -.checkpoint.-> CHK
    classDef guard fill:#fdf2e3,stroke:#b7792a,color:#4d3110
    class SUP,D,W guard
```

## Example prompts

- "How long is the standard return window for unopened merchandise, and what
  restocking fee applies to opened electronics?"
- "Can a 10%-off storewide coupon be combined with a $15-off apparel coupon?"
- "Which orders are currently on fraud-hold, and what's the release policy?"
- "What loyalty tier is customer cust_R002, and what shipping benefits do
  they get?"
