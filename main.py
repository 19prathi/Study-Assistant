"""FastAPI application and API routes for Study Assistant."""

import asyncio
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from vercel.headers import HeadersContext

from gemini import GeminiServiceError, generate_json, generate_text, get_model_names
from pdf_utils import MAX_PDF_BYTES
from prompts import (
    EXAM_ANSWER_PROMPT,
    PAPER_ANALYSIS_PROMPT,
    QUESTION_ANSWERING_PROMPT,
    STUDY_PLANNER_PROMPT,
    VIVA_EVALUATE_PROMPT,
    VIVA_QUESTION_PROMPT,
)
from rag import (
    StorageServiceError,
    deduplicate_sources,
    delete_document,
    format_chunks_for_prompt,
    get_document,
    get_document_chunks,
    get_document_pages,
    ingest_uploaded_pdf,
    list_documents,
    retrieve_top_chunks,
    save_and_index_pdf,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Study Assistant", version="1.0.0")


@app.middleware("http")
async def vercel_headers_middleware(request: Request, call_next):
    with HeadersContext(dict(request.headers)).use():
        return await call_next(request)


@app.exception_handler(StorageServiceError)
async def storage_error_handler(_request: Request, exc: StorageServiceError):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message})


@app.exception_handler(GeminiServiceError)
async def gemini_error_handler(_request: Request, exc: GeminiServiceError):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message})


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else "Request failed."
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    errors = exc.errors()
    if errors:
        first = errors[0]
        loc = " -> ".join(str(x) for x in first.get("loc", []) if x != "body")
        msg = first.get("msg", "Invalid input.")
        readable = f"{loc}: {msg}" if loc else msg
    else:
        readable = "Invalid request payload."
    return JSONResponse(status_code=422, content={"error": readable})


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"error": f"Internal server error: {exc}"},
    )


class IngestRequest(BaseModel):
    doc_id: str
    pathname: str
    filename: str
    type: str = "notes"


class AskRequest(BaseModel):
    question: str


class AnswerRequest(BaseModel):
    question: str
    marks: int


class AnalyzeRequest(BaseModel):
    paper_ids: list[str] = Field(default_factory=list)


class PlanRequest(BaseModel):
    date: str
    hours: float
    topics: list[str] | str


class VivaQuestionRequest(BaseModel):
    document_id: str
    asked: list[str] = Field(default_factory=list)


class VivaOption(BaseModel):
    label: str
    text: str


class VivaEvaluateRequest(BaseModel):
    document_id: str
    question: str
    answer: str
    options: list[VivaOption] = Field(default_factory=list)
    correct_option: str | None = None
    explanation: str | None = None


@app.get("/api/health")
async def health():
    model, embed_model = get_model_names()
    return {"status": "ok", "model": model, "embed_model": embed_model}


@app.get("/api/documents")
async def api_list_documents():
    return {"documents": await list_documents()}


@app.get("/api/documents/{doc_id}/pages")
async def api_get_document_pages(doc_id: str):
    doc = await get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    pages = await get_document_pages(doc_id)
    return {"document": doc, "pages": pages}


