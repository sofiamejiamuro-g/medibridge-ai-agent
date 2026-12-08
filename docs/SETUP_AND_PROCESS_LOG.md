# MediBridge — Setup, Configuration & Engineering Process Log

> **Purpose:** Living lab notebook recording every setup step, CLI command, architectural decision, observed finding, and debugging lesson throughout the MediBridge build. Designed both as a transparent learning trail and as a concise technical review reference.
>
> **Security Hygiene Note:** All real account emails, billing IDs, org/folder IDs, and secret values are intentionally sanitized with `<PLACEHOLDERS>` before committing to Git.

---

## Step 0 — Repository Bootstrap, Customer PRD & GCP Pre-Flight

### Step 0.1 — Clean Repo & Customer PRD Baseline (Commit `65bfe95`)

**What we did & why:**
* Initialized a fresh Git repository on `main` (`git init -b main`) and created an isolated Python 3.13 virtual environment (`python3 -m venv .venv`) so dependencies never pollute system Python.
* Framed [`README.md`](../README.md) as a **Customer PRD** (synthetic client *Red Clínica SaludNova / Rede SaúdeNova*) before writing any code — practicing **requirements-first / contract-first** engineering.
* Kept Commit #1 strictly minimal — only `README.md`, `.gitignore`, and `.env.example` — so every dependency, env var, service, and Terraform module is added and reviewed incrementally as we build it.

**Commands run:**
```bash
# 1. Initialize local git repo on main branch and isolated Python 3.13 virtual environment
git init -b main
python3 -m venv .venv

# 2. Wire GitHub remote, stage the 3 baseline files, commit (passes git-secrets hook), and push
git remote add origin https://github.com/sofiamejiamuro-g/medibridge-ai-agent.git
git add README.md .gitignore .env.example
git commit -m "chore(step-0): initialize MediBridge repo with Customer PRD, gitignore, and env template"
git push -u origin main
```

**Why `.env.example` starts with 5 Vertex AI variables:**
* **12-Factor separation:** `.env.example` is committed as a safe blueprint; `.env` is gitignored for local overrides; Cloud Run injects env vars and Secret Manager mounts via Terraform in production.
* **Dual `genai.Client` endpoints:** `GCP_LLM_LOCATION=global` routes newer Gemini generation models (`gemini-3.8-flash`) dynamically for higher availability, while `GCP_LOCATION=us-central1` anchors regional services (`gemini-embedding-001`, Vector Search, Cloud Run, Pub/Sub, Firestore, Model Armor).
* **Single source of truth for `EMBEDDING_MODEL`:** Guarantees offline PDF ingestion and online retrieval always use the exact same model and vector space.

---

### Step 0.2 — Local GCP & Tooling Pre-Flight Discovery

**Commands run & why:**

| Command | Why We Ran It | What We Found |
| :--- | :--- | :--- |
| `gcloud config list` | Verify active `gcloud` named configuration, authenticated identity, default project, and default compute region. | Active config pointed to a prior sandbox project (`us-central1`). |
| `gcloud config configurations list` | Inspect existing named CLI profiles so we can isolate MediBridge cleanly without mutating existing profiles. | Confirmed existing CLI profile is active; decided to create a dedicated `[medibridge-dev]` named configuration. |
| `ls -la ~/.config/gcloud/application_default_credentials.json` | Verify **Application Default Credentials (ADC)** exist locally. *(Why: `gcloud auth login` authenticates the CLI, whereas Python SDKs like `google-genai`, `google-cloud-pubsub`, `google-cloud-firestore`, and **Terraform** authenticate via ADC — zero static API keys.)* | ADC file is present (`418 bytes`, `chmod 600`). After creating the new GCP project, we must update its ADC quota project (`gcloud auth application-default set-quota-project`). |
| `gcloud projects describe <EXISTING_PROJECT>` | Check parent folder/org structure of an existing working sandbox so the new MediBridge project follows the same org hierarchy and policies. | Sandbox projects sit under a managed enterprise sandbox folder (`parent.type: folder`). |
| `gcloud billing projects describe <EXISTING_PROJECT> --quiet` | Verify billing linkage pattern before creating the isolated MediBridge project. | Confirmed `billingEnabled: true` on the linked sandbox billing account (`<BILLING_ACCOUNT_ID>`). |
| `gcloud resource-manager folders describe <FOLDER_ID> --quiet` | Check whether direct CLI project creation under that folder is allowed by IAM. | Returned `PERMISSION_DENIED` (`resourcemanager.folders.get`) — confirms that in enterprise GCP organizations, new sandbox projects are provisioned through the org's approved self-service portal/tool rather than raw `gcloud projects create` under a restricted folder. |
| `which terraform` | Check whether Terraform CLI is already installed locally ahead of Module 4 (`infra/terraform/`). | Not installed yet (exit code `1`). Logged as a known prerequisite before Module 4. |

