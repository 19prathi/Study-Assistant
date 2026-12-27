# Study Assistant

A local-first web app where students upload study PDFs and past question papers, ask questions with page-level citations, draft 2/5/10-mark exam answers, analyze repeated topics across papers, generate a day-wise study plan, and practice viva oral exams. Powered by FastAPI, Bootstrap 5, `pypdf`, `numpy`, and the Gemini API (`google-genai`).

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
  main.py            # FastAPI routes, validation, error handling, static file serving
  pdf_utils.py       # pypdf page extraction and 800-word / 100-word overlap chunking
  rag.py             # Local JSON persistence (data/) and numpy cosine similarity retrieval
  gemini.py          # google-genai SDK wrapper (text, JSON, and embeddings)
  prompts.py         # Prompt templates for QA, exam answers, paper analysis, planner, viva
  data/              # Uploaded PDFs, extracted page texts, and vector index JSON (gitignored)
  static/
    index.html       # Single-page Bootstrap 5 interface with collapsible sidebar
    app.js           # Client state, safe HTML escaping, and API integration
    style.css        # Minimal layout and monochrome theme overrides
  requirements.txt
  .env.example
  .gitignore
  README.md
```

### RAG Flow

1. Extract text page by page from uploaded PDFs via `pypdf`.
2. Split each page into chunks of up to 800 words with 100-word overlap, preserving `filename` and `page`.
3. Embed chunks with `GEMINI_EMBED_MODEL` and persist them in `data/index.json`.
4. On `/api/ask` or `/api/answer`, embed the query, compute cosine similarity with `numpy`, and select the top 5 chunks.
5. Pass those chunks and the prompt to `GEMINI_MODEL` and return the response alongside deduplicated `(filename, page)` sources.

## Setup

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

   Copy `.env.example` to `.env` and set your Gemini API key:

   ```env
   GEMINI_API_KEY=your_actual_api_key
   GEMINI_MODEL=gemini-3.5-flash-lite
   GEMINI_EMBED_MODEL=gemini-embedding-001
   ```

4. Run the application:

   ```bash
   uvicorn main:app --reload
   ```

   Open `http://127.0.0.1:8000` in your browser.

## API Endpoints

| Route | Method | Input | Output |
|---|---|---|---|
| `/api/documents` | `GET` | None | `{ "documents": [...] }` |
| `/api/documents` | `POST` | Multipart `file` (PDF), `type` (`notes` \| `paper`) | Document metadata |
| `/api/documents/{id}/pages` | `GET` | Path `id` | Document metadata and extracted pages |
| `/api/documents/{id}` | `DELETE` | Path `id` | `{ "success": true, "id": "..." }` |
| `/api/ask` | `POST` | `{ "question": "..." }` | `{ "answer": "...", "sources": [...] }` |
| `/api/answer` | `POST` | `{ "question": "...", "marks": 2 \| 5 \| 10 }` | `{ "answer": "...", "marks": ..., "sources": [...] }` |
| `/api/analyze` | `POST` | `{ "paper_ids": [...] }` | `{ "topics": [...], "questions": [...] }` |
| `/api/plan` | `POST` | `{ "date": "YYYY-MM-DD", "hours": 3, "topics": "..." }` | `{ "exam_date": "...", "hours_per_day": ..., "plan": [...] }` |
| `/api/viva/question` | `POST` | `{ "document_id": "...", "asked": [...] }` | `{ "question": "..." }` |
| `/api/viva/evaluate` | `POST` | `{ "document_id": "...", "question": "...", "answer": "..." }` | `{ "score": ..., "feedback": {...} }` |

All error responses return `{ "error": "readable message" }`.
