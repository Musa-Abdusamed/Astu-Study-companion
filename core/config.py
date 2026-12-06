"""Central configuration. Reads Streamlit secrets first, then environment variables."""
import os

import streamlit as st


def get(key: str, default: str | None = None) -> str | None:
    try:
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass  # no secrets file (e.g. Docker / Render) -> fall back to env vars
    return os.getenv(key, default)


APP_NAME = "ASTU Study Companion"

DATABASE_URL = get("DATABASE_URL", "")
LLM_PROVIDER = (get("LLM_PROVIDER", "gemini") or "gemini").lower()

GOOGLE_API_KEY = get("GOOGLE_API_KEY")
OPENAI_API_KEY = get("OPENAI_API_KEY")

_defaults = {
    "gemini": ("gemini-3.5-flash-lite", "gemini-embedding-001", 768),
    "openai": ("gpt-4o-mini", "text-embedding-3-small", 1536),
}[LLM_PROVIDER if LLM_PROVIDER in ("gemini", "openai") else "gemini"]

LLM_MODEL = get("LLM_MODEL", _defaults[0])
EMBED_MODEL = get("EMBED_MODEL", _defaults[1])
# NOTE: changing the embedding model/dimension later requires re-ingesting all PDFs.
EMBED_DIM = int(get("EMBED_DIM", str(_defaults[2])))

VECTOR_TABLE = get("VECTOR_TABLE", "astu_chunks")
TOP_K = int(get("TOP_K", "5"))
CHUNK_SIZE = int(get("CHUNK_SIZE", "800"))
CHUNK_OVERLAP = int(get("CHUNK_OVERLAP", "150"))

ADMIN_EMAIL = (get("ADMIN_EMAIL", "") or "").strip().lower()
ADMIN_PASSWORD = get("ADMIN_PASSWORD", "")
ALLOWED_EMAIL_DOMAIN = (get("ALLOWED_EMAIL_DOMAIN", "") or "").strip().lower()
DAILY_MESSAGE_LIMIT = int(get("DAILY_MESSAGE_LIMIT", "100"))
