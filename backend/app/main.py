"""Minimal FastAPI backend for the voice-first web app skeleton.

Exposes:
- GET /health       -> Liveness check returning {"status": "ok"}
- POST /api/process -> Accepts speech transcript and returns a JSON reply.
                       Falls back to a placeholder echo ("demo mode") when
                       LLM_API_KEY is not configured.
"""

import logging
import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

# Configure structured-enough standard logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("voice-backend")

# Optional secret key; when absent or blank, the app runs in demo mode.
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
IS_DEMO_MODE = not bool(LLM_API_KEY)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Log operating mode on application startup."""
    if IS_DEMO_MODE:
        logger.info("LLM_API_KEY not set — starting in demo mode (mock fallback).")
    else:
        logger.info("LLM_API_KEY detected — starting in live mode.")
    yield


app = FastAPI(
    title="Build for Bharat Voice API",
    version="0.1.0",
    lifespan=lifespan,
)


class ProcessRequest(BaseModel):
    """Payload sent by the frontend after speech recognition."""

    transcript: str = Field(..., description="Recognized speech text from the user.")
    language: Literal["en-IN", "hi-IN", "ta-IN"] = Field(
        default="en-IN",
        description="BCP-47 language tag matching the frontend speech recognizer.",
    )


class ProcessResponse(BaseModel):
    """JSON reply returned to the frontend for speech synthesis."""

    reply: str
    language: str
    mode: Literal["demo", "live"]


def generate_demo_reply(transcript: str, language: str) -> str:
    """Return a language-aware placeholder echo when no LLM key is configured.

    Replace or extend this function when plugging in real domain logic.
    """
    cleaned = transcript.strip()
    if not cleaned:
        return "I did not catch that. Please try speaking again."

    prefixes = {
        "en-IN": "You said:",
        "hi-IN": "आपने कहा:",
        "ta-IN": "நீங்கள் சொன்னது:",
    }
    prefix = prefixes.get(language, "You said:")
    return f"{prefix} {cleaned}"


def generate_live_reply(transcript: str, language: str) -> str:
    """Placeholder hook for real LLM / business logic when LLM_API_KEY is set."""
    # TODO: Plug in actual LLM or domain pipeline using LLM_API_KEY.
    return generate_demo_reply(transcript, language)


@app.get("/health")
def health() -> dict[str, str]:
    """Healthcheck endpoint used by Docker Compose and load balancers."""
    return {"status": "ok"}


@app.post("/api/process", response_model=ProcessResponse)
def process_transcript(payload: ProcessRequest) -> ProcessResponse:
    """Process a recognized speech transcript and return a spoken-ready reply."""
    if IS_DEMO_MODE:
        logger.info("Processing request in demo mode (lang=%s).", payload.language)
        reply = generate_demo_reply(payload.transcript, payload.language)
        return ProcessResponse(reply=reply, language=payload.language, mode="demo")

    reply = generate_live_reply(payload.transcript, payload.language)
    return ProcessResponse(reply=reply, language=payload.language, mode="live")
