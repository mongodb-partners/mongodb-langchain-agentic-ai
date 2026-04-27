# Finance Pack

Retail-banking operations assistant for personal-banking agents,
dispute-resolution analysts, and relationship managers. The knowledge base
holds product disclosures, fee schedules, and policy documents (Reg E, Reg Z,
KYC tiers); operational collections model accounts, transactions, and
customers. Prompts enforce account-number masking and forbid personalized
investment, tax, or legal advice.

## Demo personas

- **Personal-banking agent** fielding a customer's overdraft-fee dispute
- **Dispute-resolution analyst** walking through Regulation E timelines
- **Relationship manager** looking up a customer's KYC tier and wire eligibility

## Operational schema

| Collection     | Key fields                                                                                           |
| -------------- | ---------------------------------------------------------------------------------------------------- |
| `accounts`     | `customer_id`, `type`, `currency`, `balance`, `opened_at`, `status`                                  |
| `transactions` | `account_id`, `posted_at`, `amount`, `currency`, `direction`, `merchant`, `category`, `status`       |
| `customers`    | `name`, `email`, `kyc_tier`, `onboarded_at`, `risk_rating`                                           |

## Knowledge base themes

- Overdraft fee policy + goodwill-waiver program
- Regulation E (EFT dispute rights, 60-day / 10-business-day / 45-day windows)
- Regulation Z (credit-card billing-error dispute rights)
- KYC tiering (Tier 1 / 2 / 3 limits and DDD requirements)
- Suspected-fraud escalation runbook (velocity breaches, percentile baselines)
- International wire fees and cutoff times

## Hard rules baked into the prompts

- No personalized investment, tax, or legal advice.
- Account numbers, SSNs, and cardholder PANs are masked to last 4 in any
  output.
- Numeric policy thresholds (fees, windows, prices) must come from the
  retrieved source, never from memory.
- Regulatory citations (Reg E, Reg Z) are preserved verbatim.

## Architecture - demo flow

```mermaid
flowchart TD
    U["Agent asks:<br/>'dispute window for an unauthorized EFT?'<br/>or 'average balance by KYC tier?'"]
    subgraph Graph["Supervisor graph (finance pack)"]
        direction TB
        SUP["supervisor<br/>route + PAN masking + no-advice policy"]
        R["reasoning<br/>policy / eligibility logic"]
        D["data<br/>(allow_list: accounts, transactions, customers)<br/>currency-preserving aggregations"]
        S["search<br/>disclosures + policies + runbooks"]
        W["writing<br/>preserves regulatory citations verbatim"]
    end
    subgraph Atlas["MongoDB Atlas - agentic_ai_finance"]
        direction TB
        KB[("knowledge_base<br/>disclosures / policies /<br/>fee schedules")]
        KG[("knowledge_graph<br/>Reg E ⇄ accounts<br/>Reg Z ⇄ cards")]
        ACC[("accounts")]
        TXN[("transactions")]
        CUS[("customers")]
        MEM[("long_term_memory")]
        CHK[("checkpoints")]
    end
    U --> SUP
    SUP -->|policy question| S
    SUP -->|account / txn lookup| D
    SUP -->|eligibility walkthrough| R
    R --> SUP
    D --> SUP
    S --> SUP
    SUP --> W
    W --> SUP
    SUP -->|finish| OUT["Masked, citation-preserving<br/>answer via SSE"]
    D -.reads.-> ACC
    D -.reads.-> TXN
    D -.reads.-> CUS
    S -.reads.-> KB
    S -.reads.-> KG
    W -.reads/writes.-> MEM
    SUP -.checkpoint.-> CHK
    classDef guard fill:#e8f0f7,stroke:#2a6aa3,color:#0f2b4a
    class SUP,D,W guard
```

## Example prompts

- "How long does a consumer have to dispute an unauthorized EFT under
  Regulation E?"
- "What's the total debit volume on account acc_1003 in the last 30 days?
  Mask the account number."
- "Does customer cus_001 qualify for a goodwill overdraft waiver?"
- "What's the cutoff time for same-day USD international wires?"
