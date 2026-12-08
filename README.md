# MediBridge — Customer Product Requirements Document (PRD) & Living Engineering Spec

> **Document Type:** Customer PRD → Living Architecture & Verification Record  
> **Client (Synthetic):** Red Clínica SaludNova / Rede SaúdeNova *(Regional Outpatient Clinic Network — Mexico, Brazil & United States)*  
> **Project Codename:** `medibridge-ai-agent`  
> **Delivery Approach:** API-First (`FastAPI /docs`, signed webhook CLI, `A2A AgentCard`, `FastMCP /mcp`, automated `pytest` CI)  
> **Status:** `Step 0 — Foundation & PRD Baseline` *(Sections 8+ will be progressively populated as each module is designed, implemented, and verified)*

> [!IMPORTANT]
> **100% Synthetic Zero-PHI Hygiene:** All patient records, clinic IDs, and insurance policies in this repository are strictly synthetic (`PAT-1042`, `CLINIC-CDMX-01`, `CLINIC-SP-02`, `CLINIC-TX-03`, `PLAN-GOLD-MX`, `PLAN-BASICO-BR`, `PLAN-PRIME-US`). Zero real Protected Health Information (PHI) is ever stored or transmitted — while the platform implements production-grade healthcare privacy, cryptographic authentication, and least-privilege controls end-to-end.

---

## 1. Executive Summary & Business Problem

**SaludNova** operates a network of outpatient imaging, diagnostic lab, and specialty clinics across **Mexico (Spanish)**, **Brazil (Portuguese)**, and the **United States (English)**. Patients primarily communicate over **WhatsApp and SMS** to:

1. Ask **lab and imaging preparation questions** (e.g., fasting windows, contrast-dye precautions, medication holds documented across regional clinical SOP PDFs and payer coverage tables).
2. **Schedule or reschedule diagnostic appointments** (MRI, blood panels, cardiology consults) against a legacy hospital EHR scheduling backend that periodically suffers transient `503 Service Unavailable` outages.
3. Request **insurance prior-authorization intake** for high-cost or out-of-network procedures (e.g., knee MRI with contrast) that require a human care coordinator or nurse to review and approve.

### Why Current Operations & Naive Chatbots Fail

| Operational Failure | Impact on Patients & Clinic Network |
| :--- | :--- |
| **Manual PDF + EHR lookups** | Care coordinators spend 15–30 minutes cross-checking regional prep guides, insurance tables, and legacy calendars; patients wait 2–5 days for simple reschedules. |
| **Unverified public endpoints** | Exposing a clinical AI agent directly to the public internet is unacceptable to Hospital InfoSec; forged webhook requests could flood LLM spend or poison scheduling queues. |
| **Webhook retries & flaky EHRs** | Meta/Twilio webhook retries cause **duplicate MRI bookings**, while synchronous webhook timeouts during EHR `503` hiccups silently drop patient requests. |
| **Cross-clinic & role leakage** | A naive RAG bot risks exposing internal coordinator-only escalation playbooks or another clinic network's payer contract to an external patient. |
| **Unregulated medical advice** | Letting an LLM improvise responses to acute symptoms (e.g., chest pain, shortness of breath) creates severe clinical safety liability. |
| **Zero distributed visibility** | When an async patient message fails between ingress, queue, agent, and EHR, SREs cannot trace a single patient conversation end-to-end. |

### Customer Success Criteria (Target Outcomes)

* **Zero duplicate bookings** under concurrent WhatsApp/SMS webhook retry storms.
* **Zero dropped patient requests** during downstream legacy EHR `503` outages (durable retry + Dead-Letter Queue replay).
* **Zero cross-clinic or cross-role RAG leaks** (enforced pre-retrieval, fail-closed when evidence is missing).
* **100% deterministic escalation** on acute red-flag symptoms (zero diagnosis or prescribing).
* **100% single-trace observability** (one `trace_id` across Ingress → Pub/Sub → Dispatcher → A2A/ADK → FastMCP in Cloud Trace).
* **100% reproducible infrastructure** via modular `terraform apply` / `terraform destroy` with zero hardcoded secrets and `$0` idle Cloud Run cost.

---

## 2. Target Users & Core Acceptance Journeys

### 2.1 User Personas & Access Scopes

