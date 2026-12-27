"""Local JSON storage, embedding indexing, and numpy cosine similarity retrieval."""

from datetime import datetime, timezone
import json
from pathlib import Path
import uuid
import numpy as np

from gemini import embed_texts
from pdf_utils import MAX_PDF_BYTES, chunk_pages, extract_pages

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
TEXTS_DIR = DATA_DIR / "texts"
DOCUMENTS_FILE = DATA_DIR / "documents.json"
INDEX_FILE = DATA_DIR / "index.json"


def _ensure_storage() -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    TEXTS_DIR.mkdir(parents=True, exist_ok=True)
    if not DOCUMENTS_FILE.exists():
        DOCUMENTS_FILE.write_text("[]", encoding="utf-8")
    if not INDEX_FILE.exists():
        INDEX_FILE.write_text("[]", encoding="utf-8")


def _read_json(path: Path, default):
    _ensure_storage()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _write_json(path: Path, data) -> None:
    _ensure_storage()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def list_documents() -> list[dict]:
    """Return metadata for all uploaded documents."""
    docs = _read_json(DOCUMENTS_FILE, [])
    return docs if isinstance(docs, list) else []


def get_document(doc_id: str) -> dict | None:
    """Return metadata for a single document by ID."""
    for doc in list_documents():
        if doc.get("id") == doc_id:
            return doc
    return None


def get_document_pages(doc_id: str) -> list[dict]:
    """Return extracted pages for a document."""
    _ensure_storage()
    page_file = TEXTS_DIR / f"{doc_id}.json"
    if not page_file.exists():
        return []
    data = _read_json(page_file, [])
    return data if isinstance(data, list) else []


def get_document_chunks(doc_id: str) -> list[dict]:
    """Return indexed chunks (without embeddings) for a specific document."""
    index = _read_json(INDEX_FILE, [])
    return [
        {
            "id": item["id"],
            "document_id": item["document_id"],
            "filename": item["filename"],
            "doc_type": item["doc_type"],
            "page": item["page"],
            "text": item["text"],
        }
        for item in index
        if item.get("document_id") == doc_id
    ]


def save_and_index_pdf(filename: str, content: bytes, doc_type: str) -> dict:
    """Validate, save, extract text, chunk, embed, and store a PDF document."""
    if doc_type not in ("notes", "paper"):
        raise ValueError("Document type must be 'notes' or 'paper'.")

    safe_name = Path(filename or "").name.strip()
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are accepted.")

    if not content:
        raise ValueError("Uploaded PDF file is empty.")

    if len(content) > MAX_PDF_BYTES:
        raise ValueError("PDF file exceeds the 10 MB limit.")

    _ensure_storage()
    doc_id = uuid.uuid4().hex[:12]
    pdf_path = UPLOADS_DIR / f"{doc_id}.pdf"
    pdf_path.write_bytes(content)

    try:
        total_pages, pages = extract_pages(pdf_path)
        chunks = chunk_pages(
            pages=pages,
            document_id=doc_id,
            filename=safe_name,
            doc_type=doc_type,
        )
        embeddings = embed_texts([c["text"] for c in chunks])
        if len(embeddings) != len(chunks):
            raise RuntimeError("Embedding count mismatch.")
    except Exception:
        if pdf_path.exists():
            pdf_path.unlink()
        raise

    for chunk, emb in zip(chunks, embeddings):
        chunk["embedding"] = emb

    _write_json(TEXTS_DIR / f"{doc_id}.json", pages)

    index = _read_json(INDEX_FILE, [])
    if not isinstance(index, list):
        index = []
    index.extend(chunks)
    _write_json(INDEX_FILE, index)

    doc_record = {
        "id": doc_id,
        "filename": safe_name,
        "type": doc_type,
        "size_bytes": len(content),
        "page_count": total_pages,
        "extracted_pages": len(pages),
        "chunk_count": len(chunks),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }

    docs = list_documents()
    docs.insert(0, doc_record)
    _write_json(DOCUMENTS_FILE, docs)

    return doc_record


def delete_document(doc_id: str) -> bool:
    """Delete a document, its PDF, extracted pages, and indexed chunks."""
    docs = list_documents()
    remaining_docs = [d for d in docs if d.get("id") != doc_id]
    if len(remaining_docs) == len(docs):
        return False

    _write_json(DOCUMENTS_FILE, remaining_docs)

    index = _read_json(INDEX_FILE, [])
    if isinstance(index, list):
        remaining_chunks = [c for c in index if c.get("document_id") != doc_id]
        _write_json(INDEX_FILE, remaining_chunks)

    pdf_path = UPLOADS_DIR / f"{doc_id}.pdf"
    if pdf_path.exists():
        pdf_path.unlink()

    text_path = TEXTS_DIR / f"{doc_id}.json"
    if text_path.exists():
        text_path.unlink()

    return True


def retrieve_top_chunks(
    query: str,
    top_k: int = 5,
    doc_type: str | None = None,
    document_id: str | None = None,
) -> list[dict]:
    """Embed query and return top_k most similar chunks using cosine similarity."""
    index = _read_json(INDEX_FILE, [])
    if not isinstance(index, list) or not index:
        return []

    candidates = [
        item
        for item in index
        if item.get("embedding")
        and (doc_type is None or item.get("doc_type") == doc_type)
        and (document_id is None or item.get("document_id") == document_id)
    ]
    if not candidates:
        return []

    query_vecs = embed_texts([query])
    if not query_vecs:
        return []
    query_vec = np.array(query_vecs[0], dtype=np.float32)
    query_norm = float(np.linalg.norm(query_vec))
    if query_norm == 0.0:
        return []

    matrix = np.array([c["embedding"] for c in candidates], dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1) * query_norm
    dots = matrix @ query_vec
    similarities = np.divide(dots, norms, out=np.zeros_like(dots), where=norms > 0)

    k = min(top_k, len(candidates))
    top_indices = np.argsort(similarities)[::-1][:k]

    results: list[dict] = []
    for idx in top_indices:
        chunk = candidates[int(idx)]
        results.append(
            {
                "id": chunk["id"],
                "document_id": chunk["document_id"],
                "filename": chunk["filename"],
                "doc_type": chunk["doc_type"],
                "page": chunk["page"],
                "text": chunk["text"],
                "score": round(float(similarities[int(idx)]), 4),
            }
        )
    return results


def format_chunks_for_prompt(chunks: list[dict]) -> str:
    """Format retrieved chunks with explicit filename and page headers."""
    parts = []
    for chunk in chunks:
        parts.append(
            f"[File: {chunk['filename']} | Page: {chunk['page']}]\n{chunk['text']}"
        )
    return "\n\n---\n\n".join(parts)


def deduplicate_sources(chunks: list[dict]) -> list[dict]:
    """Return unique (filename, page) source references preserving retrieval order."""
    seen: set[tuple[str, int]] = set()
    sources: list[dict] = []
    for chunk in chunks:
        key = (chunk["filename"], int(chunk["page"]))
        if key not in seen:
            seen.add(key)
            sources.append(
                {
                    "document_id": chunk["document_id"],
                    "filename": chunk["filename"],
                    "page": int(chunk["page"]),
                }
            )
    return sources
