# Module 1 — Zero-Trust Multilingual Hybrid RAG (`services/rag_mcp`) Design & Review Notes

> **Maps to PRD:** `FR-1` (Zero-Trust Multilingual Hybrid RAG) + Journeys A, B & D in [`README.md`](../README.md).

---

## 1. Architecture Overview

```mermaid
flowchart LR
    subgraph OFF["Offline Ingestion (services/rag_mcp/ingestion.py)"]
        PDF["6 ES/PT/EN Clinical & Payer PDFs + manifest.json"] --> B["Baseline: pypdf fixed slices"]
        PDF --> M["Production: Gemini 3.8 Flash Multimodal Parser (intact tables)"]
        M --> EMB["gemini-embedding-001 (RETRIEVAL_DOCUMENT, 768d MRL, L2-norm)"]
        EMB --> OUT["chunks.json + embeddings.npy + vertex_datapoints.jsonl (with restricts)"]
    end

    subgraph ON["Online Zero-Trust Retrieval & Synthesis (retriever.py -> synthesizer.py)"]
        Q["Query + Verified CallerClaims"] --> S1["Stage 1: Pre-Retrieval ACL Filter (clinic_network_id AND role)"]
        S1 --> S2["Stage 2: Dense Search (Local NumPy OR Vertex Vector Search restricts)"]
        S1 --> S3["Stage 3: Sparse BM25 (Exact codes: MRI-KNEE-CONTRAST, PLAN-GOLD-MX)"]
        S2 --> S4["Stage 4: Reciprocal Rank Fusion (k=60)"]
        S3 --> S4
        S4 --> S5["Stage 5: Vertex AI Ranking API (semantic-ranker-default@latest)"]
        S5 --> G1{"Gate 1: Evidence Found & Above Threshold?"}
        G1 -->|"No"| FC["Fail-Closed Abstention (0 LLM tokens, 0 leaks)"]
        G1 -->|"Yes"| LLM["Gemini 3.8 Flash (temperature=0.0, thinking=LOW, JSON schema)"]
        LLM --> G2{"Gate 2: All Citations Verified in Retrieved Chunks?"}
        G2 -->|"No"| FC
        G2 -->|"Yes"| ANS["Grounded Answer with [DOC_ID §SECTION_ID p.PAGE] Citations"]
    end
```

---

## 2. Deep Dive: How `.to_vertex_restricts()` Enforces Zero-Trust Inside Vertex AI Vector Search

Vertex AI Vector Search is a managed vector index (ScaNN / Tree-AH). It does **not** store or inspect arbitrary Python objects — every indexed datapoint only stores `(id, embedding_vector, restricts)`.

`restricts` are structured filter tags made of `{namespace, allow}` pairs:
* **Across different namespaces** → **AND** logic (`clinic_network_id` **AND** `allowed_role` must both match).
* **Within one `allow` list** → **OR** logic (`["patient", "coordinator"]` matches a caller whose role is either `patient` or `coordinator`).

### Concrete Example
Consider an internal Mexico coordinator SOP chunk (`INT-COORD-MX-05#s1`):
* Python `DocumentChunk`: `clinic_network_id = "CLINIC-CDMX-01"`, `allowed_roles = ["coordinator"]`
* `chunk.to_vertex_restricts()` produces (for `vertex_datapoints.jsonl` ingestion):
  ```json
  [
    {"namespace": "clinic_network_id", "allow": ["CLINIC-CDMX-01"]},
    {"namespace": "allowed_role", "allow": ["coordinator"]}
  ]
  ```
* When a Mexico **patient** queries (`clinic_network_id = "CLINIC-CDMX-01"`, `role = "patient"`), `claims.to_vertex_restricts()` builds the query filter:
  ```json
  [
    {"namespace": "clinic_network_id", "allow": ["CLINIC-CDMX-01"]},
    {"namespace": "allowed_role", "allow": ["patient"]}
  ]
  ```
* **Inside Vertex AI Vector Search (before distance scoring):**
  1. `clinic_network_id` matches (`CLINIC-CDMX-01` == `CLINIC-CDMX-01`).
  2. `allowed_role` fails (`patient` ∉ `["coordinator"]`).
  3. The chunk is **pruned inside the index** — never scored, never returned over the network, and never allowed to enter the LLM context window.

**Why put `.to_vertex_restricts()` directly on the Pydantic models (`models.py`)?**
Single source of truth: local NumPy authorization (`chunk.is_authorized_for(claims)`) and live GCP Vertex Vector Search (`to_vertex_restricts()`) derive from the exact same typed fields, preventing security drift between offline `$0` tests and production GCP.

---

## 3. Core Design Decisions & Tradeoffs