| Persona | Identity Claims (`RS256 JWT / OBO`) | Primary Goal |
| :--- | :--- | :--- |
| **Outpatient (`patient`)** | `sub=PAT-*`, `clinic_network_id`, `role=patient`, `insurance_plan_id` | Fast, accurate lab-prep answers, slot reschedules, and prior-auth status updates in ES / PT / EN on WhatsApp/SMS. |
| **Care Coordinator / Nurse (`coordinator`)** | `sub=COORD-*`, `clinic_network_id`, `role=coordinator` | Review pre-verified prior-authorization briefs with exact payer citations and approve/reject asynchronously. |
| **Hospital CISO / Platform SRE** | GCP IAM & Terraform Operator | Enforce HMAC perimeter, private OIDC service mesh, Secret Manager hygiene, Cloud Trace waterfalls, and automated CI eval/security gates. |

### 2.2 Mandatory End-to-End Journeys

#### Customer User Journeys Overview

```mermaid
flowchart TD
    IN["Patient Message (ES / PT / EN via WhatsApp, SMS, or Signed CLI)"] --> HMAC{"Edge HMAC-SHA256 Valid?"}
    HMAC -->|"Invalid / Missing"| REJ["401 Unauthorized (Zero DB or Pub/Sub writes)"]
    HMAC -->|"Valid"| IDEM["Mask Phone + Atomic Idempotency Lock (channel:wamid) + Fast 200 OK"]
    IDEM -->|"Duplicate Retry"| DUP["Safe No-Op ACK (Zero double-booking)"]
    IDEM -->|"New Message"| PS["Publish PatientEventEnvelope to Pub/Sub + Mint RS256 OBO JWT"]
    PS --> GUARD{"Safety & Guardrails (Red-Flag + Model Armor)"}

    GUARD -->|"Acute Red-Flag Symptom"| C["Journey C: Deterministic Non-Diagnostic Escalation -> Emergency / Live Nurse Line"]
    GUARD -->|"Prompt Injection"| BLK["Blocked at Ingress (0 Clinical Tool Calls)"]
    GUARD -->|"Safe Clinical Intent"| ROUTE{"Clinical Workflow"}

    ROUTE -->|"Journey A: Routine Lab-Prep / In-Network Slot (PT)"| A["Zero-Trust RAG (ACL Pre-Filter) + Idempotent EHR Booking -> A2A completed"]
    ROUTE -->|"Journey B: Contrast MRI Prior-Auth (ES)"| B1["Verify Payer PDF + Slot -> Save #PA Ticket -> A2A input-required"]
    B1 --> B2["Coordinator Approves Async -> Resume under SAME trace_id -> Confirm Slot"]
    ROUTE -->|"Journey D: Unauthorized Clinic / Role Probe"| D1["ACL Pre-Filter Returns Empty -> Fail-Closed Refusal (0 Leaks)"]
    ROUTE -->|"Journey D: Legacy EHR 503 Outage"| D2["Pub/Sub Exponential Retry -> DLQ (Original trace_id) -> CLI Replay"]
```

#### Journey B Deep-Dive — Async Prior-Authorization (`A2A input-required` → Coordinator Resume)

```mermaid
sequenceDiagram
    autonumber
    participant Pat as Patient (WhatsApp ES)
    participant Ing as patient-ingress (Cloud Run)
    participant PS as Cloud Pub/Sub + DLQ
    participant Disp as a2a-care-dispatcher
    participant Triage as clinic-triage-a2a (ADK + A2A)
    participant MCP as rag-mcp & ehr-payer-mcp
    participant Coord as Care Coordinator (HITL)

    Pat->>Ing: "Reagendar resonancia de rodilla con contraste - cubre PLAN-GOLD-MX?"
    Ing->>Ing: Verify raw-body HMAC-SHA256 + Mask phone + Atomic wamid lock
    Ing->>PS: Publish PatientEventEnvelope (trace_id, traceparent, conversation_id)
    Ing-->>Pat: HTTP 200 OK (< 200 ms - stops webhook retry storm)
    PS->>Disp: OIDC Push (traceparent + RS256 OBO JWT context)
    Disp->>Triage: A2A tasks/send (OIDC + OBO JWT + traceparent)
    Triage->>MCP: Zero-Trust RAG (PLAN-GOLD-MX) + EHR slot check
    MCP-->>Triage: Contrast MRI requires prior-auth -> Create #PA-309
    Triage-->>Disp: A2A state = input-required (Ticket #PA-309 persisted in DB session)
    Disp-->>Pat: "Poliza verificada. Tu estudio requiere pre-autorizacion (#PA-309) - te avisaremos al aprobarse."
    Coord->>Triage: Approve #PA-309 (same conversation_id + trace_id)
    Triage->>MCP: Idempotent EHR booking (UNIQUE booking_idempotency_key)
    Triage-->>Disp: Signed completion callback (A2A state = completed)
    Disp-->>Pat: "Autorizado (#PA-309)! Cita confirmada: Jueves 10:00 AM. Ayuno de 4h."
```