**Architectural Decision — Dedicated GCP Project:**
* **Decision:** Isolate MediBridge in its own dedicated GCP project (`medibridge-ai-agent`) paired with a separate `gcloud` named configuration (`medibridge-dev`).
* **Why (Production Cloud Architecture Principle):** A GCP Project is the primary **trust boundary, IAM blast-radius boundary, API quota boundary, and billing unit**. Keeping MediBridge in its own project prevents IAM drift across workloads, makes `terraform apply` / `terraform destroy` 100% self-contained, and cleanly attributes billing.

---

### Step 0.3 — Provisioning & Switching to the Dedicated MediBridge GCP Project (`medibridge-ai-agent`) ✅

**What we did & why:**
* Provisioned a brand-new GCP project `medibridge-ai-agent` (`lifecycleState: ACTIVE`, `billingEnabled: true`) under the organization's managed sandbox folder.
* Created a dedicated `gcloud` named configuration `[medibridge-dev]` so existing CLI profiles stay 100% untouched — switching between projects anytime is a single command (`gcloud config configurations activate <PROFILE>`).
* Updated Application Default Credentials (ADC) quota project to `medibridge-ai-agent` right after `gcloud config set project` printed the classic mismatch warning (`Your active project does not match the quota project in your local Application Default Credentials file`).
* Enabled **only** `aiplatform.googleapis.com` for Step 0 (following least-privilege / incremental enablement; remaining APIs like Cloud Run, Secret Manager, Firestore, Cloud Trace, Model Armor, and Discovery Engine will be added step-by-step and codified declaratively in Terraform `apis.tf` in Module 4).
* Created local gitignored `.env` from `.env.example` with `GCP_PROJECT_ID=medibridge-ai-agent`.

**Commands run & observed findings:**

| Command | Why We Ran It | Observed Result |
| :--- | :--- | :--- |
| `gcloud projects describe medibridge-ai-agent --quiet` | Verify the new project exists and is `ACTIVE`. | `projectId: medibridge-ai-agent`, `lifecycleState: ACTIVE`. |
| `gcloud billing projects describe medibridge-ai-agent --quiet` | Confirm billing is linked before enabling paid APIs like Vertex AI. | `billingEnabled: true`. |
| `gcloud config configurations create medibridge-dev --quiet` | Create an isolated CLI profile without mutating other project configs. | Created and activated `[medibridge-dev]`. |
| `gcloud config set account <GCP_ACCOUNT> --quiet` | Bind the authenticated user identity to `[medibridge-dev]`. | Updated `[core/account]`. |
| `gcloud config set project medibridge-ai-agent --quiet` | Set default project for CLI commands. | Updated `[core/project]`, and surfaced the expected **ADC quota-project mismatch warning**. |
| `gcloud config set compute/region us-central1 --quiet` | Align default regional compute/networking calls with `GCP_LOCATION=us-central1`. | Updated `[compute/region]`. |
| `gcloud auth application-default set-quota-project medibridge-ai-agent --quiet` | Align Python SDK / Terraform ADC quota & billing project with `medibridge-ai-agent` so API calls don't bill the old project. | Updated `~/.config/gcloud/application_default_credentials.json` (`Quota project "medibridge-ai-agent" was added to ADC`). |
| `gcloud config list` | Confirm all settings (and verify system context-aware / CA cert defaults were inherited cleanly). | Confirmed `[medibridge-dev]` active on `medibridge-ai-agent` (`us-central1`). |
| `gcloud services list --enabled --project=medibridge-ai-agent --quiet` | Audit baseline enabled APIs before turning anything on. | `artifactregistry`, `pubsub`, and `storage-api` were already enabled; `aiplatform.googleapis.com` was not yet enabled. |
| `gcloud services enable aiplatform.googleapis.com --project=medibridge-ai-agent --quiet` | Enable Vertex AI API for Step 0's `gemini-3.8-flash` + `gemini-embedding-001` smoke test. | Enabled `aiplatform.googleapis.com`. |

---

### Step 0.4 — Minimal Python Baseline & Live Vertex AI Smoke Test ✅

**What we did & why:**
* Added strictly Step 0's 4 Python packages to [`requirements.txt`](../requirements.txt) (`google-genai`, `python-dotenv`, `pytest`, `ruff`) and baseline test/lint config in [`pyproject.toml`](../pyproject.toml) — keeping dependencies lean and incremental per module.
* Installed into `.venv` (`google-genai 3.8.0`, `google-auth 2.63.4`, `pydantic 2.14.4`, `pytest 9.2.0`, `ruff 0.17.6`).
* Created [`scripts/00_verify_vertex.py`](../scripts/00_verify_vertex.py) to prove live ADC authentication against `medibridge-ai-agent` across both endpoints (`global` for `gemini-3.8-flash` and `us-central1` for `gemini-embedding-001` at 768-dim MRL).