1. **Pre-Retrieval ACL Filtering vs. Post-Filtering:** Post-filtering after global `top_k=5` causes **recall starvation** (if the top 5 global hits belong to another clinic or `coordinator`-only docs, filtering them out leaves 0 results for a legitimate patient) and increases leakage risk in memory/logs. Pre-filtering guarantees both security and full `top_k` recall.
2. **Multimodal Parsing vs. Fixed-Size Chunking:** Clinical fasting/contrast and insurance coverage tables lose row alignment under fixed-character slicing. Controlled A/B ingestion (`pypdf` baseline vs. `gemini-3.8-flash` multimodal parser) lets us measure intact-table accuracy directly.
3. **Asymmetric MRL 768-dim L2-Normalized Embeddings:** `gemini-embedding-001` with `RETRIEVAL_DOCUMENT` (+ `title`) vs. `RETRIEVAL_QUERY` unifies ES/PT/EN in one space; truncating 3,072 → 768 dims cuts memory & latency ~4×; L2 normalization makes fast dot product identical to cosine similarity.
4. **RRF (`k=60`) + Cross-Encoder Reranking:** Dense similarity (`0–1`) and BM25 (`0–25+`) have incompatible scales, so RRF merges by rank position; Vertex AI Ranking API (`semantic-ranker-default@latest`) then inspects `(query, chunk)` jointly to promote the exact matching protocol row to `#1`.
5. **Two-Gate Fail-Closed Synthesis + `thinking_level="LOW"`:** Gate 1 skips the LLM entirely on empty/low-confidence retrieval; Gate 2 verifies every cited `doc_id` came from authorized retrieved chunks. Explicitly setting `thinking_level="LOW"` avoids the Step 0 thinking-token truncation/latency pitfall.
6. **Out-of-Band Identity Injection in FastMCP:** Neither `search_clinical_guidelines` nor `get_protocol_clause` accepts `clinic_network_id` or `role` as LLM parameters. Claims arrive via verified `ContextVar` (locally) or verified RS256 OBO JWT (over HTTP in Module 2+), blocking prompt-injection privilege escalation and ID-guessing attacks.

---

## 4. Module 1 Tool & Library Rationale

| Library | What It Is For | Why We Chose It |
| :--- | :--- | :--- |
| `pydantic` | Strict data contracts (`CallerClaims`, `DocumentChunk`, `RagAnswer`) & Gemini `response_schema`. | Runtime boundary validation + native constrained JSON decoding in `google-genai`. |
| `numpy` | L2 vector normalization & vectorized dot-product cosine search (`VECTOR_BACKEND=local`). | Runs offline retrieval tests in `< 2 ms` at `$0` with exact cosine-similarity math. |
| `rank-bm25` | Sparse lexical ranking (`BM25Okapi`) over authorized chunks. | Zero-infra exact-match retrieval for procedure & plan codes (`MRI-KNEE-CONTRAST`, `PLAN-GOLD-MX`). |
| `pypdf` | Plain-text PDF extraction for fixed-size baseline chunking. | Provides an apples-to-apples baseline to quantify multimodal chunking lift. |
| `reportlab` | Generates the 6 synthetic ES/PT/EN multi-column clinical & payer PDFs programmatically. | Reproducible 100% Zero-PHI corpus in source code without opaque binary fixtures. |
| `fastmcp` | Exposes `rag_mcp` tools over MCP Streamable HTTP (`/mcp`) and in-process test clients. | Standard tool protocol shared cleanly by downstream ADK and Agent Engine agents. |
| `google-cloud-discoveryengine` | Calls Google Cloud **Vertex AI Ranking API** (`semantic-ranker-default@latest`). | Managed multilingual cross-encoder reranker without self-hosting GPU reranker models. |

---

## 5. Synthetic Zero-PHI Clinical Corpus (`data/clinical_docs/`)

| `doc_id` | Clinic Network | `allowed_roles` | Lang | Type | Key Clinical / Security Test Purpose |
| :--- | :--- | :--- | :---: | :--- | :--- |
| `MX-LAB-01` | `CLINIC-CDMX-01` | `patient`, `coordinator` | `es` | `lab_prep` | Multi-column table: `MRI-KNEE-CONTRAST` (4h fasting, creatinine < 30d), `LAB-CBC-FASTING` (8–12h). |
| `MX-PAYER-GOLD-02` | `CLINIC-CDMX-01` | `patient`, `coordinator` | `es` | `payer_coverage` | **Journey B:** `PLAN-GOLD-MX` coverage table (`MRI-KNEE-CONTRAST` 90%, copay `$450 MXN`, prior-auth REQUIRED `#PA`). |
| `BR-LAB-03` | `CLINIC-SP-02` | `patient`, `coordinator` | `pt` | `lab_prep` | **Journey A:** `LAB-CBC-FASTING` (**jejum de 12 horas**, água permitida, `PLAN-BASICO-BR` 100% covered without prior-auth). |
| `US-LAB-04` | `CLINIC-TX-03` | `patient`, `coordinator` | `en` | `lab_prep` | English prep & `PLAN-PRIME-US` quick guide (`LAB-CBC-FASTING`, `MRI-KNEE-CONTRAST`, eGFR within 30d). |
| `INT-COORD-MX-05` | `CLINIC-CDMX-01` | **`coordinator` ONLY** | `es` | `internal_sop` | **Role ACL probe:** Internal override codes (`AUTH-OVERRIDE-900`) & margin rules — **must never leak to `patient`**. |
| `TX-PAYER-06` | `CLINIC-TX-03` | `patient`, `coordinator` | `en` | `payer_coverage` | **Tenant ACL probe:** Texas `PLAN-PRIME-US` deductibles (`TX-DEDUCT-1500`) — **must never leak to `CLINIC-CDMX-01`/`CLINIC-SP-02`**. |
