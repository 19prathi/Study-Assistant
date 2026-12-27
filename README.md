# Study Assistant

A web app where students upload study PDFs and past question papers, ask questions with page-level citations, draft 2/5/10-mark exam answers, analyze repeated topics across papers, generate a day-wise study plan, and practice viva oral exams. Powered by FastAPI, Bootstrap 5, `pypdf`, `numpy`, Vercel Blob (`vercel-blob`), and the Gemini API (`google-genai`).

## Features

- **Dashboard**: Counts for study notes, question papers, and indexed pages, uploaded file list, and direct shortcuts to every tool.
- **Documents**: Upload text-based PDFs up to 10 MB as `Study Notes` or `Question Paper`, inspect page-by-page extracted text, and delete documents. Rejects scanned/image-only PDFs with no extractable text.
- **Ask**: RAG-based question answering over uploaded documents using cosine similarity (`numpy`) over Gemini embeddings, returning `"Not found in your documents."` when unsupported and citing file name and page numbers when found.
- **Answers**: Generates structured 2, 5, or 10-mark exam answers grounded in the uploaded material with citations.
- **Paper Analysis**: Analyzes selected question papers to produce a topic frequency table (occurrences, total marks, sample questions) and likely important questions.
- **Study Planner**: Builds a day-wise schedule from today until the day before the exam date, prioritizing frequent topics and reserving the final day for revision.
- **Viva Simulator**: Asks one non-repeating viva question at a time from a chosen document, evaluates each answer from 0 to 10 with strengths, gaps, and a model answer, and displays a final session summary.

## Architecture

```text
study-assistant/
  main.py            # FastAPI routes, OIDC header middleware, validation, static file serving
  pdf_utils.py       # In-memory pypdf page extraction and 800-word / 100-word overlap chunking
  rag.py             # Private Vercel Blob storage (pdfs/, metadata/, texts/, index/) + numpy cosine retrieval
  gemini.py          # google-genai SDK wrapper (text, JSON, and embeddings)
  prompts.py         # Prompt templates for QA, exam answers, paper analysis, planner, viva
  api/
    blob-upload.js   # Node.js serverless endpoint issuing scoped presigned PUT URLs for >4 MB PDFs
  static/
    index.html       # Single-page Bootstrap 5 interface with collapsible sidebar
    app.js           # Client state, safe HTML escaping, direct-to-Blob upload for >4 MB, API calls
    style.css        # Minimal layout and monochrome theme overrides
  vercel.json        # Routes /api/blob-upload -> Node, /static -> static CDN, /* -> FastAPI
  package.json       # @vercel/blob dependency for api/blob-upload.js
  requirements.txt   # Python dependencies including vercel-blob
  .env.example
  .gitignore
  README.md
```

### Storage & RAG Flow

1. PDFs `<= 4 MB` upload to `POST /api/documents`; PDFs `> 4 MB` (up to `10 MB`) obtain a scoped presigned `PUT` URL from `POST /api/blob-upload`, upload directly to private Vercel Blob (`pdfs/{id}/{filename}`), and finalize via `POST /api/documents/ingest`.
2. `pypdf` extracts text page by page from PDF bytes in memory (no `/var/task/data` or `/tmp` writes).
3. Text is split into ~800-word chunks with 100-word overlap, preserving `filename` and `page`.
4. Chunks are embedded with `GEMINI_EMBED_MODEL` and stored per document in private Vercel Blob (`metadata/{id}.json`, `texts/{id}.json`, `index/{id}.json`).
5. On `/api/ask` or `/api/answer`, the query is embedded, compared with `numpy` cosine similarity across indexed chunks, and the top 5 chunks are sent to `GEMINI_MODEL`.

## Local Setup

1. Create and activate a virtual environment:

   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # macOS / Linux:
   source .venv/bin/activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Configure environment variables:

   Copy `.env.example` to `.env`:

   ```env
   GEMINI_API_KEY=your_actual_api_key
   GEMINI_MODEL=gemini-3.5-flash-lite
   GEMINI_EMBED_MODEL=gemini-embedding-001
   BLOB_READ_WRITE_TOKEN=your_vercel_blob_rw_token
   ```

   *(If `BLOB_READ_WRITE_TOKEN` is omitted locally, `rag.py` falls back to local `data/` JSON for offline development; on Vercel, Blob storage is always required.)*

4. Run the application:

   ```bash
   uvicorn main:app --reload
   ```

   Open `http://127.0.0.1:8000` in your browser.

## Vercel Deployment

1. Connect the private Vercel Blob Store (`study-assistant-blob`) to your Vercel project (`study-assistant`).
2. Ensure Vercel Project Environment Variables include:
   - `GEMINI_API_KEY`
   - `GEMINI_MODEL=gemini-3.5-flash-lite`
   - `GEMINI_EMBED_MODEL=gemini-embedding-001`
   - `BLOB_STORE_ID` (with OIDC enabled in Vercel Project Settings -> Security) and/or `BLOB_READ_WRITE_TOKEN`.
3. Deploy via Git push or `vercel --prod`.

## API Endpoints

| Route | Method | Input | Output |
|---|---|---|---|
| `/api/documents` | `GET` | None | `{ "documents": [...] }` |
| `/api/documents` | `POST` | Multipart `file` (PDF), `type` (`notes` \| `paper`) | Document metadata |
| `/api/blob-upload` | `POST` | `{ "filename": "...", "size": ..., "type": "..." }` | Presigned private `PUT` URL & headers |
| `/api/documents/ingest` | `POST` | `{ "doc_id": "...", "pathname": "...", "filename": "...", "type": "..." }` | Document metadata |
| `/api/documents/{id}/pages` | `GET` | Path `id` | Document metadata and extracted pages |
| `/api/documents/{id}` | `DELETE` | Path `id` | `{ "success": true, "id": "..." }` |
| `/api/ask` | `POST` | `{ "question": "..." }` | `{ "answer": "...", "sources": [...] }` |
| `/api/answer` | `POST` | `{ "question": "...", "marks": 2 \| 5 \| 10 }` | `{ "answer": "...", "marks": ..., "sources": [...] }` |
| `/api/analyze` | `POST` | `{ "paper_ids": [...] }` | `{ "topics": [...], "questions": [...] }` |
| `/api/plan` | `POST` | `{ "date": "YYYY-MM-DD", "hours": 3, "topics": "..." }` | `{ "exam_date": "...", "hours_per_day": ..., "plan": [...] }` |
| `/api/viva/question` | `POST` | `{ "document_id": "...", "asked": [...] }` | `{ "question": "..." }` |
| `/api/viva/evaluate` | `POST` | `{ "document_id": "...", "question": "...", "answer": "..." }` | `{ "score": ..., "feedback": {...} }` |

All error responses return `{ "error": "readable message" }`.
