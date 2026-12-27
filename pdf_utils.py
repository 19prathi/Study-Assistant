"""PDF text extraction and word-based chunking utilities."""

import io
from pathlib import Path
from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_PDF_BYTES = 10 * 1024 * 1024  # 10 MB
CHUNK_WORDS = 800
CHUNK_OVERLAP = 100


def _clean_text(text: str) -> str:
    """Normalize extracted PDF text while preserving readable spacing."""
    cleaned = text.replace("\x00", " ")
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def extract_pages(source: bytes | bytearray | memoryview | str | Path) -> tuple[int, list[dict]]:
    """Extract text page by page from PDF bytes or a file path.

    Returns (total_page_count, list of {"page": int, "text": str}).
    Raises ValueError if the PDF is invalid, encrypted, or has no extractable text.
    """
    try:
        if isinstance(source, (bytes, bytearray, memoryview)):
            reader = PdfReader(io.BytesIO(bytes(source)))
        else:
            reader = PdfReader(str(Path(source)))
    except (PdfReadError, Exception) as exc:
        raise ValueError(f"Could not read PDF file: {exc}") from exc

    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported. Please upload an unlocked PDF.")

    total_pages = len(reader.pages)
    if total_pages == 0:
        raise ValueError("The uploaded PDF contains no pages.")

    pages: list[dict] = []
    for page_num, page in enumerate(reader.pages, start=1):
        try:
            raw_text = page.extract_text() or ""
        except Exception:
            raw_text = ""
        text = _clean_text(raw_text)
        if text:
            pages.append({"page": page_num, "text": text})

    if not pages:
        raise ValueError(
            "No extractable text found in this PDF. It appears to be scanned or image-only."
        )

    return total_pages, pages


def chunk_pages(
    pages: list[dict],
    document_id: str,
    filename: str,
    doc_type: str,
    chunk_words: int = CHUNK_WORDS,
    overlap: int = CHUNK_OVERLAP,
) -> list[dict]:
    """Split extracted PDF pages into overlapping word chunks with source metadata."""
    if chunk_words <= overlap:
        raise ValueError("chunk_words must be greater than overlap.")

    step = chunk_words - overlap
    chunks: list[dict] = []
    chunk_counter = 0

    for page_item in pages:
        page_num = page_item["page"]
        words = page_item["text"].split()
        if not words:
            continue

        if len(words) <= chunk_words:
            chunks.append(
                {
                    "id": f"{document_id}_c{chunk_counter}",
                    "document_id": document_id,
                    "filename": filename,
                    "doc_type": doc_type,
                    "page": page_num,
                    "chunk_index": chunk_counter,
                    "text": " ".join(words),
                }
            )
            chunk_counter += 1
            continue

        start = 0
        while start < len(words):
            end = min(start + chunk_words, len(words))
            chunk_text = " ".join(words[start:end])
            chunks.append(
                {
                    "id": f"{document_id}_c{chunk_counter}",
                    "document_id": document_id,
                    "filename": filename,
                    "doc_type": doc_type,
                    "page": page_num,
                    "chunk_index": chunk_counter,
                    "text": chunk_text,
                }
            )
            chunk_counter += 1
            if end >= len(words):
                break
            start += step

    return chunks
