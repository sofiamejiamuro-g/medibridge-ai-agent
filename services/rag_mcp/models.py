"""Module 1 — Slice 1A: Zero-Trust RAG Data & ACL Contracts.

Why this file exists (Contract-First Design):
    Every microservice boundary in MediBridge starts with strict Pydantic v2 models.
    By encoding security badges (`clinic_network_id`, `allowed_roles`) and fail-closed
    rules directly in the data contracts:
      1. Invalid or missing ACL metadata fails fast at load/request time instead of
         silently leaking data downstream.
      2. Local offline retrieval (`is_authorized_for`) and live GCP Vertex AI Vector
         Search (`to_vertex_restricts`) share ONE single source of truth — preventing
         security drift between local `$0` tests and production cloud deployments.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# Literal type aliases restrict values at runtime via Pydantic so typo'd or spoofed
# values (like role="admin") are immediately rejected with a ValidationError.
ClinicRole = Literal["patient", "coordinator"]
SupportedLanguage = Literal["es", "pt", "en"]
DocumentType = Literal["lab_prep", "payer_coverage", "internal_sop"]
VectorBackend = Literal["local", "vertex_vector_search"]
AnswerStatus = Literal["GROUNDED", "INSUFFICIENT_EVIDENCE"]


class CallerClaims(BaseModel):
    """Verified identity claims for Zero-Trust retrieval.

    Security principle:
        Claims MUST come from verified auth context (ContextVar locally, or a
        cryptographically verified RS256 OBO JWT over HTTP in Module 2+) — NEVER
        from free-text arguments chosen by the LLM.
    """

    subject_id: str = Field(..., description="Synthetic user ID, e.g. PAT-1042 or COORD-MX-07")
    clinic_network_id: str = Field(
        ..., description="Tenant boundary, e.g. CLINIC-CDMX-01, CLINIC-SP-02, CLINIC-TX-03"
    )
    role: ClinicRole = Field(..., description="Access role: patient or coordinator")
    insurance_plan_id: str | None = Field(
        default=None, description="Optional payer plan hint, e.g. PLAN-GOLD-MX"
    )

    @field_validator("subject_id", "clinic_network_id")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        """Normalize whitespace and reject empty tenant/subject identifiers.

        Why: A blank clinic_network_id ("   ") could accidentally match malformed data
        or create ambiguous audit logs; normalizing once at the boundary keeps every
        downstream equality check deterministic.
        """
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Identifier must not be blank or whitespace-only")
        return cleaned

    def to_vertex_restricts(self) -> list[dict[str, Any]]:
        """Build Vertex AI Vector Search query-time `restricts`.

        How Vertex AI Vector Search evaluates restricts server-side (BEFORE scoring):
          - Different namespaces are AND-ed (`clinic_network_id` AND `allowed_role`).
          - Values inside one `allow` list are OR-ed.
        Sending both namespaces ensures Google's ANN index only searches vectors
        belonging to this caller's clinic network AND matching this caller's role.
        """
        return [
            {"namespace": "clinic_network_id", "allow": [self.clinic_network_id]},
            {"namespace": "allowed_role", "allow": [self.role]},
        ]


class DocumentMetadata(BaseModel):
    """Externalized ACL & catalog metadata for one clinical/payer PDF in manifest.json.

    Why ACLs live here instead of inside PDF text:
        Unstructured text inside a PDF ("CONFIDENTIAL") cannot be enforced by a vector
        or BM25 index. Externalizing ACLs in manifest.json (or a synced IdP/GCS catalog
        in production) guarantees deterministic pre-retrieval filtering.
    """

    doc_id: str
    filename: str
    title: str
    clinic_network_id: str
    allowed_roles: list[ClinicRole]
    language: SupportedLanguage
    doc_type: DocumentType
    insurance_plans: list[str] = Field(default_factory=lambda: ["ALL"])

    @field_validator("allowed_roles")
    @classmethod
    def _require_non_empty_roles(cls, value: list[ClinicRole]) -> list[ClinicRole]:
        """Fail fast if a document entry omits allowed_roles (zero ambiguous ACLs)."""
        if not value:
            raise ValueError("DocumentMetadata.allowed_roles must contain at least one role")
        return value


class DocumentChunk(BaseModel):
    """Single indexed chunk carrying full citation provenance and mandatory ACL badges.

    Every chunk inherits its parent PDF's `clinic_network_id` and `allowed_roles` so
    authorization can be enforced directly at chunk level during retrieval.
    """

    chunk_id: str
    doc_id: str
    section_id: str
    section_title: str
    page_number: int = Field(..., ge=1)
    text: str
    clinic_network_id: str
    allowed_roles: list[ClinicRole]
    language: SupportedLanguage
    doc_type: DocumentType
    insurance_plans: list[str] = Field(default_factory=lambda: ["ALL"])

    def is_authorized_for(self, claims: CallerClaims) -> bool:
        """Zero-Trust pre-filter predicate used by local NumPy & BM25 retrieval.

        Enforces BOTH boundaries simultaneously:
          1. Tenant isolation: caller's `clinic_network_id` must match this chunk's clinic.
             (Even a Mexico coordinator is blocked from reading Texas clinic documents.)
          2. Role isolation: caller's `role` must be explicitly listed in `allowed_roles`.
             (Patients are blocked from reading coordinator-only internal SOPs.)
        """
        same_clinic = self.clinic_network_id == claims.clinic_network_id
        role_allowed = claims.role in self.allowed_roles
        return same_clinic and role_allowed

    def citation_tag(self) -> str:
        """Return canonical verbatim citation tag: '[DOC_ID §SECTION_ID p.PAGE]'.

        Standardizing one format lets Gate 2 (post-LLM citation verifier) and automated
        eval tests verify provenance deterministically without fragile string heuristics.
        """
        return f"[{self.doc_id} §{self.section_id} p.{self.page_number}]"

    def to_vertex_restricts(self) -> list[dict[str, Any]]:
        """Build Vertex AI Vector Search index-time `restricts` for `vertex_datapoints.jsonl`.

        Mirrors `CallerClaims.to_vertex_restricts()` using the exact same namespace names
        (`clinic_network_id`, `allowed_role`) so offline tests and live GCP stay in lockstep.
        """
        return [
            {"namespace": "clinic_network_id", "allow": [self.clinic_network_id]},
            {"namespace": "allowed_role", "allow": list(self.allowed_roles)},
        ]


class RetrievedChunk(BaseModel):
    """Chunk annotated with scores from each stage of the 5-stage Hybrid RAG pipeline.

    Keeping per-stage scores (`dense_score`, `bm25_score`, `rrf_score`, `rerank_score`)
    makes ablation benchmarks and debugging transparent (e.g., seeing whether BM25 or
    the cross-encoder reranker promoted a procedure code to #1).
    """

    chunk: DocumentChunk
    dense_score: float = 0.0
    bm25_score: float = 0.0
    rrf_score: float = 0.0
    rerank_score: float | None = None


class RagCitation(BaseModel):
    """One verified verbatim source citation returned alongside a grounded answer."""

    doc_id: str
    chunk_id: str
    section_id: str
    page_number: int = Field(..., ge=1)
    citation_tag: str


class RagAnswer(BaseModel):
    """Fail-closed synthesis response contract enforced at the Pydantic boundary.

    Why `@model_validator(mode="after")` matters here:
        In clinical and insurance domains, returning `status="GROUNDED"` without any
        citations (or claiming `grounded=True` on insufficient evidence) is a safety bug.
        Validating these cross-field invariants inside Pydantic makes invalid states
        impossible to construct anywhere in the codebase.
    """

    answer: str
    grounded: bool
    status: AnswerStatus
    citations: list[RagCitation] = Field(default_factory=list)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)
    language: SupportedLanguage = "es"
    prompt_tokens: int = 0
    output_tokens: int = 0

    @model_validator(mode="after")
    def _enforce_fail_closed_invariants(self) -> RagAnswer:
        """Guarantee strict consistency between `status`, `grounded`, and `citations`."""
        if self.status == "GROUNDED":
            if not self.grounded:
                raise ValueError("GROUNDED answers must set grounded=True")
            if not self.citations:
                raise ValueError("GROUNDED answers must include at least one verified citation")
        elif self.status == "INSUFFICIENT_EVIDENCE":
            if self.grounded:
                raise ValueError("INSUFFICIENT_EVIDENCE answers must set grounded=False")
            if self.citations:
                raise ValueError("INSUFFICIENT_EVIDENCE answers must not include citations")
        return self