**Step 0 Tool & Library Rationale (What Each Is For & Why We Chose It):**

| Tool / Library | What It Is For | Why We Chose It |
| :--- | :--- | :--- |
| `python3 -m venv .venv` | Isolated Python 3.13 dependency environment for this repo. | Built into Python (zero extra tooling); prevents version conflicts with system Python or other projects. |
| `google-genai` (`3.8.0`) | Official unified Python SDK for Gemini generation & Vertex AI embeddings. | Replaces legacy `vertexai.generative_models`; explicit `genai.Client(vertexai=True, ...)` objects let one process hit both `location="global"` (Gemini 3.8 Flash) and `location="us-central1"` (`gemini-embedding-001`) cleanly. |
| `python-dotenv` (`1.2.4`) | Reads local gitignored `.env` into `os.environ` at startup. | Enforces 12-Factor config locally while becoming a safe no-op in Cloud Run, where Terraform injects real env vars and Secret Manager mounts. |
| `pytest` (`9.2.0`) | Automated test runner for unit, security, ACL, and contract specs. | Industry-standard Python testing with concise assertions, fixtures, and `parametrize` — powers our `$0` offline CI gate. |
| `ruff` (`0.17.6`) | Static linter, unused-import/bug detector, and import sorter. | Single fast Rust tool replacing `flake8` + `isort` + `pyupgrade` (`E, F, I, UP, B` rules) with near-zero CI overhead. |
| `pyproject.toml` | Central metadata and tool config file (PEP 518/621). | Keeps `pytest` (`pythonpath`, `testpaths`) and `ruff` rules in one standard file instead of scattered `.ini`/`.cfg` dotfiles. |

**Commands run & observed findings:**

| Command | Why We Ran It | Observed Result |
| :--- | :--- | :--- |
| `.venv/bin/pip install -r requirements.txt` | Install minimal Step 0 serving & quality-gate packages inside isolated `.venv`. | Installed `google-genai 3.8.0`, `python-dotenv 1.2.4`, `pytest 9.2.0`, `ruff 0.17.6` cleanly. |
| `.venv/bin/ruff check scripts/` | Verify code formatting & lint baseline passes before executing. | `All checks passed!` |
| `.venv/bin/python scripts/00_verify_vertex.py` *(Attempt 1)* | Test live Vertex AI ADC auth, generation, and embeddings. | Hit `MutualTLSChannelError: Cert provider command returns non-zero status code -11` from local workstation endpoint-verification `apihelper` crash. |
| Added `GOOGLE_API_USE_CLIENT_CERTIFICATE=false` to local `.env` → re-ran `.venv/bin/python scripts/00_verify_vertex.py` | Bypass broken local workstation mTLS helper without modifying code or production Cloud Run behavior (`load_dotenv()` applies it before `genai.Client(...)`). | **Passed ✅** — `gemini-3.8-flash` (`global`, `27 in / 5 out` tokens) + `gemini-embedding-001` (`us-central1`, `768`-dim MRL vector). |

**Real Debugging & Engineering Lessons Captured in Step 0:**
1. **Workstation mTLS `SIGSEGV (-11)` vs. Production Hygiene:** On managed Linux workstations with Context-Aware Access, `google-auth` auto-invokes `/opt/google/endpoint-verification/bin/apihelper`, which can segfault (`-11`). Keeping `GOOGLE_API_USE_CLIENT_CERTIFICATE=false` strictly inside gitignored local `.env` fixes local dev without weakening production container defaults.
2. **Gemini 3.8 Thinking Token Budget:** With `max_output_tokens=150` and default `MEDIUM` thinking, `gemini-3.8-flash` returned a 5-token answer (`"To ensure authenticity and integrity"`) because internal thinking tokens share the output token cap. In Module 1's grounded synthesizer we should explicitly configure `thinking_level="LOW"` and budget `max_output_tokens` generously so clinical citations never truncate.

---

## Module 1 — Zero-Trust Multilingual Hybrid RAG (`services/rag_mcp`)

### Slice 1A — Contracts, Synthetic Clinical Corpus & `pytest` Specs ✅

