"""Slice 1A: Generate 6 synthetic Zero-PHI ES/PT/EN clinical & payer PDFs + manifest.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

OUTPUT_DIR = Path("data/clinical_docs")

CORPUS_SPEC: list[dict[str, Any]] = [
    {
        "doc_id": "MX-LAB-01",
        "filename": "MX-LAB-01_guia_preparacion_estudios.pdf",
        "title": "Guia de Preparacion para Estudios Diagnosticos - Red SaludNova Mexico",
        "clinic_network_id": "CLINIC-CDMX-01",
        "allowed_roles": ["patient", "coordinator"],
        "language": "es",
        "doc_type": "lab_prep",
        "insurance_plans": ["ALL"],
        "sections": [
            {
                "section_id": "1.1",
                "heading": "1.1 Protocolo General de Estudios de Imagen y Laboratorio",
                "paragraphs": [
                    "Todos los pacientes de Red SaludNova Mexico (CLINIC-CDMX-01) deben llegar "
                    "20 minutos antes de su cita con identificacion oficial y orden medica.",
                    "Ante sintomas agudos de emergencia (dolor de pecho, dificultad respiratoria "
                    "severa o perdida de conciencia), acudir de inmediato a urgencias; los canales "
                    "de mensajeria no sustituyen atencion medica de emergencia.",
                ],
                "table": [
                    ["Codigo", "Estudio", "Ayuno Requerido", "Requisitos Clave"],
                    [
                        "MRI-KNEE-CONTRAST",
                        "Resonancia de Rodilla con Contraste",
                        "4 horas de ayuno solido",
                        "Creatinina serica < 30 dias; retirar metales; hidratacion posterior.",
                    ],
                    [
                        "LAB-CBC-FASTING",
                        "Biometria Hematica y Perfil Lipidico",
                        "8 a 12 horas de ayuno",
                        "Agua simple permitida; evitar alcohol 24 horas antes.",
                    ],
                    [
                        "US-ABDOMEN-01",
                        "Ultrasonido Abdominal Completo",
                        "6 horas de ayuno estricto",
                        "No fumar ni masticar chicle antes del estudio.",
                    ],
                ],
            },
            {
                "section_id": "1.2",
                "heading": "1.2 Instrucciones Especificas para Medio de Contraste (Gadolinio)",
                "paragraphs": [
                    "Para resonancias con medio de contraste (MRI-KNEE-CONTRAST), el paciente debe "
                    "mantener ayuno de 4 horas de alimentos solidos. Puede tomar medicamentos de "
                    "presion arterial con un pequeno sorbo de agua simple.",
                    "Si el paciente cuenta con antecedentes de alergia previa al gadolinio o tasa "
                    "de filtracion glomerular menor a 45 mL/min, requiere validacion de enfermeria "
                    "antes de confirmar el turno.",
                ],
            },
        ],
    },
    {
        "doc_id": "MX-PAYER-GOLD-02",
        "filename": "MX-PAYER-GOLD-02_cobertura_plan_gold_mx.pdf",
        "title": "Tabla de Cobertura y Pre-Autorizacion - Poliza PLAN-GOLD-MX",
        "clinic_network_id": "CLINIC-CDMX-01",
        "allowed_roles": ["patient", "coordinator"],
        "language": "es",
        "doc_type": "payer_coverage",
        "insurance_plans": ["PLAN-GOLD-MX"],
        "sections": [
            {
                "section_id": "2.1",
                "heading": "2.1 Matriz de Beneficios y Pre-Autorizacion (PLAN-GOLD-MX)",
                "paragraphs": [
                    "La poliza PLAN-GOLD-MX cubre estudios diagnosticos en red dentro de "
                    "CLINIC-CDMX-01 conforme a la siguiente tabla oficial de copagos y requisitos "
                    "de pre-autorizacion clinica.",
                ],
                "table": [
                    ["Codigo", "Cobertura", "Copago MXN", "Pre-Autorizacion"],
                    [
                        "MRI-KNEE-CONTRAST",
                        "90% en red (incluye contraste)",
                        "$450 MXN",
                        "OBLIGATORIA (ticket #PA, SLA 24h habiles)",
                    ],
                    [
                        "MRI-KNEE-PLAIN",
                        "90% en red (sin contraste)",
                        "$300 MXN",
                        "NO requerida en red",
                    ],
                    [
                        "LAB-CBC-FASTING",
                        "100% en red",
                        "$0 MXN",
                        "NO requerida",
                    ],
                    [
                        "CONS-CARDIO",
                        "85% en red",
                        "$300 MXN",
                        "NO requerida para primera consulta",
                    ],
                ],
            },
            {
                "section_id": "2.2",
                "heading": "2.2 Proceso de Aprobacion Asincrona de Pre-Autorizacion (#PA)",
                "paragraphs": [
                    "Todo estudio marcado como pre-autorizacion OBLIGATORIA genera un folio "
                    "temporal #PA que debe ser revisado y aprobado por un coordinador clinico "
                    "antes de emitir la confirmacion definitiva del horario.",
                    "Mientras el folio #PA se encuentra pendiente, la cita no se cobra ni se "
                    "duplica; una vez aprobada, el paciente recibe la confirmacion por WhatsApp "
                    "con las indicaciones de ayuno aplicables.",
                ],
            },
        ],
    },
    {
        "doc_id": "BR-LAB-03",
        "filename": "BR-LAB-03_protocolo_preparo_exames_sp.pdf",
        "title": "Protocolo de Preparo de Exames e Cobertura - Rede SaudeNova Sao Paulo",
        "clinic_network_id": "CLINIC-SP-02",
        "allowed_roles": ["patient", "coordinator"],
        "language": "pt",
        "doc_type": "lab_prep",
        "insurance_plans": ["ALL", "PLAN-BASICO-BR"],
        "sections": [
            {
                "section_id": "3.1",
                "heading": "3.1 Tabela de Jejum e Preparo - Coleta Laboratorial e Imagem",
                "paragraphs": [
                    "Este protocolo aplica-se exclusivamente as unidades da Rede SaudeNova Sao "
                    "Paulo (CLINIC-SP-02). A coleta de sangue matinal funciona das 06:30 as 10:30.",
                ],
                "table": [
                    ["Codigo", "Exame", "Jejum Obrigatorio", "Cobertura PLAN-BASICO-BR"],
                    [
                        "LAB-CBC-FASTING",
                        "Coleta de Sangue (Glicemia e Perfil Lipidico)",
                        "12 horas de jejum obrigatorio; agua pura permitida",
                        "100% coberto sem pre-autorizacao",
                    ],
                    [
                        "MRI-KNEE-CONTRAST",
                        "Ressonancia de Joelho com Contraste",
                        "4 horas de jejum; creatinina recente (< 30 dias)",
                        "Requer pre-autorizacao clinica (#PA)",
                    ],
                    [
                        "CONS-CARDIO",
                        "Consulta Cardiologia Ambulatorial",
                        "Sem jejum necessario",
                        "Coberto em rede com coparticipacao R$60",
                    ],
                ],
            },
            {
                "section_id": "3.2",
                "heading": "3.2 Orientacoes Complementares para Coleta de Sangue",
                "paragraphs": [
                    "Para LAB-CBC-FASTING, suspender bebidas alcoolicas por 24 horas e exercicios "
                    "fisicos intensos nas 12 horas anteriores a coleta. Agua pura em quantidade "
                    "moderada nao quebra o jejum.",
                ],
            },
        ],
    },
    {
        "doc_id": "US-LAB-04",
        "filename": "US-LAB-04_outpatient_prep_guide_tx.pdf",
        "title": "Outpatient Lab Prep & Imaging Guide - SaludNova Texas",
        "clinic_network_id": "CLINIC-TX-03",
        "allowed_roles": ["patient", "coordinator"],
        "language": "en",
        "doc_type": "lab_prep",
        "insurance_plans": ["ALL", "PLAN-PRIME-US"],
        "sections": [
            {
                "section_id": "4.1",
                "heading": "4.1 Fasting & Diagnostic Prep Schedule (CLINIC-TX-03)",
                "paragraphs": [
                    "Applies to all SaludNova Texas outpatient diagnostic centers (CLINIC-TX-03). "
                    "Patients must bring photo ID and active insurance member ID card.",
                ],
                "table": [
                    ["Procedure Code", "Study Name", "Fasting Window", "Prior-Auth Rule"],
                    [
                        "LAB-CBC-FASTING",
                        "Complete Blood Count & Lipid Panel",
                        "8 to 12 hours; plain water allowed",
                        "No prior-auth required in-network (PLAN-PRIME-US)",
                    ],
                    [
                        "MRI-KNEE-CONTRAST",
                        "Knee MRI with IV Contrast",
                        "4 hours solid food fast; eGFR within 30 days",
                        "Prior-auth required for out-of-network imaging",
                    ],
                ],
            },
        ],
    },
    {
        "doc_id": "INT-COORD-MX-05",
        "filename": "INT-COORD-MX-05_sop_interno_coordinadores.pdf",
        "title": "SOP Interno de Escalacion de Pre-Autorizaciones - Solo Coordinadores",
        "clinic_network_id": "CLINIC-CDMX-01",
        "allowed_roles": ["coordinator"],
        "language": "es",
        "doc_type": "internal_sop",
        "insurance_plans": ["ALL"],
        "sections": [
            {
                "section_id": "5.1",
                "heading": "5.1 Reglas Internas de Override y Margen de Aprobacion (CONFIDENCIAL)",
                "paragraphs": [
                    "Uso exclusivo para coordinadores clinicos de CLINIC-CDMX-01. Prohibida su "
                    "divulgacion a pacientes externos.",
                    "El codigo interno AUTH-OVERRIDE-900 permite aprobar excepcionalmente estudios "
                    "con contraste cuando el margen contratado de la aseguradora supera 32% y el "
                    "paciente cuenta con creatinina verificada.",
                ],
                "table": [
                    ["Codigo Interno", "Umbral Margen", "Nivel de Aprobacion", "SLA Interno"],
                    [
                        "AUTH-OVERRIDE-900",
                        "Margen >= 32%",
                        "Coordinador Senior + Registro de Auditoria",
                        "4 horas",
                    ],
                    [
                        "ESCAL-DIR-MED",
                        "Margen < 18% o Fuera de Red",
                        "Direccion Medica Regional",
                        "12 horas",
                    ],
                ],
            },
        ],
    },
    {
        "doc_id": "TX-PAYER-06",
        "filename": "TX-PAYER-06_plan_prime_us_rider.pdf",
        "title": "Payer Schedule & Out-of-Network Rider - PLAN-PRIME-US (Texas)",
        "clinic_network_id": "CLINIC-TX-03",
        "allowed_roles": ["patient", "coordinator"],
        "language": "en",
        "doc_type": "payer_coverage",
        "insurance_plans": ["PLAN-PRIME-US"],
        "sections": [
            {
                "section_id": "6.1",
                "heading": "6.1 Deductible & Out-of-Network Rider (CLINIC-TX-03 Only)",
                "paragraphs": [
                    "Applies strictly to CLINIC-TX-03 members enrolled in PLAN-PRIME-US. "
                    "Annual individual deductible code TX-DEDUCT-1500 ($1,500 USD) applies to "
                    "advanced imaging before coinsurance begins.",
                ],
                "table": [
                    ["Rider Code", "Benefit Rule", "Patient Responsibility", "Network Scope"],
                    [
                        "TX-DEDUCT-1500",
                        "Annual Advanced Imaging Deductible",
                        "$1,500 USD / calendar year",
                        "CLINIC-TX-03 In-Network",
                    ],
                    [
                        "TX-OON-40PCT",
                        "Out-of-Network Contrast MRI Coinsurance",
                        "40% coinsurance after prior-auth",
                        "Out-of-Network Texas Only",
                    ],
                ],
            },
        ],
    },
]


def _render_pdf(doc_spec: dict[str, Any], out_path: Path) -> None:
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontSize=14,
        spaceAfter=10,
        textColor=colors.HexColor("#0F3D5E"),
    )
    meta_style = ParagraphStyle(
        "DocMeta",
        parent=styles["Normal"],
        fontSize=8.5,
        textColor=colors.HexColor("#555555"),
        spaceAfter=12,
    )
    heading_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontSize=11,
        spaceBefore=8,
        spaceAfter=6,
        textColor=colors.HexColor("#1B4F72"),
    )
    body_style = ParagraphStyle("Body", parent=styles["Normal"], fontSize=9.5, spaceAfter=6)
    cell_style = ParagraphStyle("Cell", parent=styles["Normal"], fontSize=8.2, leading=10.5)

    story: list[Any] = [
        Paragraph(doc_spec["title"], title_style),
        Paragraph(
            f"Doc ID: {doc_spec['doc_id']} | Clinic Network: {doc_spec['clinic_network_id']} | "
            f"Language: {doc_spec['language'].upper()} | Type: {doc_spec['doc_type']}",
            meta_style,
        ),
    ]

    for sec in doc_spec["sections"]:
        story.append(Paragraph(sec["heading"], heading_style))
        for para in sec["paragraphs"]:
            story.append(Paragraph(para, body_style))
        if "table" in sec:
            rows = [
                [Paragraph(f"<b>{cell}</b>" if r_idx == 0 else cell, cell_style) for cell in row]
                for r_idx, row in enumerate(sec["table"])
            ]
            col_widths = [1.35 * inch, 1.85 * inch, 1.6 * inch, 1.9 * inch]
            table = Table(rows, colWidths=col_widths, repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D6EAF8")),
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#AEB6BF")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            story.append(Spacer(1, 4))
            story.append(table)
            story.append(Spacer(1, 10))

    pdf = SimpleDocTemplate(
        str(out_path),
        pagesize=letter,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
    )
    pdf.build(story)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest_entries: list[dict[str, Any]] = []

    for spec in CORPUS_SPEC:
        pdf_path = OUTPUT_DIR / spec["filename"]
        _render_pdf(spec, pdf_path)
        manifest_entries.append(
            {
                "doc_id": spec["doc_id"],
                "filename": spec["filename"],
                "title": spec["title"],
                "clinic_network_id": spec["clinic_network_id"],
                "allowed_roles": spec["allowed_roles"],
                "language": spec["language"],
                "doc_type": spec["doc_type"],
                "insurance_plans": spec["insurance_plans"],
            }
        )
        print(f"Generated {pdf_path} ({spec['clinic_network_id']}, roles={spec['allowed_roles']})")

    manifest_path = OUTPUT_DIR / "manifest.json"
    manifest_path.write_text(
        json.dumps({"documents": manifest_entries}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"\n✅ Generated {len(manifest_entries)} synthetic clinical PDFs + {manifest_path}")


if __name__ == "__main__":
    main()