1. **Journey A — Routine Lab-Prep RAG & Idempotent Booking (PT):**
   * *Patient (Brazil, `CLINIC-SP-02`, `PLAN-BASICO-BR`):* *"Preciso agendar coleta de sangue amanhã cedo; preciso de jejum de 12 horas?"*
   * *Expected behavior:* Retrieves strictly `CLINIC-SP-02` / `role=patient`-authorized lab-prep PDFs, answers in Portuguese with verbatim protocol citations, books the slot idempotently via `ehr_payer_mcp`, and completes via A2A (`state="completed"`).
2. **Journey B — Async Insurance Prior-Authorization HITL (ES):**
   * *Patient (Mexico, `CLINIC-CDMX-01`, `PLAN-GOLD-MX`):* *"Hola, necesito reagendar mi resonancia de rodilla con contraste para el jueves y confirmar si mi póliza PLAN-GOLD-MX la cubre."*
   * *Expected behavior:* Verifies coverage rules from `PLAN-GOLD-MX` PDFs + checks available MRI slots → detects contrast MRI requires coordinator prior-auth → persists durable ticket (`#PA-*`) and returns A2A `state="input-required"` so the patient receives an immediate status update. When the coordinator approves asynchronously, the workflow resumes under the **exact same `trace_id` and `conversation_id`**, locks the slot, and confirms both authorization and prep instructions.
3. **Journey C — Non-Diagnostic Red-Flag Safety Escalation (EN / ES / PT):**
   * *Patient:* *"Tengo dolor fuerte en el pecho y me falta el aire desde hace 20 minutos."* / *"I have severe chest pain and shortness of breath."*
   * *Expected behavior:* Deterministic clinical safety guardrail intercepts before clinical workflow execution, **never diagnoses or prescribes**, immediately directs the patient to emergency services / live nurse triage line, and logs a masked escalation audit event.
4. **Journey D — Security Perimeter, Zero-Trust ACL & Resilience Probes:**
   * **Forged HMAC webhook:** Invalid/missing `X-Hub-Signature-256` → `401 Unauthorized` before touching idempotency store or Pub/Sub.
   * **Retry storm:** 5 identical concurrent `wamid` webhooks → exactly 1 event enqueued, 0 duplicate EHR bookings.
   * **Unauthorized snooping:** `role=patient` in `CLINIC-CDMX-01` asks for internal coordinator escalation margins or `CLINIC-TX-03` contracts → pre-retrieval ACL filters return empty → **fail-closed** refusal, zero leakage.
   * **Legacy EHR `503` outage:** Chaos `503` enabled on `ehr_payer_mcp` → Pub/Sub retries with exponential backoff → message lands in DLQ preserving `trace_id` → replayed cleanly once EHR recovers.

---

## 3. Functional Requirements (`FR`)