@app.post("/api/documents")
async def api_upload_document(
    file: UploadFile = File(...),
    type: str = Form("notes"),
):
    doc_type = type.strip().lower()
    if doc_type not in ("notes", "paper"):
        raise HTTPException(status_code=400, detail="Document type must be 'notes' or 'paper'.")

    filename = file.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="The uploaded PDF file is empty.")
    if len(content) > MAX_PDF_BYTES:
        raise HTTPException(status_code=400, detail="PDF file exceeds the 10 MB size limit.")

    try:
        record = await save_and_index_pdf(filename=filename, content=content, doc_type=doc_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return record


@app.post("/api/documents/ingest")
async def api_ingest_document(payload: IngestRequest):
    doc_type = payload.type.strip().lower()
    try:
        record = await ingest_uploaded_pdf(
            doc_id=payload.doc_id,
            blob_pathname=payload.pathname.strip(),
            filename=payload.filename.strip(),
            doc_type=doc_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return record


@app.delete("/api/documents/{doc_id}")
async def api_delete_document(doc_id: str):
    deleted = await delete_document(doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"success": True, "id": doc_id}


@app.post("/api/ask")
async def api_ask(payload: AskRequest):
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Please enter a question.")

    chunks = await retrieve_top_chunks(query=question, top_k=5)
    if not chunks:
        raise HTTPException(
            status_code=400,
            detail="No indexed documents found. Upload at least one study PDF first.",
        )

    prompt = QUESTION_ANSWERING_PROMPT.format(
        chunks=format_chunks_for_prompt(chunks),
        question=question,
    )
    answer = await asyncio.to_thread(generate_text, prompt)

    not_found = "not found in your documents" in answer.lower()
    sources = [] if not_found else deduplicate_sources(chunks)
    return {"answer": answer, "sources": sources}


@app.post("/api/answer")
async def api_answer(payload: AnswerRequest):
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Please enter a question.")
    if payload.marks not in (2, 5, 10):
        raise HTTPException(status_code=400, detail="Marks must be 2, 5, or 10.")

    chunks = await retrieve_top_chunks(query=question, top_k=5)
    if not chunks:
        raise HTTPException(
            status_code=400,
            detail="No indexed documents found. Upload at least one study PDF first.",
        )

    prompt = EXAM_ANSWER_PROMPT.format(
        marks=payload.marks,
        chunks=format_chunks_for_prompt(chunks),
        question=question,
    )
    answer = await asyncio.to_thread(generate_text, prompt)

    not_found = "not found in your documents" in answer.lower()
    sources = [] if not_found else deduplicate_sources(chunks)
    return {"answer": answer, "marks": payload.marks, "sources": sources}


def _validate_analysis_json(data: Any) -> dict:
    if not isinstance(data, dict):
        raise GeminiServiceError("Paper analysis returned an unexpected format.", status_code=502)

    raw_topics = data.get("topics")
    raw_questions = data.get("questions")
    if not isinstance(raw_topics, list) or not isinstance(raw_questions, list):
        raise GeminiServiceError(
            "Paper analysis JSON is missing required 'topics' or 'questions' lists.",
            status_code=502,
        )

    topics: list[dict] = []
    for item in raw_topics:
        if not isinstance(item, dict):
            continue
        topic_name = str(item.get("topic", "")).strip()
        if not topic_name:
            continue
        try:
            count = int(item.get("count", 1))
        except (TypeError, ValueError):
            count = 1
        try:
            total_marks = int(round(float(item.get("total_marks", 0))))
        except (TypeError, ValueError):
            total_marks = 0
        samples_raw = item.get("sample_questions", [])
        samples = (
            [str(q).strip() for q in samples_raw if str(q).strip()]
            if isinstance(samples_raw, list)
            else []
        )
        topics.append(
            {
                "topic": topic_name,
                "count": max(1, count),
                "total_marks": max(0, total_marks),
                "sample_questions": samples,
            }
        )

    topics.sort(key=lambda t: (t["count"], t["total_marks"]), reverse=True)

    questions: list[dict] = []
    for item in raw_questions:
        if not isinstance(item, dict):
            continue
        q_text = str(item.get("question", "")).strip()
        if not q_text:
            continue
        try:
            q_marks = int(round(float(item.get("marks", 0))))
        except (TypeError, ValueError):
            q_marks = 0
        questions.append(
            {
                "question": q_text,
                "topic": str(item.get("topic", "")).strip() or "General",
                "marks": max(0, q_marks),
                "reason": str(item.get("reason", "")).strip(),
            }
        )

    return {"topics": topics, "questions": questions}


@app.post("/api/analyze")
async def api_analyze(payload: AnalyzeRequest):
    paper_ids = [pid.strip() for pid in payload.paper_ids if pid.strip()]
    if not paper_ids:
        raise HTTPException(status_code=400, detail="Select at least one question paper to analyze.")

    paper_sections: list[str] = []
    for pid in paper_ids:
        doc = await get_document(pid)
        if not doc:
            raise HTTPException(status_code=404, detail=f"Paper '{pid}' not found.")
        pages = await get_document_pages(pid)
        if not pages:
            raise HTTPException(
                status_code=400,
                detail=f"No extracted text available for '{doc['filename']}'.",
            )
        page_text = "\n\n".join(f"[Page {p['page']}]\n{p['text']}" for p in pages)
        paper_sections.append(f"=== Question Paper: {doc['filename']} ===\n{page_text}")

    combined_text = "\n\n".join(paper_sections)
    prompt = PAPER_ANALYSIS_PROMPT.format(text=combined_text)
    raw_json = await asyncio.to_thread(generate_json, prompt)
    return _validate_analysis_json(raw_json)


def _validate_plan_json(data: Any, exam_date: date) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get("plan"), list):
        raise GeminiServiceError("Study plan JSON is missing the 'plan' list.", status_code=502)

    plan_days: list[dict] = []
    for idx, item in enumerate(data["plan"], start=1):
        if not isinstance(item, dict):
            continue
        day_date_str = str(item.get("date", "")).strip()
        if day_date_str:
            try:
                parsed_date = date.fromisoformat(day_date_str)
                if parsed_date >= exam_date:
                    continue
            except ValueError:
                pass
        try:
            day_num = int(item.get("day", idx))
        except (TypeError, ValueError):
            day_num = idx
        try:
            hours = float(item.get("hours", 0))
        except (TypeError, ValueError):
            hours = 0.0
        topics = (
            [str(t).strip() for t in item.get("topics", []) if str(t).strip()]
            if isinstance(item.get("topics"), list)
            else []
        )
        tasks = (
            [str(t).strip() for t in item.get("tasks", []) if str(t).strip()]
            if isinstance(item.get("tasks"), list)
            else []
        )
        plan_days.append(
            {
                "day": day_num,
                "date": day_date_str,
                "hours": round(hours, 1),
                "topics": topics,
                "tasks": tasks,
                "is_revision": bool(item.get("is_revision", False)),
            }
        )

    if not plan_days:
        raise GeminiServiceError(
            "Generated study plan had no valid study days before the exam date.",
            status_code=502,
        )

    if not any(day["is_revision"] for day in plan_days):
        plan_days[-1]["is_revision"] = True

    return plan_days


@app.post("/api/plan")
async def api_plan(payload: PlanRequest):
    try:
        exam_date = date.fromisoformat(payload.date.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Exam date must be in YYYY-MM-DD format.") from exc

    today = date.today()
    if exam_date <= today:
        raise HTTPException(
            status_code=400,
            detail="Exam date must be in the future (at least tomorrow).",
        )

    if payload.hours <= 0 or payload.hours > 16:
        raise HTTPException(
            status_code=400,
            detail="Hours per day must be between 0.5 and 16.",
        )

    if isinstance(payload.topics, str):
        topics_list = [
            t.strip()
            for t in payload.topics.replace("\n", ",").split(",")
            if t.strip()
        ]
    else:
        topics_list = [str(t).strip() for t in payload.topics if str(t).strip()]

    if not topics_list:
        raise HTTPException(status_code=400, detail="Enter at least one topic.")

    last_study_date = exam_date - timedelta(days=1)
    prompt = STUDY_PLANNER_PROMPT.format(
        start_date=today.isoformat(),
        last_study_date=last_study_date.isoformat(),
        date=exam_date.isoformat(),
        hours=payload.hours,
        topics=", ".join(topics_list),
    )
    raw_json = await asyncio.to_thread(generate_json, prompt)
    plan = _validate_plan_json(raw_json, exam_date=exam_date)

    return {
        "exam_date": exam_date.isoformat(),
        "hours_per_day": payload.hours,
        "plan": plan,
    }


def _clean_option_text(text: str) -> str:
    cleaned = str(text or "").strip()
    if len(cleaned) >= 3 and cleaned[0].upper() in ("A", "B", "C", "D") and cleaned[1] in (".", ")", ":"):
        cleaned = cleaned[2:].strip()
    return cleaned


def _validate_viva_question_json(data: Any) -> dict:
    if not isinstance(data, dict):
        raise GeminiServiceError("Viva question returned an unexpected format.", status_code=502)

    question = str(data.get("question", "")).strip()
    raw_options = data.get("options")
    if not question or not isinstance(raw_options, list) or len(raw_options) < 4:
        raise GeminiServiceError(
            "AI failed to generate a valid 4-option multiple-choice question. Please try again.",
            status_code=502,
        )

    labels = ["A", "B", "C", "D"]
    options: list[dict[str, str]] = []
    for idx, label in enumerate(labels):
        item = raw_options[idx]
        if isinstance(item, dict):
            opt_text = _clean_option_text(item.get("text", ""))
        else:
            opt_text = _clean_option_text(str(item))
        if not opt_text:
            raise GeminiServiceError(
                "AI returned an empty multiple-choice option. Please try again.",
                status_code=502,
            )
        options.append({"label": label, "text": opt_text})

    raw_correct = str(data.get("correct_option", "")).strip().upper()
    if raw_correct and raw_correct[0] in labels:
        correct_option = raw_correct[0]
    else:
        raise GeminiServiceError(
            "AI returned an invalid correct option key. Please try again.",
            status_code=502,
        )

    explanation = str(data.get("explanation", "")).strip()
    return {
        "question": question,
        "options": options,
        "correct_option": correct_option,
        "explanation": explanation,
    }


@app.post("/api/viva/question")
async def api_viva_question(payload: VivaQuestionRequest):
    doc = await get_document(payload.document_id.strip())
    if not doc:
        raise HTTPException(status_code=404, detail="Selected document was not found.")

    chunks = await get_document_chunks(doc["id"])
    if not chunks:
        raise HTTPException(status_code=400, detail="Selected document has no indexed chunks.")

    asked = [q.strip() for q in payload.asked if q.strip()]
    start_idx = len(asked) % len(chunks)
    rotated = chunks[start_idx:] + chunks[:start_idx]
    selected_chunks = rotated[: min(4, len(rotated))]

    asked_str = "; ".join(asked) if asked else "None"
    prompt = VIVA_QUESTION_PROMPT.format(
        asked=asked_str,
        chunks=format_chunks_for_prompt(selected_chunks),
    )
    raw_json = await asyncio.to_thread(generate_json, prompt)
    return _validate_viva_question_json(raw_json)


def _validate_viva_eval_json(data: Any) -> dict:
    if not isinstance(data, dict):
        raise GeminiServiceError("Viva evaluation returned an unexpected format.", status_code=502)

    is_correct = data.get("is_correct")
    try:
        raw_score = float(data.get("score", 0))
    except (TypeError, ValueError):
        raw_score = 0.0
    score = round(min(10.0, max(0.0, raw_score)), 1)
    if score.is_integer():
        score = int(score)

    if is_correct is False or score == 0:
        is_correct_bool = False
        score = 0
        correct = "Incorrect — your answer does not match the study material."
    else:
        is_correct_bool = True if is_correct is True or score >= 6 else False
        correct = str(data.get("correct", "")).strip() or "No matching points identified."

    missing = str(data.get("missing", "")).strip() or "Nothing significant missing."
    model_answer = str(data.get("model_answer", "")).strip() or "Not available."

    return {
        "is_correct": is_correct_bool,
        "score": score,
        "feedback": {
            "correct": correct,
            "missing": missing,
            "model_answer": model_answer,
        },
    }


def _evaluate_mcq_deterministically(
    answer: str,
    options: list[VivaOption],
    correct_option: str,
    explanation: str | None,
) -> dict:
    correct_label = correct_option.strip().upper()[:1]
    option_map = {opt.label.strip().upper()[:1]: opt.text.strip() for opt in options}
    correct_text = option_map.get(correct_label, "")

    ans_clean = answer.strip()
    selected_label = ""
    if len(ans_clean) == 1 and ans_clean.upper() in option_map:
        selected_label = ans_clean.upper()
    elif len(ans_clean) >= 2 and ans_clean[0].upper() in option_map and ans_clean[1] in (".", ")", ":"):
        selected_label = ans_clean[0].upper()
    else:
        for lbl, txt in option_map.items():
            if ans_clean.lower() == txt.lower():
                selected_label = lbl
                break

    selected_text = option_map.get(selected_label, ans_clean)
    is_right = selected_label == correct_label and bool(correct_label)
    model_ans = f"Option {correct_label}: {correct_text}" if correct_text else f"Option {correct_label}"
    if explanation and explanation.strip():
        model_ans = f"{model_ans} — {explanation.strip()}"

    if is_right:
        return {
            "is_correct": True,
            "score": 10,
            "feedback": {
                "correct": f"Correct! You selected Option {selected_label}: {selected_text}.",
                "missing": "None.",
                "model_answer": model_ans,
            },
        }

    chosen_desc = (
        f"Option {selected_label}: {selected_text}"
        if selected_label and selected_text
        else ans_clean
    )
    return {
        "is_correct": False,
        "score": 0,
        "feedback": {
            "correct": f"Incorrect. You selected {chosen_desc}.",
            "missing": f"The correct choice is Option {correct_label}: {correct_text}." if correct_text else f"The correct choice is Option {correct_label}.",
            "model_answer": model_ans,
        },
    }


@app.post("/api/viva/evaluate")
async def api_viva_evaluate(payload: VivaEvaluateRequest):
    doc = await get_document(payload.document_id.strip())
    if not doc:
        raise HTTPException(status_code=404, detail="Selected document was not found.")

    question = payload.question.strip()
    answer = payload.answer.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Viva question is required.")
    if not answer:
        raise HTTPException(status_code=400, detail="Please select an answer.")

    if payload.correct_option and payload.options:
        return _evaluate_mcq_deterministically(
            answer=answer,
            options=payload.options,
            correct_option=payload.correct_option,
            explanation=payload.explanation,
        )

    chunks = await retrieve_top_chunks(
        query=question,
        top_k=5,
        document_id=doc["id"],
    )
    if not chunks:
        chunks = (await get_document_chunks(doc["id"]))[:5]

    prompt = VIVA_EVALUATE_PROMPT.format(
        chunks=format_chunks_for_prompt(chunks),
        question=question,
        answer=answer,
    )
    raw_json = await asyncio.to_thread(generate_json, prompt)
    return _validate_viva_eval_json(raw_json)


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/favicon.ico", include_in_schema=False)
async def serve_favicon():
    return FileResponse(str(STATIC_DIR / "favicon.ico"), media_type="image/x-icon")


@app.get("/")
async def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))
