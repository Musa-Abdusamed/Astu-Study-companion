"""RAG pipeline: PDF ingestion -> pgvector (hosted Postgres) -> LlamaIndex chat engine."""
import hashlib
import io
import json
import re
import time
###

from sqlalchemy import text
from .db import get_engine

####
import streamlit as st
from llama_index.core import Document, Settings, VectorStoreIndex
from llama_index.core.llms import ChatMessage, MessageRole
from llama_index.core.memory import ChatMemoryBuffer
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.schema import MetadataMode
from llama_index.core.vector_stores import FilterOperator, MetadataFilter, MetadataFilters
from llama_index.vector_stores.postgres import PGVectorStore
from pypdf import PdfReader
from sqlalchemy.engine import make_url

from . import config
from .db import PDFDocument, normalize_url, session_scope

SYSTEM_PROMPT = """You are the ASTU Study Companion, an assistant for students and staff of \
Adama Science and Technology University (ASTU).

Rules:
1. Answer ONLY using the context retrieved from the university documents.
2. If the context does not contain the answer, say clearly: "I couldn't find this in the \
uploaded documents." Do not guess or use outside knowledge.
3. Be clear and well organised; use short lists or steps when helpful.
4. Mention the document name and page when you rely on specific information.
5. Reply in the same language the user writes in."""


@st.cache_resource(show_spinner=False)
def init_models() -> bool:
    if config.LLM_PROVIDER == "openai":
        from llama_index.embeddings.openai import OpenAIEmbedding
        from llama_index.llms.openai import OpenAI
        Settings.llm = OpenAI(model=config.LLM_MODEL, api_key=config.OPENAI_API_KEY, temperature=0.1)
        Settings.embed_model = OpenAIEmbedding(
            model=config.EMBED_MODEL, api_key=config.OPENAI_API_KEY,
            dimensions=config.EMBED_DIM, embed_batch_size=64)
    else:
        from google.genai.types import EmbedContentConfig
        from llama_index.embeddings.google_genai import GoogleGenAIEmbedding
        from llama_index.llms.google_genai import GoogleGenAI
        Settings.llm = GoogleGenAI(model=config.LLM_MODEL, api_key=config.GOOGLE_API_KEY, temperature=0.1)
        Settings.embed_model = GoogleGenAIEmbedding(
            model_name=config.EMBED_MODEL, api_key=config.GOOGLE_API_KEY,
            embedding_config=EmbedContentConfig(output_dimensionality=config.EMBED_DIM),
            embed_batch_size=32)
    return True


@st.cache_resource(show_spinner=False)
def get_vector_store() -> PGVectorStore:
    url = make_url(normalize_url(config.DATABASE_URL))
    return PGVectorStore.from_params(
        database=url.database, host=url.host, port=url.port or 5432,
        user=url.username, password=url.password,
        table_name=config.VECTOR_TABLE, embed_dim=config.EMBED_DIM,
        hnsw_kwargs={"hnsw_m": 16, "hnsw_ef_construction": 64,
                     "hnsw_ef_search": 40, "hnsw_dist_method": "vector_cosine_ops"},
    )


def get_index() -> VectorStoreIndex:
    init_models()
    return VectorStoreIndex.from_vector_store(get_vector_store())


# ---------------------------------------------------------------- ingestion



def _insert_throttled(nodes, batch_size=30, pause=20, max_retries=6):
    """Insert chunks in small batches to stay under the free-tier limit (100/min)."""
    index = get_index()
    for i in range(0, len(nodes), batch_size):
        batch = nodes[i:i + batch_size]
        for _ in range(max_retries):
            try:
                index.insert_nodes(batch)
                break
            except Exception as e:
                msg = str(e)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                    m = re.search(r"retry in ([\d.]+)s", msg)
                    time.sleep((float(m.group(1)) if m else 60) + 2)
                else:
                    raise
        else:
            raise RuntimeError("Gemini rate limit: gave up after several retries. Try again in a few minutes.")
        if i + batch_size < len(nodes):
            time.sleep(pause)
            