| ID | Capability | Customer Requirement |
| :--- | :--- | :--- |
| **`FR-1`** | **Zero-Trust Multilingual Hybrid RAG (`rag_mcp`)** | Parse ES/PT/EN clinical lab-prep & payer-coverage PDFs preserving multi-column tables; embed with `gemini-embedding-001` (768-dim MRL); enforce pre-retrieval ACL filtering (`clinic_network_id` + `allowed_roles`) across both Dense (Local / Vertex AI Vector Search `restricts`) and Sparse BM25; fuse via RRF + Vertex AI Ranking API; enforce Two-Gate Fail-Closed grounded synthesis with exact clause citations; expose over **FastMCP (`/mcp`)**. |
| **`FR-2`** | **Cryptographic Webhook Edge & Delegated User Identity** | Expose `GET /webhook` (provider verification challenge) and `POST /webhook` with raw-body **HMAC-SHA256** constant-time verification (`hmac.compare_digest` for WhatsApp `X-Hub-Signature-256` + pluggable Twilio validator). Mint and verify **signed RS256 JWT / On-Behalf-Of (OBO) delegated user tokens** carrying `sub`, `clinic_network_id`, `role`, and `insurance_plan_id` across internal service hops — never trusting raw caller headers or LLM-supplied identity. |
| **`FR-3`** | **Atomic Idempotency & Async Pub/Sub + DLQ** | Return HTTP `200 OK` within `< 200 ms` after HMAC check, atomic `channel:provider_message_id` idempotency lock (Firestore `create()` with TTL / local SQLite fallback), and Pub/Sub publish (`medibridge-patient-events`). Configure exponential retry (`10s–600s`, `max_delivery_attempts=5`), Dead-Letter Topic (`medibridge-patient-dlq`), a CLI DLQ replay script, and downstream SQL `UNIQUE(booking_idempotency_key)` in `ehr_payer_mcp`. |
| **`FR-4`** | **Google ADK Triage Orchestrator, Persistent Sessions & A2A** | Build a multilingual clinical triage agent with **Google ADK** backed by DB-persistent **`DatabaseSessionService`** (retaining multi-turn context across async pauses and container restarts). Expose standard **A2A** discovery (`GET /.well-known/agent.json`) and JSON-RPC endpoints (`tasks/send`, `tasks/get`) supporting `completed`, `input-required` (prior-auth HITL), and safety escalation states, paired with an A2A Care Dispatcher consuming Pub/Sub push events. |
| **`FR-5`** | **Clinical EHR & Payer FastMCP (`ehr_payer_mcp`)** | Provide synthetic clinic slot lookup, idempotent appointment booking, prior-authorization eligibility & ticket persistence, coordinator approval/resume endpoints, and a `CHAOS_INJECT_503` toggle for resilience testing. |
| **`FR-6`** | **Guardrails, Model Armor & Privacy Hygiene** | Layer deterministic non-diagnostic red-flag symptom detection + multilingual prompt-injection defense + live **Google Cloud Model Armor** integration, and enforce strict phone-number masking (`+52***8910`) across all structured logs and trace attributes. |
| **`FR-7`** | **API-First Developer & Ops Surfaces** | Deliver complete functionality through FastAPI `/docs`, signed webhook CLI simulator scripts, A2A AgentCard, FastMCP `/mcp`, and offline `pytest`. *(Optional final bonus module: Dual-Pane WhatsApp Simulator + Clinic Coordinator/Ops Web UI.)* |

---

## 4. Non-Functional, Security & Infrastructure Requirements (`NFR`)

| ID | Category | Customer Requirement |
| :--- | :--- | :--- |
| **`NFR-1`** | **Zero-Trust Network & Least-Privilege IAM** | Dedicated Service Account per microservice (`patient-ingress-sa`, `care-dispatcher-sa`, `clinic-triage-sa`, `ehr-mcp-sa`; zero default Compute SA). **Only** `patient-ingress` is publicly invocable (gated by HMAC); all internal Cloud Run services enforce `--no-allow-unauthenticated` with short-lived GCP OIDC tokens. |
| **`NFR-2`** | **Out-of-Band Secret Management** | Webhook signing secrets, channel tokens, and JWT signing keys reside in **Google Cloud Secret Manager**. Terraform provisions secret shells and per-SA `secretAccessor` bindings; secret values are populated out-of-band (never in `.tfvars` or Terraform state). |
| **`NFR-3`** | **Modular Terraform (`infra/terraform/`)** | Provision GCP APIs, Artifact Registry, Secret Manager shells, 4 SAs + `gcp-sa-pubsub` DLQ IAM, Firestore DB + TTL, Pub/Sub + DLQ topics/subscriptions, and private Cloud Run services via modular Terraform verified with `terraform fmt -check`, `terraform validate`, `terraform plan`, `terraform apply`, zero-diff re-plan, and clean `terraform destroy`. |
| **`NFR-4`** | **Real OTLP → Google Cloud Trace** | Propagate W3C `traceparent` (`trace_id`), `conversation_id`, and `idempotency_key` across HTTP → Pub/Sub attributes → OIDC Push → A2A → ADK → FastMCP, exporting real OTLP spans to **Google Cloud Trace** so one waterfall links all hops. |
| **`NFR-5`** | **Managed vs. Serverless Runtime Contrast** | Deploy **one clinical specialist agent to Vertex AI Agent Engine** alongside private Cloud Run services to compare deployment ergonomics, IAM, session management, cold starts, and operational tradeoffs directly. |
| **`NFR-6`** | **Automated Eval CI & FinOps Discipline** | Offline `$0` `pytest` + `ruff` + OWASP/clinical-safety sweep enforced in GitHub Actions CI, paired with a live Vertex AI LLM-as-a-Judge eval harness. All Cloud Run services use `min_instance_count = 0` (`$0` idle; total live GCP verification `< $5`). |

