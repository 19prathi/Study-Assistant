"""Gemini API client wrapper using the google-genai SDK."""

import json
import os
import re
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_EMBED_MODEL = "gemini-embedding-001"
EMBED_BATCH_SIZE = 50


class GeminiServiceError(Exception):
    """Error raised for Gemini configuration, rate limit, or response failures."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _get_api_key() -> str:
    load_dotenv(override=True)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        raise GeminiServiceError(
            "GEMINI_API_KEY is not configured. Add a valid key to .env on the backend.",
            status_code=503,
        )
    return api_key


def get_model_names() -> tuple[str, str]:
    load_dotenv(override=True)
    model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    embed_model = os.getenv("GEMINI_EMBED_MODEL", DEFAULT_EMBED_MODEL).strip() or DEFAULT_EMBED_MODEL
    return model, embed_model


def _get_client() -> genai.Client:
    return genai.Client(
        api_key=_get_api_key(),
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(
                attempts=2,
                initial_delay=1.0,
                max_delay=4.0,
            )
        ),
    )


def _translate_api_error(exc: Exception) -> GeminiServiceError:
    if isinstance(exc, GeminiServiceError):
        return exc
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None) or 502
        msg = getattr(exc, "message", None) or str(exc)
        if code == 429 or "RESOURCE_EXHAUSTED" in msg.upper() or "RATE" in msg.upper():
            return GeminiServiceError(
                "Gemini API rate limit reached. Please wait a moment and try again.",
                status_code=429,
            )
        if code in (401, 403) or "API_KEY" in msg.upper():
            return GeminiServiceError(
                "Gemini API authentication failed. Check GEMINI_API_KEY in .env.",
                status_code=502,
            )
        if code == 503 or "UNAVAILABLE" in msg.upper():
            return GeminiServiceError(
                "Gemini model is temporarily experiencing high demand (503). Please try again in a moment.",
                status_code=503,
            )
        return GeminiServiceError(f"Gemini API error ({code}): {msg}", status_code=502)
    return GeminiServiceError(f"AI service request failed: {exc}", status_code=502)


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Generate vector embeddings for a list of strings using GEMINI_EMBED_MODEL."""
    if not texts:
        return []

    client = _get_client()
    _, embed_model = get_model_names()
    all_embeddings: list[list[float]] = []

    try:
        for i in range(0, len(texts), EMBED_BATCH_SIZE):
            batch = texts[i : i + EMBED_BATCH_SIZE]
            response = client.models.embed_content(
                model=embed_model,
                contents=batch,
            )
            if not response.embeddings:
                raise GeminiServiceError("Gemini returned empty embeddings.", status_code=502)
            for item in response.embeddings:
                all_embeddings.append(list(item.values))
    except Exception as exc:
        raise _translate_api_error(exc) from exc

    return all_embeddings


def generate_text(prompt: str) -> str:
    """Generate plain text from Gemini using GEMINI_MODEL."""
    client = _get_client()
    model, _ = get_model_names()
    try:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
        )
    except Exception as exc:
        raise _translate_api_error(exc) from exc

    text = (response.text or "").strip()
    if not text:
        raise GeminiServiceError("Gemini returned an empty response.", status_code=502)
    return text


def _strip_code_fences(raw: str) -> str:
    cleaned = raw.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return cleaned


def generate_json(prompt: str) -> Any:
    """Generate and parse a JSON response from Gemini."""
    client = _get_client()
    model, _ = get_model_names()
    try:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
    except Exception as exc:
        raise _translate_api_error(exc) from exc

    raw_text = (response.text or "").strip()
    if not raw_text:
        raise GeminiServiceError("Gemini returned an empty JSON response.", status_code=502)

    cleaned = _strip_code_fences(raw_text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise GeminiServiceError(
            "AI returned malformed JSON. Please try again.",
            status_code=502,
        ) from exc
