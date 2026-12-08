"""Slice 1B Offline Unit Tests ($0): A/B PDF Parsing, L2 Normalization & Vertex JSONL Export."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from services.rag_mcp.ingestion import (
    ParsedClinicalPdf,
    ParsedPdfSection,
    embed_chunks,
    l2_normalize,
    load_manifest,
    parse_pdf_fixed_baseline,
    parse_pdf_structure_aware,
    save_index_artifacts,
)
from services.rag_mcp.models import CallerClaims

CORPUS_DIR = Path("data/clinical_docs")


class _FakeLLMClient:
    """Offline double simulating `gemini-3.8-flash` structured JSON PDF parsing."""

    def __init__(self, sections: list[ParsedPdfSection]) -> None:
        self._payload = ParsedClinicalPdf(sections=sections).model_dump_json()
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def _generate_content(self, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(text=self._payload)


class _FakeEmbedClient:
    """Offline double returning deterministic 768-dim non-unit vectors to test normalization."""

    def __init__(self, dim: int = 768) -> None:
        self._dim = dim
        self.calls: list[dict[str, object]] = []
        self.models = SimpleNamespace(embed_content=self._embed_content)

    def _embed_content(self, **kwargs: object) -> SimpleNamespace:
        self.calls.append(kwargs)
        seed = len(self.calls)
        vec = [float((seed + i) % 11) + 0.5 for i in range(self._dim)]
        return SimpleNamespace(embeddings=[SimpleNamespace(values=vec)])


class TestManifestAndBaselineParsing:
    def test_load_manifest_reads_all_six_docs(self) -> None:
        docs = load_manifest(CORPUS_DIR / "manifest.json")
        assert len(docs) == 6
        assert {d.language for d in docs} == {"es", "pt", "en"}

    def test_fixed_baseline_preserves_zero_trust_acls_per_slice(self) -> None:
        docs = {d.doc_id: d for d in load_manifest(CORPUS_DIR / "manifest.json")}
        sop_meta = docs["INT-COORD-MX-05"]
        chunks = parse_pdf_fixed_baseline(CORPUS_DIR / sop_meta.filename, sop_meta, chunk_size=260)

        assert len(chunks) >= 2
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
        assert all(c.is_authorized_for(mx_patient) is False for c in chunks)
        assert all(c.is_authorized_for(mx_coord) is True for c in chunks)

    def test_fixed_baseline_rejects_invalid_overlap(self) -> None:
        docs = load_manifest(CORPUS_DIR / "manifest.json")
        with pytest.raises(ValueError, match="overlap"):
            parse_pdf_fixed_baseline(
                CORPUS_DIR / docs[0].filename,
                docs[0],
                chunk_size=100,
                overlap=100,
            )


class TestStructureAwareParsingAndEmbeddings:
    def test_structure_aware_stamps_manifest_acls_onto_multimodal_sections(self) -> None:
        docs = {d.doc_id: d for d in load_manifest(CORPUS_DIR / "manifest.json")}
        payer_meta = docs["MX-PAYER-GOLD-02"]
        fake_llm = _FakeLLMClient(
            sections=[
                ParsedPdfSection(
                    section_id="2.1",
                    section_title="Matriz de Beneficios (PLAN-GOLD-MX)",
                    page_number=1,
                    markdown_text=(
                        "| Codigo | Pre-Autorizacion |\n"
                        "| MRI-KNEE-CONTRAST | OBLIGATORIA |"
                    ),
                )
            ]
        )

        chunks = parse_pdf_structure_aware(
            CORPUS_DIR / payer_meta.filename,
            payer_meta,
            llm_client=fake_llm,
        )
        assert len(chunks) == 1
        assert chunks[0].chunk_id == "MX-PAYER-GOLD-02#s2.1"
        assert chunks[0].citation_tag() == "[MX-PAYER-GOLD-02 §2.1 p.1]"
        assert chunks[0].clinic_network_id == "CLINIC-CDMX-01"
        assert chunks[0].allowed_roles == ["patient", "coordinator"]
        assert "MRI-KNEE-CONTRAST" in chunks[0].text

    def test_l2_normalize_produces_unit_vectors_and_handles_zero_row(self) -> None:
        raw = np.array([[3.0, 4.0], [0.0, 0.0]], dtype=np.float32)
        normed = l2_normalize(raw)
        assert np.isclose(np.linalg.norm(normed[0]), 1.0, atol=1e-6)
        assert np.allclose(normed[0], np.array([0.6, 0.8], dtype=np.float32))
        assert not np.isnan(normed[1]).any()
        assert np.allclose(normed[1], np.array([0.0, 0.0], dtype=np.float32))

    def test_embed_and_save_artifacts_writes_vertex_restricts_jsonl(self, tmp_path: Path) -> None:
        docs = {d.doc_id: d for d in load_manifest(CORPUS_DIR / "manifest.json")}
        sop_meta = docs["INT-COORD-MX-05"]
        fake_llm = _FakeLLMClient(
            sections=[
                ParsedPdfSection(
                    section_id="5.1",
                    section_title="Reglas Internas",
                    page_number=1,
                    markdown_text="Codigo interno AUTH-OVERRIDE-900 solo coordinadores.",
                )
            ]
        )
        chunks = parse_pdf_structure_aware(
            CORPUS_DIR / sop_meta.filename,
            sop_meta,
            llm_client=fake_llm,
        )
        fake_embed = _FakeEmbedClient(dim=768)
        vectors = embed_chunks(chunks, embed_client=fake_embed, output_dim=768)

        assert vectors.shape == (1, 768)
        assert np.isclose(np.linalg.norm(vectors[0]), 1.0, atol=1e-6)

        paths = save_index_artifacts(tmp_path / "structure_aware", chunks, vectors)
        loaded_np = np.load(paths["embeddings_npy"])
        assert loaded_np.shape == (1, 768)

        jsonl_lines = paths["vertex_jsonl"].read_text(encoding="utf-8").strip().splitlines()
        assert len(jsonl_lines) == 1
        row = json.loads(jsonl_lines[0])
        assert row["id"] == "INT-COORD-MX-05#s5.1"
        assert len(row["embedding"]) == 768
        assert row["restricts"] == [
            {"namespace": "clinic_network_id", "allow": ["CLINIC-CDMX-01"]},
            {"namespace": "allowed_role", "allow": ["coordinator"]},
        ]