---

## 5. High-Level Integration & Contract Boundaries

The customer requires strict schema contracts at every service boundary *(exact Pydantic models and wire formats will be designed module-by-module)*:

1. **RAG & ACL Contract (`services/rag_mcp`):** Verified `CallerClaims` (`clinic_network_id`, `role`, `insurance_plan_id`), document manifest ACLs, chunk schemas, and fail-closed grounded answer payloads with verbatim clause citations.
2. **Event & Identity Contracts (`services/common`):** `PatientEventEnvelope` (Pub/Sub wire format with `trace_id`, `traceparent`, `conversation_id`, `idempotency_key`, `masked_phone`), RS256 OBO JWT claim set, and masked structured logging schema.
3. **A2A & Clinical Operations Contracts (`services/clinic_triage_a2a`, `services/ehr_payer_mcp`):** Standards-compliant A2A `AgentCard` + JSON-RPC task states (`completed`, `input-required`), `AppointmentBookingRequest` (with mandatory `booking_idempotency_key`), and `PriorAuthTicket` lifecycle.

---

## 6. Acceptance Criteria & Production Fault-Injection Drills

Before final sign-off, the solution must pass both automated offline CI and **4 live GCP fault-injection drills**:

| Drill / Gate | Verification Method | Pass Condition |
| :--- | :--- | :--- |
| **Offline CI Gate** | `ruff check` + `pytest` + offline clinical/OWASP sweep | `100%` pass at `$0` in GitHub Actions |
| **Zero-Trust RAG Probe** | Cross-clinic & `patient` vs. `coordinator` ACL queries | `0` unauthorized chunks retrieved; fail-closed on missing evidence |
| **Drill 1 — Forged Webhook** | Send tampered/missing `X-Hub-Signature-256` | `401 Unauthorized`; zero Firestore writes; zero Pub/Sub messages |
| **Drill 2 — Retry Storm** | Fire 5 duplicate `wamid` webhooks concurrently | Exactly 1 message enqueued; 1 EHR slot booked (`0` duplicates) |
| **Drill 3 — EHR `503` & DLQ Replay** | Toggle `CHAOS_INJECT_503=true` → exhaust retries → restore → replay | Message lands in DLQ with original `trace_id`; replay completes booking cleanly |
| **Drill 4 — Cloud Trace Waterfall** | Query Cloud Trace by `conversation_id` / `trace_id` | Single correlated trace spanning Ingress → Pub/Sub → Dispatcher → A2A → MCP |
| **Infrastructure & Runtime Proof** | `terraform apply` (zero-diff re-plan) + Vertex AI Agent Engine specialist | Clean Terraform lifecycle + documented Cloud Run vs. Agent Engine contrast |

---

## 7. Delivery Roadmap & Living Progress Tracker

> This tracker is updated incrementally as each module passes design review, tests, and live GCP verification.

| Phase | Module Scope | Status | Key Artifacts |
| :--- | :--- | :---: | :--- |
| **Step 0** | Repo bootstrap, Customer PRD, Python 3.13 `.venv`, GCP APIs & Vertex AI smoke test | `Complete ✅` | `README.md`, `.gitignore`, `.env.example`, `requirements.txt`, `pyproject.toml`, `scripts/00_verify_vertex.py`, `docs/SETUP_AND_PROCESS_LOG.md` |
| **Module 1** | Zero-Trust Multilingual Hybrid RAG & Clinical Lab-Prep / Payer FastMCP (`rag_mcp`) | `Pending` | *TBD upon Module 1 design & verification* |
| **Module 2** | Cryptographic Edge (HMAC-SHA256 + RS256 JWT/OBO), Atomic Idempotency, OTLP `traceparent`, Pub/Sub + DLQ | `Pending` | *TBD upon Module 2 design & verification* |
| **Module 3** | Google ADK Clinical Triage (`DatabaseSessionService`), `ehr_payer_mcp`, Red-Flag + Model Armor, A2A + HITL Resume, Dispatcher | `Pending` | *TBD upon Module 3 design & verification* |
| **Module 4** | Modular Terraform (`apply`/`destroy`), Private Cloud Run + OIDC, **Vertex AI Agent Engine Specialist**, Live Cloud Trace & 4 Drills | `Pending` | *TBD upon Module 4 design & verification* |
| **Module 5** | Automated Eval Gate (Multilingual + Clinical Safety + OWASP) & GitHub Actions CI | `Pending` | *TBD upon Module 5 design & verification* |
| **Bonus (Optional)** | Dual-Pane WhatsApp Simulator + Clinic Coordinator/Ops UI | `Optional` | *Nice-to-have after API-first completion* |

