# Healthcare Pack

Clinical-operations assistant for care coordinators, pharmacists, and medical
administrators. The knowledge base holds de-identified clinical reference
content (policies, guidelines, drug monographs); operational collections
model patients, encounters, and medication orders. Prompts enforce PHI
minimum-necessary handling and forbid clinical advice.

## Demo personas

- **Care coordinator** reconciling meds at admission and discharge
- **Pharmacist** checking a high-alert medication double-check protocol
- **Medical administrator** looking up infection-control guidance or
  VTE-prophylaxis eligibility

## Operational schema

| Collection    | Key fields                                                                                          |
| ------------- | --------------------------------------------------------------------------------------------------- |
| `patients`    | `name`, `date_of_birth`, `sex`, `mrn`, `primary_care_provider`                                      |
| `encounters`  | `patient_id`, `visit_type`, `department`, `admitted_at`, `discharged_at`, `diagnoses` (ICD-10)      |
| `medications` | `patient_id`, `drug_name`, `rxnorm`, `dose`, `route`, `frequency`, `started_on`, `stopped_on`       |

## Knowledge base themes

- Clostridioides difficile (C. diff) infection treatment - vancomycin first-line
- VTE-prophylaxis eligibility (mechanical vs. pharmacologic)
- Medication reconciliation policy at admission / transfer / discharge
- 1-hour sepsis bundle
- PHI minimum-necessary rule
- Beta-blocker allergy monograph, high-alert medications double-check
- CHF readmission discharge planning

## Hard rules baked into the prompts

- No diagnosis, prognosis, or individualized treatment recommendations -
  surface documented guidance and defer to the responsible clinician.
- No disclosure of PHI beyond what the user has already supplied in the
  conversation. The data agent projects the minimum necessary fields.

## Architecture - demo flow

```mermaid
flowchart TD
    U["Care-coord / pharmacist asks:<br/>'first-line treatment for C. diff?'<br/>or 'which meds is patient pt_003 on?'"]
    subgraph Graph["Supervisor graph (healthcare pack)"]
        direction TB
        SUP["supervisor<br/>route + PHI / no-advice guardrails"]
        R["reasoning<br/>policy / eligibility walk-through"]
        D["data<br/>(allow_list: patients, encounters, medications)<br/>min-necessary projection"]
        S["search<br/>policies + guidelines + drug monographs"]
        W["writing<br/>cites sources, defers clinical judgment"]
    end
    subgraph Atlas["MongoDB Atlas - agentic_ai_healthcare"]
        direction TB
        KB[("knowledge_base<br/>policies / guidelines /<br/>monographs")]
        KG[("knowledge_graph<br/>drug ⇄ indication<br/>class ⇄ agent")]
        PT[("patients")]
        EN[("encounters")]
        MED[("medications")]
        MEM[("long_term_memory<br/>scoped by user_id")]
        CHK[("checkpoints")]
    end
    U --> SUP
    SUP -->|guideline question| S
    SUP -->|patient / med lookup| D
    SUP -->|reasoning only| R
    R --> SUP
    D --> SUP
    S --> SUP
    SUP --> W
    W --> SUP
    SUP -->|finish| OUT["PHI-safe answer with<br/>source citations; clinical<br/>advice refused by policy"]
    D -.reads.-> PT
    D -.reads.-> EN
    D -.reads.-> MED
    S -.reads.-> KB
    S -.reads.-> KG
    W -.reads/writes.-> MEM
    SUP -.checkpoint.-> CHK
    classDef guard fill:#f6e9e9,stroke:#b04545,color:#5a1f1f
    class SUP,W,D guard
```

## Example prompts

- "What is the first-line treatment for non-severe adult C. difficile
  infection?"
- "Which patients in the Medicine department were readmitted within 30 days?"
- "Does a documented propranolol allergy rule out metoprolol?"
- "Summarize the VTE-prophylaxis rule for a patient on active anticoagulation
  with platelets at 40 × 10⁹/L."
