"""Step 0 Smoke Test: Verify Vertex AI ADC auth, Gemini generation, and MRL embeddings."""

import os

from dotenv import load_dotenv
from google import genai
from google.genai import types


def main() -> None:
    load_dotenv()

    project_id = os.environ["GCP_PROJECT_ID"]
    llm_location = os.environ.get("GCP_LLM_LOCATION", "global")
    regional_location = os.environ.get("GCP_LOCATION", "us-central1")
    flash_model = os.environ.get("GEMINI_FLASH_MODEL", "gemini-3.8-flash")
    embedding_model = os.environ.get("EMBEDDING_MODEL", "gemini-embedding-001")

    # Dual genai.Client pattern: global dynamic routing for Gemini LLMs + regional for embeddings
    llm_client = genai.Client(vertexai=True, project=project_id, location=llm_location)
    embed_client = genai.Client(vertexai=True, project=project_id, location=regional_location)

    print(f"1) Testing {flash_model} (location={llm_location}, project={project_id})...")
    gen_resp = llm_client.models.generate_content(
        model=flash_model,
        contents=(
            "In one short sentence, why must a healthcare intake webhook verify HMAC-SHA256 "
            "signatures before enqueueing to Pub/Sub?"
        ),
        config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=150),
    )
    print("   Response:", gen_resp.text.strip())
    if gen_resp.usage_metadata:
        print(
            "   Tokens:",
            gen_resp.usage_metadata.prompt_token_count,
            "in /",
            gen_resp.usage_metadata.candidates_token_count,
            "out",
        )

    print(f"\n2) Testing {embedding_model} (location={regional_location}, 768-dim MRL)...")
    emb_resp = embed_client.models.embed_content(
        model=embedding_model,
        contents="¿Cuántas horas de ayuno requiere una resonancia de rodilla con contraste?",
        config=types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY",
            output_dimensionality=768,
        ),
    )
    vec = emb_resp.embeddings[0].values
    print(f"   Vector dim: {len(vec)} | first 5: {[round(v, 4) for v in vec[:5]]}")
    print("\n✅ Step 0 Vertex AI auth, Gemini generation, and MRL embeddings verified!")


if __name__ == "__main__":
    main()
