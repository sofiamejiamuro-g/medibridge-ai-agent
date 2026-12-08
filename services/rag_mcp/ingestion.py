"""Module 1 — Slice 1B: Controlled A/B PDF Ingestion & Multilingual MRL Embeddings.

Why this file exists (Controlled A/B Ingestion):
    Healthcare clinical prep and payer PDFs rely heavily on multi-column tables
    (Procedure Code | Fasting Window | Contrast Rule | Prior-Auth?). Naive fixed-size
    character slicing (`pypdf`) frequently splits rows in half, detaching a procedure
    code from its fasting window or prior-auth flag.

    This module runs TWO ingestion pipelines over the EXACT same 6 PDFs and the EXACT
    same `gemini-embedding-001` model so Slice 1C/1D benchmarks can measure chunking
    lift scientifically without confounding variables:
      1. `fixed_baseline/`   -> `pypdf` plain text + fixed 380-char overlapping slices.
      2. `structure_aware/`  -> `gemini-3.8-flash` multimodal PDF parsing with strict
                                Pydantic `response_schema` preserving full Markdown tables.

    Both pipelines stamp every `DocumentChunk` with externalized Zero-Trust ACLs from
    `manifest.json` and export 3 artifacts:
      - `chunks.json`             (chunk text, provenance & ACL metadata)
      - `embeddings.npy`          (L2-normalized float32 matrix for $0 local search)
      - `vertex_datapoints.jsonl` (Vertex AI Vector Search batch upload with `restricts`)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Literal

import numpy as np
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from pypdf import PdfReader

from services.rag_mcp.models import DocumentChunk, DocumentMetadata

DEFAULT_CORPUS_DIR = Path("data/clinical_docs")
DEFAULT_INDEX_ROOT = Path("data/local_index")
DEFAULT_EMBEDDING_DIM = 768

IngestionMode = Literal["fixed_baseline", "structure_aware", "both"]


# ---------------------------------------------------------------------------
# 1. CONSTRAINED LLM OUTPUT SCHEMA (Multimodal PDF Parsing Contract)
# ---------------------------------------------------------------------------


class ParsedPdfSection(BaseModel):
    """One logical clinical/payer section extracted intact by Gemini multimodal parsing."""

    section_id: str = Field(..., description="Section number from heading, e.g. '1.1' or '2.1'")
    section_title: str = Field(..., description="Heading text of the section")
    page_number: int = Field(..., ge=1, description="1-based page number where section starts")
    markdown_text: str = Field(
        ...,
        description=(
            "Full section prose AND any tables preserved intact as Markdown tables "
            "(never omit procedure codes, fasting hours, copays, or prior-auth flags)."
        ),
    )


class ParsedClinicalPdf(BaseModel):
    """Top-level response_schema passed to `gemini-3.8-flash` for constrained JSON decoding."""

    sections: list[ParsedPdfSection]


# ---------------------------------------------------------------------------
# 2. MANIFEST LOADER & ZERO-TRUST METADATA PROPAGATION
# ---------------------------------------------------------------------------


def load_manifest(manifest_path: Path) -> list[DocumentMetadata]:
    """Load and validate externalized PDF ACL metadata from `manifest.json`.

    Why: Validation happens up front via `DocumentMetadata` so any entry missing
    `allowed_roles` or using an unsupported language fails immediately before
    embedding spend occurs.
    """
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    return [DocumentMetadata.model_validate(entry) for entry in raw["documents"]]


# ---------------------------------------------------------------------------
# 3. PARSER A — NAIVE BASELINE (`pypdf` Fixed-Character Overlapping Slices)
# ---------------------------------------------------------------------------


def parse_pdf_fixed_baseline(
    pdf_path: Path,
    meta: DocumentMetadata,
    *,
    chunk_size: int = 380,
    overlap: int = 60,
) -> list[DocumentChunk]:
    """Extract raw text with `pypdf` and slice into fixed-character windows.

    Why we keep this baseline:
        Provides an honest control group showing what happens when a PDF table is
        flattened into raw text and sliced mechanically every 380 characters. Even in
        the baseline, every slice still inherits strict ACL metadata from `manifest.json`
        so Zero-Trust isolation holds identically across both A/B arms.
    """
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")

    reader = PdfReader(str(pdf_path))
    chunks: list[DocumentChunk] = []
    step = chunk_size - overlap

    for page_idx, page in enumerate(reader.pages, start=1):
        text = " ".join((page.extract_text() or "").split())
        if not text:
            continue

        slice_idx = 1
        for start in range(0, len(text), step):
            snippet = text[start : start + chunk_size].strip()
            if not snippet:
                continue
            section_id = f"p{page_idx}.{slice_idx}"
            chunks.append(
                DocumentChunk(
                    chunk_id=f"{meta.doc_id}#fixed-{section_id}",
                    doc_id=meta.doc_id,
                    section_id=section_id,
                    section_title=f"{meta.title} (Page {page_idx}, Slice {slice_idx})",
                    page_number=page_idx,
                    text=snippet,
                    clinic_network_id=meta.clinic_network_id,
                    allowed_roles=list(meta.allowed_roles),
                    language=meta.language,
                    doc_type=meta.doc_type,
                    insurance_plans=list(meta.insurance_plans),
                )
            )
            slice_idx += 1
            if start + chunk_size >= len(text):
                break

    return chunks


# ---------------------------------------------------------------------------
# 4. PARSER B — STRUCTURE-AWARE MULTIMODAL PARSER (Gemini 3.8 Flash)
# ---------------------------------------------------------------------------


_MULTIMODAL_PARSE_PROMPT = """You are a clinical document parser for a healthcare clinic network.
Read the attached PDF carefully and extract EVERY numbered section intact.