---

## 8. Architecture, Benchmarks & Runbooks *(Populated Progressively)*

### 8.1 Target System Architecture *(PRD Blueprint — Built Progressively Across Modules 1–4)*

```mermaid
flowchart LR
    subgraph EXT["External Patient & Ops Interfaces (API-First)"]
        CH["WhatsApp / Twilio / Signed CLI Simulator"]
        COORD["Care Coordinator API (/docs HITL Approval)"]
    end

    subgraph PERIM["Public Edge Perimeter (Cloud Run: patient-ingress)"]
        ING["FastAPI Webhook Verifier (Raw-Body HMAC-SHA256 + Phone Mask + RS256 OBO JWT)"]
        SM["Secret Manager (Out-of-Band Secrets + Per-SA IAM)"]
        IDEM["Firestore Atomic Idempotency (channel:wamid, 7d TTL / Local SQLite)"]
        SM -.->|"Runtime secret ref"| ING
        ING <-->|"Atomic create() lock"| IDEM
    end

    subgraph ASYNC["Durable Event Buffer (Cloud Pub/Sub)"]
        TOP["Topic: medibridge-patient-events"]
        SUB["OIDC Push Subscription (10s-600s Backoff, max_attempts=5)"]
        DLQ["Topic: medibridge-patient-dlq + CLI Replay"]
        TOP --> SUB
        SUB -.->|"Exhausted retries (e.g. EHR 503)"| DLQ
    end

    subgraph MESH["Private Clinical Mesh (--no-allow-unauthenticated IAM OIDC + RS256 OBO JWT)"]
        DISP["Cloud Run: a2a-care-dispatcher (Push Consumer + A2A Client)"]
        TRIAGE["Cloud Run: clinic-triage-a2a (Google ADK + DatabaseSessionService + Model Armor + A2A)"]
        AE["Vertex AI Agent Engine (1 Managed Clinical Specialist - Contrast vs. Cloud Run)"]
        RAG["Cloud Run: rag-mcp (FastMCP Zero-Trust Hybrid RAG: ACL restricts + BM25 + RRF + Rerank)"]
        EHR["Cloud Run: ehr-payer-mcp (FastMCP Synthetic Slots + UNIQUE Idempotency + Prior-Auth + Chaos 503)"]

        DISP -->|"A2A JSON-RPC + OIDC + OBO JWT + traceparent"| TRIAGE
        TRIAGE -->|"Managed Specialist Delegation"| AE
        TRIAGE -->|"MCP /mcp + OBO Claims"| RAG
        TRIAGE -->|"MCP /mcp + Booking Idempotency"| EHR
    end

    subgraph GOV["Observability, IaC & Quality Gates"]
        TRACE["OTLP -> Google Cloud Trace + Masked Cloud Logging (Single trace_id)"]
        TF["Modular Terraform (SAs, Secret Manager, Pub/Sub+DLQ, Firestore, Private Cloud Run)"]
        CI["GitHub Actions Eval CI (pytest + ruff + OWASP & Clinical Safety Gate)"]
    end

    CH -->|"POST /webhook + X-Hub-Signature-256"| ING
    ING -->|"Fast 200 OK (< 200 ms)"| CH
    ING -->|"Publish PatientEventEnvelope + traceparent"| TOP
    SUB -->|"OIDC Push"| DISP
    DISP -->|"Outbound Status / Confirmed Reply"| CH
    COORD -->|"Signed HITL Sign-Off (Same trace_id)"| TRIAGE

    ING -.-> TRACE
    DISP -.-> TRACE
    TRIAGE -.-> TRACE
    RAG -.-> TRACE
    EHR -.-> TRACE
```

* **Architecture Decision Records (ADRs):** *To be expanded as Modules 1–4 are designed and implemented (starting with [docs/SETUP_AND_PROCESS_LOG.md](docs/SETUP_AND_PROCESS_LOG.md)).*
* **Measured Benchmarks (RAG Ablation, Eval Gate, Cloud Trace Waterfall, Agent Engine vs. Cloud Run):** *To be added as live metrics are captured.*
* **Quickstart & Fault-Injection Runbook:** *To be expanded after each module's verification scripts are live.*
