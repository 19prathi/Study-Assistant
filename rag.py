"""Persistent document, text, and embedding index storage via Vercel Blob (with local fallback)."""

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import uuid

from dotenv import load_dotenv
import numpy as np
from vercel import blob
from vercel.blob.errors import (
    BlobAccessError,
    BlobCredentialsError,
    BlobError,
    BlobFileTooLargeError,
    BlobNotFoundError,
    BlobServiceNotAvailable,
    BlobServiceRateLimited,
    BlobStoreNotFoundError,
    BlobStoreSuspendedError,
)

from gemini import embed_texts
from pdf_utils import MAX_PDF_BYTES, chunk_pages, extract_pages

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
TEXTS_DIR = DATA_DIR / "texts"
DOCUMENTS_FILE = DATA_DIR / "documents.json"
INDEX_FILE = DATA_DIR / "index.json"

PDF_PREFIX = "pdfs/"
META_PREFIX = "metadata/"
TEXT_PREFIX = "texts/"
INDEX_PREFIX = "index/"
BLOB_ACCESS = "private"


class StorageServiceError(Exception):
    """Error raised for Vercel Blob configuration, permission, or storage failures."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _is_vercel_runtime() -> bool:
    return bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))


def _use_blob() -> bool:
    load_dotenv(override=False)
    if _is_vercel_runtime():
        return True
    return bool(
        os.getenv("BLOB_READ_WRITE_TOKEN", "").strip()
        or os.getenv("VERCEL_BLOB_READ_WRITE_TOKEN", "").strip()
        or (os.getenv("BLOB_STORE_ID", "").strip() and os.getenv("VERCEL_OIDC_TOKEN", "").strip())
    )


def _translate_blob_error(exc: Exception) -> StorageServiceError:
    if isinstance(exc, StorageServiceError):
        return exc
    if isinstance(exc, BlobCredentialsError):
        return StorageServiceError(
            "Vercel Blob credentials are missing or invalid. Connect your Blob store (OIDC + BLOB_STORE_ID) or set BLOB_READ_WRITE_TOKEN.",
            status_code=503,
        )
    if isinstance(exc, BlobAccessError):
        return StorageServiceError(
            "Vercel Blob access denied. Verify BLOB_READ_WRITE_TOKEN or OIDC permissions for the private store.",
            status_code=503,
        )
    if isinstance(exc, (BlobStoreNotFoundError, BlobStoreSuspendedError)):
        return StorageServiceError(str(exc), status_code=503)
    if isinstance(exc, BlobServiceRateLimited):
        return StorageServiceError(
            "Vercel Blob rate limit reached. Please wait a moment and try again.",
            status_code=429,
        )
    if isinstance(exc, BlobServiceNotAvailable):
        return StorageServiceError(
            "Vercel Blob service is temporarily unavailable. Please try again.",
            status_code=503,
        )
    if isinstance(exc, BlobFileTooLargeError):
        return StorageServiceError("PDF file exceeds the allowed Blob size limit.", status_code=400)
    if isinstance(exc, BlobNotFoundError):
        return StorageServiceError("Requested file was not found in Blob storage.", status_code=404)
    if isinstance(exc, BlobError):
        return StorageServiceError(str(exc), status_code=exc.status_code or 502)
    return StorageServiceError(f"Storage operation failed: {exc}", status_code=502)


def _sanitize_storage_filename(filename: str) -> str:
    base = Path(filename or "").name.strip()
    cleaned = re.sub(r"[^\w.\- ()]", "_", base)
    return cleaned or "document.pdf"


def _meta_pathname(doc_id: str) -> str:
    return f"{META_PREFIX}{doc_id}.json"


def _text_pathname(doc_id: str) -> str:
    return f"{TEXT_PREFIX}{doc_id}.json"


def _index_pathname(doc_id: str) -> str:
    return f"{INDEX_PREFIX}{doc_id}.json"


# ---------------------------------------------------------------------------
# Local JSON fallback (only used locally when Blob credentials are absent)
# ---------------------------------------------------------------------------

def _ensure_local_storage() -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    TEXTS_DIR.mkdir(parents=True, exist_ok=True)
    if not DOCUMENTS_FILE.exists():
        DOCUMENTS_FILE.write_text("[]", encoding="utf-8")
    if not INDEX_FILE.exists():
        INDEX_FILE.write_text("[]", encoding="utf-8")


def _read_local_json(path: Path, default):
    _ensure_local_storage()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _write_local_json(path: Path, data) -> None:
    _ensure_local_storage()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Blob JSON helpers
# ---------------------------------------------------------------------------

async def _put_blob_json(pathname: str, payload) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    await blob.put_blob(
        pathname,
        data,
        access=BLOB_ACCESS,
        content_type="application/json",
        allow_overwrite=True,
    )


async def _get_blob_json(pathname: str, default=None):
    try:
        result = await blob.get_blob(pathname, access=BLOB_ACCESS)
    except BlobNotFoundError:
        return default
    try:
        return json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return default


async def _list_blob_pathnames(prefix: str) -> list[str]:
    pathnames: list[str] = []
    async for item in blob.query_blobs(prefix=prefix):
        pathnames.append(item.pathname)
    return pathnames


# ---------------------------------------------------------------------------
# Public storage & RAG API (async)
# ---------------------------------------------------------------------------

async def list_documents() -> list[dict]:
    """Return metadata for all uploaded documents, newest first."""
    if not _use_blob():
        docs = _read_local_json(DOCUMENTS_FILE, [])
        return docs if isinstance(docs, list) else []

    try:
        pathnames = await _list_blob_pathnames(META_PREFIX)
        if not pathnames:
            return []
        records = await asyncio.gather(
            *[_get_blob_json(path, None) for path in pathnames]
        )
    except Exception as exc:
        raise _translate_blob_error(exc) from exc

    docs = [rec for rec in records if isinstance(rec, dict) and rec.get("id")]
    docs.sort(key=lambda d: d.get("uploaded_at", ""), reverse=True)
    return docs


async def get_document(doc_id: str) -> dict | None:
    """Return metadata for a single document by ID."""
    if not _use_blob():
        docs = _read_local_json(DOCUMENTS_FILE, [])
        for doc in docs if isinstance(docs, list) else []:
            if doc.get("id") == doc_id:
                return doc
        return None

    try:
        data = await _get_blob_json(_meta_pathname(doc_id), None)
    except Exception as exc:
        raise _translate_blob_error(exc) from exc
    return data if isinstance(data, dict) else None


async def get_document_pages(doc_id: str) -> list[dict]:
    """Return extracted pages for a document."""
    if not _use_blob():
        _ensure_local_storage()
        page_file = TEXTS_DIR / f"{doc_id}.json"
        if not page_file.exists():
            return []
        data = _read_local_json(page_file, [])
        return data if isinstance(data, list) else []

    try:
        data = await _get_blob_json(_text_pathname(doc_id), [])
    except Exception as exc:
        raise _translate_blob_error(exc) from exc
    return data if isinstance(data, list) else []


async def get_document_chunks(doc_id: str) -> list[dict]:
    """Return indexed chunks (without embeddings) for a specific document."""
    if not _use_blob():
        index = _read_local_json(INDEX_FILE, [])
        raw_chunks = [c for c in index if c.get("document_id") == doc_id] if isinstance(index, list) else []
    else:
        try:
            data = await _get_blob_json(_index_pathname(doc_id), [])
        except Exception as exc:
            raise _translate_blob_error(exc) from exc
        raw_chunks = data if isinstance(data, list) else []

    return [
        {
            "id": item["id"],
            "document_id": item["document_id"],
            "filename": item["filename"],
            "doc_type": item["doc_type"],
            "page": item["page"],
            "text": item["text"],
        }
        for item in raw_chunks
    ]


def _validate_pdf_inputs(filename: str, size_bytes: int, doc_type: str) -> str:
    if doc_type not in ("notes", "paper"):
        raise ValueError("Document type must be 'notes' or 'paper'.")

    safe_name = Path(filename or "").name.strip()
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are accepted.")

    if size_bytes <= 0:
        raise ValueError("Uploaded PDF file is empty.")

    if size_bytes > MAX_PDF_BYTES:
        raise ValueError("PDF file exceeds the 10 MB limit.")

    return safe_name


async def _extract_chunk_and_embed(
    doc_id: str,
    safe_name: str,
    content: bytes,
    doc_type: str,
) -> tuple[int, list[dict], list[dict]]:
    total_pages, pages = extract_pages(content)
    chunks = chunk_pages(
        pages=pages,
        document_id=doc_id,
        filename=safe_name,
        doc_type=doc_type,
    )
    embeddings = await asyncio.to_thread(embed_texts, [c["text"] for c in chunks])
    if len(embeddings) != len(chunks):
        raise RuntimeError("Embedding count mismatch.")
    for chunk, emb in zip(chunks, embeddings):
        chunk["embedding"] = emb
    return total_pages, pages, chunks


async def save_and_index_pdf(filename: str, content: bytes, doc_type: str) -> dict:
    """Validate, store, extract text, chunk, embed, and persist a PDF document."""
    safe_name = _validate_pdf_inputs(filename, len(content), doc_type)
    doc_id = uuid.uuid4().hex[:12]

    total_pages, pages, chunks = await _extract_chunk_and_embed(
        doc_id=doc_id,
        safe_name=safe_name,
        content=content,
        doc_type=doc_type,
    )

    if not _use_blob():
        _ensure_local_storage()
        pdf_path = UPLOADS_DIR / f"{doc_id}.pdf"
        pdf_path.write_bytes(content)
        _write_local_json(TEXTS_DIR / f"{doc_id}.json", pages)

        index = _read_local_json(INDEX_FILE, [])
        if not isinstance(index, list):
            index = []
        index.extend(chunks)
        _write_local_json(INDEX_FILE, index)

        doc_record = {
            "id": doc_id,
            "filename": safe_name,
            "type": doc_type,
            "blob_pathname": str(pdf_path),
            "size_bytes": len(content),
            "page_count": total_pages,
            "extracted_pages": len(pages),
            "chunk_count": len(chunks),
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
        docs = _read_local_json(DOCUMENTS_FILE, [])
        if not isinstance(docs, list):
            docs = []
        docs.insert(0, doc_record)
        _write_local_json(DOCUMENTS_FILE, docs)
        return doc_record

    storage_name = _sanitize_storage_filename(safe_name)
    pdf_pathname = f"{PDF_PREFIX}{doc_id}/{storage_name}"
    doc_record = {
        "id": doc_id,
        "filename": safe_name,
        "type": doc_type,
        "blob_pathname": pdf_pathname,
        "size_bytes": len(content),
        "page_count": total_pages,
        "extracted_pages": len(pages),
        "chunk_count": len(chunks),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }

    uploaded_paths: list[str] = []
    try:
        put_res = await blob.put_blob(
            pdf_pathname,
            content,
            access=BLOB_ACCESS,
            content_type="application/pdf",
            allow_overwrite=False,
        )
        uploaded_paths.append(put_res.pathname)
        doc_record["blob_pathname"] = put_res.pathname

        await _put_blob_json(_text_pathname(doc_id), pages)
        uploaded_paths.append(_text_pathname(doc_id))

        await _put_blob_json(_index_pathname(doc_id), chunks)
        uploaded_paths.append(_index_pathname(doc_id))

        await _put_blob_json(_meta_pathname(doc_id), doc_record)
        uploaded_paths.append(_meta_pathname(doc_id))
    except Exception as exc:
        if uploaded_paths:
            try:
                await blob.delete_blob(uploaded_paths)
            except Exception:
                pass
        raise _translate_blob_error(exc) from exc

    return doc_record


async def ingest_uploaded_pdf(
    doc_id: str,
    blob_pathname: str,
    filename: str,
    doc_type: str,
) -> dict:
    """Process and index a PDF already uploaded directly to private Vercel Blob."""
    if not _use_blob():
        raise StorageServiceError(
            "Direct Blob ingestion requires Vercel Blob credentials.",
            status_code=503,
        )

    clean_id = doc_id.strip()
    if not re.fullmatch(r"[a-f0-9]{8,32}", clean_id):
        raise ValueError("Invalid document ID.")

    expected_prefix = f"{PDF_PREFIX}{clean_id}/"
    if not blob_pathname.startswith(expected_prefix):
        raise ValueError("Blob pathname does not match document ID.")

    safe_name = Path(filename or "").name.strip()
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are accepted.")
    if doc_type not in ("notes", "paper"):
        raise ValueError("Document type must be 'notes' or 'paper'.")

    try:
        pdf_obj = await blob.get_blob(blob_pathname, access=BLOB_ACCESS)
    except BlobNotFoundError as exc:
        raise StorageServiceError("Uploaded PDF was not found in Blob storage.", status_code=404) from exc
    except Exception as exc:
        raise _translate_blob_error(exc) from exc

    content = pdf_obj.body
    try:
        _validate_pdf_inputs(safe_name, len(content), doc_type)
        total_pages, pages, chunks = await _extract_chunk_and_embed(
            doc_id=clean_id,
            safe_name=safe_name,
            content=content,
            doc_type=doc_type,
        )
    except Exception:
        try:
            await blob.delete_blob(blob_pathname)
        except Exception:
            pass
        raise

    doc_record = {
        "id": clean_id,
        "filename": safe_name,
        "type": doc_type,
        "blob_pathname": blob_pathname,
        "size_bytes": len(content),
        "page_count": total_pages,
        "extracted_pages": len(pages),
        "chunk_count": len(chunks),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }

    created_json_paths: list[str] = []
    try:
        await _put_blob_json(_text_pathname(clean_id), pages)
        created_json_paths.append(_text_pathname(clean_id))

        await _put_blob_json(_index_pathname(clean_id), chunks)
        created_json_paths.append(_index_pathname(clean_id))

        await _put_blob_json(_meta_pathname(clean_id), doc_record)
        created_json_paths.append(_meta_pathname(clean_id))
    except Exception as exc:
        try:
            await blob.delete_blob([blob_pathname, *created_json_paths])
        except Exception:
            pass
        raise _translate_blob_error(exc) from exc

    return doc_record


async def delete_document(doc_id: str) -> bool:
    """Delete a document, its PDF blob, extracted pages, and indexed chunks."""
    if not _use_blob():
        docs = _read_local_json(DOCUMENTS_FILE, [])
        remaining_docs = [d for d in docs if d.get("id") != doc_id] if isinstance(docs, list) else []
        if len(remaining_docs) == len(docs if isinstance(docs, list) else []):
            return False

        _write_local_json(DOCUMENTS_FILE, remaining_docs)

        index = _read_local_json(INDEX_FILE, [])
        if isinstance(index, list):
            remaining_chunks = [c for c in index if c.get("document_id") != doc_id]
            _write_local_json(INDEX_FILE, remaining_chunks)

        pdf_path = UPLOADS_DIR / f"{doc_id}.pdf"
        if pdf_path.exists():
            pdf_path.unlink()

        text_path = TEXTS_DIR / f"{doc_id}.json"
        if text_path.exists():
            text_path.unlink()
        return True

    doc = await get_document(doc_id)
    if not doc:
        return False

    targets = [
        path
        for path in (
            doc.get("blob_pathname"),
            _meta_pathname(doc_id),
            _text_pathname(doc_id),
            _index_pathname(doc_id),
        )
        if path
    ]
    try:
        await blob.delete_blob(targets)
    except Exception as exc:
        raise _translate_blob_error(exc) from exc

    return True


async def _load_index_chunks(document_id: str | None = None) -> list[dict]:
    if not _use_blob():
        index = _read_local_json(INDEX_FILE, [])
        return index if isinstance(index, list) else []

    try:
        if document_id:
            data = await _get_blob_json(_index_pathname(document_id), [])
            return data if isinstance(data, list) else []

        pathnames = await _list_blob_pathnames(INDEX_PREFIX)
        if not pathnames:
            return []
        per_doc = await asyncio.gather(
            *[_get_blob_json(path, []) for path in pathnames]
        )
    except Exception as exc:
        raise _translate_blob_error(exc) from exc

    chunks: list[dict] = []
    for item in per_doc:
        if isinstance(item, list):
            chunks.extend(item)
    return chunks


async def retrieve_top_chunks(
    query: str,
    top_k: int = 5,
    doc_type: str | None = None,
    document_id: str | None = None,
) -> list[dict]:
    """Embed query and return top_k most similar chunks using cosine similarity."""
    index = await _load_index_chunks(document_id=document_id)
    if not index:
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

    query_vecs = await asyncio.to_thread(embed_texts, [query])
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