Strict requirements:
1. Preserve the exact original language (Spanish, Portuguese, or English) — do NOT translate.
2. Convert every multi-column table into a clean Markdown table inside its owning section so
   every row keeps its Procedure Code, Fasting Hours, Coverage/Copay, and Prior-Auth rule intact.
3. Preserve all exact codes verbatim (e.g., MRI-KNEE-CONTRAST, LAB-CBC-FASTING, PLAN-GOLD-MX,
   PLAN-BASICO-BR, PLAN-PRIME-US, AUTH-OVERRIDE-900, TX-DEDUCT-1500, CLINIC-CDMX-01).
4. Use the exact numeric section_id from each heading (e.g., "1.1", "2.1", "3.1").
5. Do not invent or omit any facts.
"""


def parse_pdf_structure_aware(
    pdf_path: Path,
    meta: DocumentMetadata,
    llm_client: Any,
    model: str = "gemini-3.8-flash",
) -> list[DocumentChunk]:
    """Parse a clinical/payer PDF multimodally so tables stay intact within one section chunk.

    Why this beats plain text extraction:
        Sending native PDF bytes to `gemini-3.8-flash` (with `response_schema=ParsedClinicalPdf`)
        lets the model inspect visual table layout directly and output valid structured JSON.
        We also explicitly set `thinking_level="LOW"` + `max_output_tokens=4096` (applying our
        Step 0 lesson so internal thinking tokens never truncate long clinical tables).
    """
    pdf_bytes = pdf_path.read_bytes()
    response = llm_client.models.generate_content(
        model=model,
        contents=[
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            _MULTIMODAL_PARSE_PROMPT,
        ],
        config=types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=4096,
            response_mime_type="application/json",
            response_schema=ParsedClinicalPdf,
            thinking_config=types.ThinkingConfig(thinking_level="LOW"),
        ),
    )

    parsed = ParsedClinicalPdf.model_validate_json(response.text)
    chunks: list[DocumentChunk] = []
    for idx, sec in enumerate(parsed.sections, start=1):
        sec_id = sec.section_id.strip() or f"{sec.page_number}.{idx}"
        # Stamp every multimodal chunk with externalized ACLs from manifest.json
        chunks.append(
            DocumentChunk(
                chunk_id=f"{meta.doc_id}#s{sec_id}",
                doc_id=meta.doc_id,
                section_id=sec_id,
                section_title=sec.section_title.strip(),
                page_number=sec.page_number,
                text=sec.markdown_text.strip(),
                clinic_network_id=meta.clinic_network_id,
                allowed_roles=list(meta.allowed_roles),
                language=meta.language,
                doc_type=meta.doc_type,
                insurance_plans=list(meta.insurance_plans),
            )
        )
    return chunks


# ---------------------------------------------------------------------------
# 5. MULTILINGUAL MRL EMBEDDINGS & L2 NORMALIZATION
# ---------------------------------------------------------------------------


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """Scale each row vector to unit L2 length (`||v||_2 == 1.0`) as `float32`.

    Why L2 normalization matters:
        Once stored document vectors AND online query vectors have unit norm, a single
        matrix dot product (`embeddings @ query_vec`) is mathematically identical to
        exact cosine similarity — matching Vertex AI Vector Search `DOT_PRODUCT_DISTANCE`.
    """
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm > 0.0 else arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe_norms = np.where(norms == 0.0, 1.0, norms)
    return (arr / safe_norms).astype(np.float32)


def embed_chunks(
    chunks: list[DocumentChunk],
    embed_client: Any,
    *,
    embedding_model: str = "gemini-embedding-001",
    output_dim: int = DEFAULT_EMBEDDING_DIM,
) -> np.ndarray:
    """Embed document chunks with `gemini-embedding-001` (asymmetric MRL 768d, L2-normalized).

    Why these exact parameters:
      - `task_type="RETRIEVAL_DOCUMENT"` + `title`: asymmetric document-side representation
        paired with `RETRIEVAL_QUERY` at online search time.
      - `output_dimensionality=768`: Matryoshka Representation Learning (MRL) cuts storage
        and Vector Search memory ~4x vs. full 3,072 dims while retaining multilingual recall.
    """
    if not chunks:
        return np.zeros((0, output_dim), dtype=np.float32)

    raw_vectors: list[list[float]] = []
    for chunk in chunks:
        resp = embed_client.models.embed_content(
            model=embedding_model,
            contents=chunk.text,
            config=types.EmbedContentConfig(
                task_type="RETRIEVAL_DOCUMENT",
                title=f"{chunk.doc_id} - {chunk.section_title}",
                output_dimensionality=output_dim,
            ),
        )
        raw_vectors.append(resp.embeddings[0].values)

    return l2_normalize(np.asarray(raw_vectors, dtype=np.float32))


# ---------------------------------------------------------------------------
# 6. ARTIFACT WRITER (Local $0 NumPy + Vertex AI Vector Search JSONL)
# ---------------------------------------------------------------------------


def save_index_artifacts(
    output_dir: Path,
    chunks: list[DocumentChunk],
    embeddings: np.ndarray,
) -> dict[str, Path]:
    """Persist local index artifacts AND Vertex AI Vector Search JSONL with `restricts`.

    Why we export all 3 files together:
      1. `chunks.json`             -> Human-readable chunk store for BM25 & citation hydration.
      2. `embeddings.npy`          -> Fast memory-mapped float32 matrix for $0 local search.
      3. `vertex_datapoints.jsonl` -> Exact batch-upload format for GCP Vertex AI Vector Search,
                                      carrying `chunk.to_vertex_restricts()` server-side ACLs.
    """
    if len(chunks) != len(embeddings):
        raise ValueError(
            f"Chunk count ({len(chunks)}) does not match embedding rows ({len(embeddings)})"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    normalized = l2_normalize(embeddings)

    chunks_path = output_dir / "chunks.json"
    chunks_path.write_text(
        json.dumps([c.model_dump() for c in chunks], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    embeddings_path = output_dir / "embeddings.npy"
    np.save(embeddings_path, normalized)

    jsonl_path = output_dir / "vertex_datapoints.jsonl"
    lines = [
        json.dumps(
            {
                "id": chunk.chunk_id,
                "embedding": [round(float(x), 7) for x in vec],
                "restricts": chunk.to_vertex_restricts(),
            },
            ensure_ascii=False,
        )
        for chunk, vec in zip(chunks, normalized, strict=True)
    ]
    jsonl_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    return {
        "chunks_json": chunks_path,
        "embeddings_npy": embeddings_path,
        "vertex_jsonl": jsonl_path,
    }


# ---------------------------------------------------------------------------
# 7. ORCHESTRATION & CLI ENTRY POINT
# ---------------------------------------------------------------------------


def run_ingestion(
    *,
    mode: IngestionMode = "both",
    corpus_dir: Path = DEFAULT_CORPUS_DIR,
    index_root: Path = DEFAULT_INDEX_ROOT,
    llm_client: Any,
    embed_client: Any,
    flash_model: str = "gemini-3.8-flash",
    embedding_model: str = "gemini-embedding-001",
    output_dim: int = DEFAULT_EMBEDDING_DIM,
) -> dict[str, dict[str, Any]]:
    """Run controlled A/B ingestion over all PDFs listed in `manifest.json`."""
    docs = load_manifest(corpus_dir / "manifest.json")
    modes_to_run = ["fixed_baseline", "structure_aware"] if mode == "both" else [mode]
    summary: dict[str, dict[str, Any]] = {}

    for active_mode in modes_to_run:
        all_chunks: list[DocumentChunk] = []
        for meta in docs:
            pdf_path = corpus_dir / meta.filename
            if active_mode == "fixed_baseline":
                doc_chunks = parse_pdf_fixed_baseline(pdf_path, meta)
            else:
                doc_chunks = parse_pdf_structure_aware(
                    pdf_path, meta, llm_client=llm_client, model=flash_model
                )
            all_chunks.extend(doc_chunks)

        embeddings = embed_chunks(
            all_chunks,
            embed_client=embed_client,
            embedding_model=embedding_model,
            output_dim=output_dim,
        )
        artifacts = save_index_artifacts(index_root / active_mode, all_chunks, embeddings)
        norms = np.linalg.norm(embeddings, axis=1) if len(embeddings) else np.array([0.0])

        summary[active_mode] = {
            "documents": len(docs),
            "chunks": len(all_chunks),
            "embedding_shape": tuple(embeddings.shape),
            "min_l2_norm": round(float(norms.min()), 6),
            "max_l2_norm": round(float(norms.max()), 6),
            "artifacts": {k: str(v) for k, v in artifacts.items()},
        }

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="MediBridge Module 1 — Controlled A/B PDF Ingestion & MRL Embedding Pipeline"
    )
    parser.add_argument(
        "--mode",
        choices=["both", "fixed_baseline", "structure_aware"],
        default="both",
        help="Which ingestion arm(s) to build (default: both for A/B benchmarking).",
    )
    args = parser.parse_args()

    load_dotenv()
    project_id = os.environ["GCP_PROJECT_ID"]
    llm_location = os.environ.get("GCP_LLM_LOCATION", "global")
    regional_location = os.environ.get("GCP_LOCATION", "us-central1")
    flash_model = os.environ.get("GEMINI_FLASH_MODEL", "gemini-3.8-flash")
    embedding_model = os.environ.get("EMBEDDING_MODEL", "gemini-embedding-001")

    # Dual genai.Client pattern: global LLM parsing + regional us-central1 embeddings
    llm_client = genai.Client(vertexai=True, project=project_id, location=llm_location)
    embed_client = genai.Client(vertexai=True, project=project_id, location=regional_location)

    print(
        f"Running MediBridge ingestion (mode={args.mode}, project={project_id}, "
        f"llm={flash_model}@{llm_location}, embed={embedding_model}@{regional_location})..."
    )
    summary = run_ingestion(
        mode=args.mode,
        llm_client=llm_client,
        embed_client=embed_client,
        flash_model=flash_model,
        embedding_model=embedding_model,
    )
    print(json.dumps(summary, indent=2))
    print("\n✅ Ingestion artifacts generated cleanly!")


if __name__ == "__main__":
    main()