**What we did & why:**
* Documented the full 5-stage RAG architecture, `.to_vertex_restricts()` mechanics, and Module 1 library rationale in [`docs/MODULE_1_RAG_DESIGN.md`](MODULE_1_RAG_DESIGN.md).
* Added strictly Module 1's 6 libraries to [`requirements.txt`](../requirements.txt) (`numpy`, `rank-bm25`, `pypdf`, `reportlab`, `fastmcp`, `google-cloud-discoveryengine`) and `VECTOR_BACKEND=local` to [`.env.example`](../.env.example) / local `.env`.
* Generated 6 reproducible, 100% Zero-PHI multi-column ES/PT/EN clinical & payer PDFs + `data/clinical_docs/manifest.json` via [`scripts/01_generate_clinical_pdfs.py`](../scripts/01_generate_clinical_pdfs.py) covering Journeys A, B, and D (including role-restricted `INT-COORD-MX-05` and tenant-restricted `TX-PAYER-06`).
* Implemented [`services/rag_mcp/models.py`](../services/rag_mcp/models.py) with inline architectural explanations (`CallerClaims`, `DocumentMetadata`, `DocumentChunk`, `RetrievedChunk`, `RagCitation`, `RagAnswer`) and verified all 14 contract & Zero-Trust ACL tests in [`tests/test_rag_models.py`](../tests/test_rag_models.py).

**Commands run & observed findings:**

| Command | Why We Ran It | Observed Result |
| :--- | :--- | :--- |
| `.venv/bin/pip install -r requirements.txt` | Install Module 1 RAG & FastMCP dependencies into `.venv`. | Installed `numpy 2.5.5`, `rank-bm25 0.2.2`, `pypdf 7.2.0`, `reportlab 5.1.3`, `fastmcp 4.2.6`, `google-cloud-discoveryengine 0.20.9`. |
| `.venv/bin/python scripts/01_generate_clinical_pdfs.py` | Generate the 6 synthetic ES/PT/EN multi-column PDFs + `manifest.json`. | Created all 6 PDFs + `data/clinical_docs/manifest.json`. |
| `.venv/bin/pytest tests/test_rag_models.py` *(Red baseline)* | Confirm TDD red baseline against the skeleton before implementation. | `14 failed in 0.30s` (clean `NotImplementedError` on all 7 TODOs). |
| `.venv/bin/ruff check scripts/ services/ tests/` | Enforce clean formatting & import hygiene on implemented models + tests. | `All checks passed!` |
| `.venv/bin/pytest -v tests/test_rag_models.py` *(Green pass)* | Verify Zero-Trust ACLs, `.to_vertex_restricts()`, manifest parsing, and fail-closed `RagAnswer` invariants. | **`14 passed in 0.18s`** ✅ |

---

### Slice 1B — Controlled A/B PDF Ingestion & Multilingual MRL Embeddings ✅

**What we did & why:**
* Implemented [`services/rag_mcp/ingestion.py`](../services/rag_mcp/ingestion.py) with thorough inline explanations covering:
  * **Baseline parser (`pypdf` fixed 380-char slices, 60-char overlap)** vs. **Production multimodal parser (`gemini-3.8-flash` on `global` with `response_schema=ParsedClinicalPdf` and `thinking_level="LOW"`)** preserving multi-column clinical/payer Markdown tables intact.
  * **Asymmetric MRL embeddings (`gemini-embedding-001` on `us-central1`, `RETRIEVAL_DOCUMENT` + `title`, `output_dimensionality=768`)** + NumPy **L2 normalization** (`||v||_2 == 1.0`) so fast dot product equals cosine similarity.
  * **Triple artifact export** to `.gitignored` `data/local_index/<mode>/`: `chunks.json`, `embeddings.npy`, and `vertex_datapoints.jsonl` carrying `chunk.to_vertex_restricts()`.
* Added 6 `$0` offline unit tests in [`tests/test_rag_ingestion.py`](../tests/test_rag_ingestion.py) verifying manifest loading, ACL inheritance across both parsers, zero-vector-safe L2 normalization, and Vertex AI JSONL `restricts` export.
* Ran live controlled A/B ingestion on `medibridge-ai-agent` across all 6 ES/PT/EN clinical PDFs.

**Commands run & observed findings:**

| Command | Why We Ran It | Observed Result |
| :--- | :--- | :--- |
| `.venv/bin/ruff check scripts/ services/ tests/` | Enforce clean lint & import ordering on `ingestion.py` and tests. | `All checks passed!` |
| `.venv/bin/pytest -v` | Run full offline `$0` test suite across Slices 1A & 1B. | **`20 passed in 1.53s`** ✅ |
| `.venv/bin/python -m services.rag_mcp.ingestion --mode both` | Build live A/B indexes (`fixed_baseline` vs. `structure_aware`) using Vertex AI on `medibridge-ai-agent`. | `fixed_baseline`: **20 fragmented slices `(20, 768)`**, L2 norm `1.0`; `structure_aware`: **9 intact sections `(9, 768)`** with preserved ES/PT/EN Markdown tables, L2 norm `1.0` ✅ |
