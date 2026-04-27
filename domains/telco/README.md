# Telco Pack

Customer-support assistant for a telecommunications provider's contact
center. The knowledge base holds support runbooks, plan documentation, and
known-issue notices; operational collections model subscribers, open tickets,
and plans. Prompts prevent the assistant from committing the company to
credits, refunds, or SLA waivers on the call.

## Demo personas

- **Tier-1 support agent** running an APN-provisioning runbook after a SIM
  swap
- **Billing agent** fielding a dispute over an international-roaming pass
- **Business-account specialist** handling an SLA credit review

## Operational schema

| Collection    | Key fields                                                                                           |
| ------------- | ---------------------------------------------------------------------------------------------------- |
| `subscribers` | `msisdn`, `name`, `plan_id`, `status`, `activated_at`, `region`                                      |
| `tickets`     | `subscriber_id`, `category`, `severity`, `status`, `opened_at`, `closed_at`, `notes`                 |
| `plans`       | `name`, `monthly_price`, `data_gb`, `voice_minutes`, `sms`, `network`                                |

## Knowledge base themes

- APN provisioning runbook (HSS, IMSI, OMA-DM re-push)
- Plan comparisons (Go Unlimited Basic vs. Premium, Business Pro)
- Business-SLA credit eligibility and the credit-review ticket flow
- Known-issue notice: Device X firmware 3.4.1 ghost-call bug → 3.4.2 fix
- Port-out policy (PAC codes, outstanding-balance holds)
- International roaming pass + pay-per-use rates

## Hard rules baked into the prompts

- No on-call commitments of credits, refunds, or SLA waivers - surface policy
  and route the decision to the human agent.
- Phone numbers (`msisdn`) are masked to last 4 digits in any output.
- Prices and promo terms are quoted only from retrieved sources.

## Architecture - demo flow

```mermaid
flowchart TD
    U["Support agent asks:<br/>'Device X ghost-call workaround?'<br/>or 'any open tickets for sub_001?'"]
    subgraph Graph["Supervisor graph (telco pack)"]
        direction TB
        SUP["supervisor<br/>route + no-commit guardrails"]
        R["reasoning<br/>SLA math, eligibility trees"]
        D["data<br/>(allow_list: subscribers, tickets, plans)<br/>msisdn masking"]
        S["search<br/>runbooks / plans / known-issue notices"]
        W["writing<br/>agent-facing, routes credits to human"]
    end
    subgraph Atlas["MongoDB Atlas - agentic_ai_telco"]
        direction TB
        KB[("knowledge_base<br/>runbooks / plans /<br/>known-issues")]
        KG[("knowledge_graph<br/>plan ⇄ features<br/>firmware ⇄ bug")]
        SUB[("subscribers")]
        TIX[("tickets")]
        PLN[("plans")]
        MEM[("long_term_memory")]
        CHK[("checkpoints")]
    end
    U --> SUP
    SUP -->|runbook / plan question| S
    SUP -->|account / ticket lookup| D
    SUP -->|SLA math / eligibility| R
    R --> SUP
    D --> SUP
    S --> SUP
    SUP --> W
    W --> SUP
    SUP -->|finish| OUT["Masked, policy-grounded<br/>answer + human-agent<br/>next-step routing"]
    D -.reads.-> SUB
    D -.reads.-> TIX
    D -.reads.-> PLN
    S -.reads.-> KB
    S -.reads.-> KG
    W -.reads/writes.-> MEM
    SUP -.checkpoint.-> CHK
    classDef guard fill:#ecf5ec,stroke:#2f7a2f,color:#143d14
    class SUP,D,W guard
```

## Example prompts

- "What is the workaround for the Device X ghost-call bug on firmware 3.4.1?"
- "Which plan is subscriber sub_001 on, and what are the data caps?"
- "List open S1/S2 tickets opened in the last 24 hours."
- "A business customer wants SLA credits for yesterday's outage - what's the
  next step?"