def ingest_pdf(data: bytes, filename: str, user_id: int) -> dict:
    init_models()
    file_hash = hashlib.sha256(data).hexdigest()

       stale_id = None
    with session_scope() as s:
        existing = s.query(PDFDocument).filter_by(file_hash=file_hash).first()
        if existing and existing.chunks > 0:
            raise ValueError("This exact file has already been uploaded.")
        if existing:  # an earlier upload stopped halfway: clean it up and retry
            stale_id = existing.id
    if stale_id:
        delete_document(stale_id)

    reader = PdfReader(io.BytesIO(data))
    pages = [(i + 1, (p.extract_text() or "").strip()) for i, p in enumerate(reader.pages)]
    pages = [(n, t) for n, t in pages if t]
    if not pages:
        raise ValueError("No extractable text found (scanned PDF? run OCR first).")

    with session_scope() as s:
        row = PDFDocument(filename=filename, file_hash=file_hash,
                          pages=len(reader.pages), uploaded_by=user_id)
        s.add(row)
        s.flush()
        doc_id = row.id

    try:
        docs = [
            Document(
                text=text,
                metadata={"file_name": filename, "page": num, "document_id": str(doc_id)},
                excluded_embed_metadata_keys=["document_id"],
                excluded_llm_metadata_keys=["document_id"],
            )
            for num, text in pages
        ]
        splitter = SentenceSplitter(chunk_size=config.CHUNK_SIZE, chunk_overlap=config.CHUNK_OVERLAP)
        nodes = splitter.get_nodes_from_documents(docs)
        _insert_throttled(nodes)
        #get_index().insert_nodes(nodes)
    except Exception:
        _delete_vectors(doc_id)
        with session_scope() as s:
            s.query(PDFDocument).filter_by(id=doc_id).delete()
        raise

    with session_scope() as s:
        s.query(PDFDocument).filter_by(id=doc_id).update({"chunks": len(nodes)})
    return {"id": doc_id, "pages": len(reader.pages), "chunks": len(nodes)}


def _delete_vectors(doc_id: int) -> None:
    """Delete all chunks of one document with plain SQL (reliable and fast)."""
    get_vector_store()  # makes sure the table exists
    with get_engine().begin() as conn:
        conn.execute(
            text(f'DELETE FROM public."data_{config.VECTOR_TABLE}" '
                 "WHERE metadata_->>'document_id' = :d"),
            {"d": str(doc_id)},
        )


def delete_document(doc_id: int) -> None:
    _delete_vectors(doc_id)
    with session_scope() as s:
        s.query(PDFDocument).filter_by(id=doc_id).delete()


# ---------------------------------------------------------------- chatting
def build_chat_engine(history: list[dict]):
    """history: [{'role': 'user'|'assistant', 'content': str}, ...] (earlier turns only)."""
    msgs = [
        ChatMessage(role=MessageRole.USER if m["role"] == "user" else MessageRole.ASSISTANT,
                    content=m["content"])
        for m in history
    ]
    memory = ChatMemoryBuffer.from_defaults(token_limit=3000, chat_history=msgs)
    return get_index().as_chat_engine(
        chat_mode="condense_plus_context",
        memory=memory,
        similarity_top_k=config.TOP_K,
        system_prompt=SYSTEM_PROMPT,
    )


def format_sources(source_nodes) -> list[dict]:
    seen, out = set(), []
    for n in source_nodes or []:
        md = n.node.metadata
        key = (md.get("file_name"), md.get("page"))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "file": md.get("file_name", "unknown"),
            "page": md.get("page"),
            "snippet": n.node.get_content(metadata_mode=MetadataMode.NONE)[:350],
        })
    return out


def dumps(sources: list[dict]) -> str:
    return json.dumps(sources, ensure_ascii=False)
