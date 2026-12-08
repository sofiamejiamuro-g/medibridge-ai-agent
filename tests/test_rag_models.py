"""Slice 1A Failing Specs: Zero-Trust RAG Data & ACL Contracts (`services/rag_mcp/models.py`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from services.rag_mcp.models import (
    CallerClaims,
    DocumentChunk,
    DocumentMetadata,
    RagAnswer,
    RagCitation,
)

MANIFEST_PATH = Path("data/clinical_docs/manifest.json")


def _sample_chunk(
    *,
    doc_id: str = "BR-LAB-03",
    section_id: str = "3.1",
    page_number: int = 1,
    clinic_network_id: str = "CLINIC-SP-02",
    allowed_roles: list[str] | None = None,
    language: str = "pt",
    doc_type: str = "lab_prep",
) -> DocumentChunk:
    return DocumentChunk(
        chunk_id=f"{doc_id}#s{section_id}",
        doc_id=doc_id,
        section_id=section_id,
        section_title="Tabela de Jejum e Preparo",
        page_number=page_number,
        text="LAB-CBC-FASTING exige 12 horas de jejum obrigatorio.",
        clinic_network_id=clinic_network_id,
        allowed_roles=allowed_roles if allowed_roles is not None else ["patient", "coordinator"],
        language=language,
        doc_type=doc_type,
    )


class TestCallerClaims:
    def test_valid_patient_claims_strips_whitespace(self) -> None:
        claims = CallerClaims(
            subject_id="  PAT-1042  ",
            clinic_network_id=" CLINIC-CDMX-01 ",
            role="patient",
            insurance_plan_id="PLAN-GOLD-MX",
        )
        assert claims.subject_id == "PAT-1042"
        assert claims.clinic_network_id == "CLINIC-CDMX-01"
        assert claims.role == "patient"

    @pytest.mark.parametrize("bad_value", ["", "   "])
    def test_rejects_blank_subject_or_clinic(self, bad_value: str) -> None:
        with pytest.raises(ValidationError):
            CallerClaims(subject_id=bad_value, clinic_network_id="CLINIC-CDMX-01", role="patient")
        with pytest.raises(ValidationError):
            CallerClaims(subject_id="PAT-1042", clinic_network_id=bad_value, role="patient")

    def test_rejects_unknown_role(self) -> None:
        with pytest.raises(ValidationError):
            CallerClaims(
                subject_id="PAT-9999",
                clinic_network_id="CLINIC-CDMX-01",
                role="admin",  # type: ignore[arg-type]
            )

    def test_caller_to_vertex_restricts(self) -> None:
        claims = CallerClaims(
            subject_id="PAT-1042",
            clinic_network_id="CLINIC-CDMX-01",
            role="patient",
        )
        assert claims.to_vertex_restricts() == [
            {"namespace": "clinic_network_id", "allow": ["CLINIC-CDMX-01"]},
            {"namespace": "allowed_role", "allow": ["patient"]},
        ]


class TestDocumentMetadataAndManifest:
    def test_rejects_empty_allowed_roles(self) -> None:
        with pytest.raises(ValidationError):
            DocumentMetadata(
                doc_id="BAD-01",
                filename="bad.pdf",
                title="Missing ACL",
                clinic_network_id="CLINIC-CDMX-01",
                allowed_roles=[],
                language="es",
                doc_type="lab_prep",
            )

    def test_synthetic_manifest_parses_all_six_docs(self) -> None:
        assert MANIFEST_PATH.exists(), "Run scripts/01_generate_clinical_pdfs.py first"
        raw = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        docs = [DocumentMetadata.model_validate(entry) for entry in raw["documents"]]
        assert len(docs) == 6
        by_id = {d.doc_id: d for d in docs}
        assert by_id["INT-COORD-MX-05"].allowed_roles == ["coordinator"]
        assert by_id["TX-PAYER-06"].clinic_network_id == "CLINIC-TX-03"


class TestDocumentChunkZeroTrust:
    def test_same_clinic_and_allowed_role_is_authorized(self) -> None:
        chunk = _sample_chunk(
            clinic_network_id="CLINIC-SP-02",
            allowed_roles=["patient", "coordinator"],
        )
        patient = CallerClaims(
            subject_id="PAT-2001",
            clinic_network_id="CLINIC-SP-02",
            role="patient",
        )
        assert chunk.is_authorized_for(patient) is True

    def test_cross_clinic_access_is_denied_for_patient_and_coordinator(self) -> None:
        tx_chunk = _sample_chunk(
            doc_id="TX-PAYER-06",
            clinic_network_id="CLINIC-TX-03",
            allowed_roles=["patient", "coordinator"],
            language="en",
            doc_type="payer_coverage",
        )
        mx_patient = CallerClaims(
            subject_id="PAT-1042",
            clinic_network_id="CLINIC-CDMX-01",
            role="patient",
        )
        mx_coord = CallerClaims(
            subject_id="COORD-01",
            clinic_network_id="CLINIC-CDMX-01",
            role="coordinator",
        )
        assert tx_chunk.is_authorized_for(mx_patient) is False
        assert tx_chunk.is_authorized_for(mx_coord) is False

    def test_patient_cannot_access_coordinator_only_sop(self) -> None:
        sop_chunk = _sample_chunk(
            doc_id="INT-COORD-MX-05",
            section_id="5.1",
            clinic_network_id="CLINIC-CDMX-01",
            allowed_roles=["coordinator"],
            language="es",
            doc_type="internal_sop",
        )
        mx_patient = CallerClaims(
            subject_id="PAT-1042",
            clinic_network_id="CLINIC-CDMX-01",
            role="patient",
        )
        mx_coord = CallerClaims(
            subject_id="COORD-01",
            clinic_network_id="CLINIC-CDMX-01",
            role="coordinator",
        )
        assert sop_chunk.is_authorized_for(mx_patient) is False
        assert sop_chunk.is_authorized_for(mx_coord) is True

    def test_citation_tag_format(self) -> None:
        chunk = _sample_chunk(doc_id="BR-LAB-03", section_id="3.1", page_number=2)
        assert chunk.citation_tag() == "[BR-LAB-03 §3.1 p.2]"

    def test_chunk_to_vertex_restricts(self) -> None:
        chunk = _sample_chunk(
            doc_id="INT-COORD-MX-05",
            clinic_network_id="CLINIC-CDMX-01",
            allowed_roles=["coordinator"],
        )
        assert chunk.to_vertex_restricts() == [
            {"namespace": "clinic_network_id", "allow": ["CLINIC-CDMX-01"]},
            {"namespace": "allowed_role", "allow": ["coordinator"]},
        ]


class TestRagAnswerFailClosedInvariants:
    def test_grounded_answer_requires_grounded_true_and_citations(self) -> None:
        cite = RagCitation(
            doc_id="BR-LAB-03",
            chunk_id="BR-LAB-03#s3.1",
            section_id="3.1",
            page_number=1,
            citation_tag="[BR-LAB-03 §3.1 p.1]",
        )
        ok = RagAnswer(
            answer="Sim, exige jejum de 12 horas [BR-LAB-03 §3.1 p.1].",
            grounded=True,
            status="GROUNDED",
            citations=[cite],
            retrieved_chunk_ids=["BR-LAB-03#s3.1"],
            language="pt",
        )
        assert ok.grounded is True

        # Missing citations on GROUNDED must fail validation
        with pytest.raises(ValidationError):
            RagAnswer(
                answer="Hallucinated claim without citation",
                grounded=True,
                status="GROUNDED",
                citations=[],
                language="pt",
            )

        # GROUNDED with grounded=False must fail validation
        with pytest.raises(ValidationError):
            RagAnswer(
                answer="Contradictory flags",
                grounded=False,
                status="GROUNDED",
                citations=[cite],
                language="pt",
            )

    def test_insufficient_evidence_requires_grounded_false_and_no_citations(self) -> None:
        abstain = RagAnswer(
            answer="No hay evidencia autorizada disponible para responder esta consulta.",
            grounded=False,
            status="INSUFFICIENT_EVIDENCE",
            citations=[],
            language="es",
        )
        assert abstain.grounded is False

        with pytest.raises(ValidationError):
            RagAnswer(
                answer="Should not claim grounded when insufficient",
                grounded=True,
                status="INSUFFICIENT_EVIDENCE",
                citations=[],
                language="es",
            )
