"""FastAPI application factory, router registration, and error handlers for Voice Khata."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.config import get_llm_api_key, get_log_level
from app.db import init_db
from app.errors import AppError
from app.routes import customers, demo, entries, voice
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

LOG_LEVEL = get_log_level()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("voice-khata")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite schema and log operating mode on startup."""
    init_db()
    if not get_llm_api_key():
        logger.info("LLM_API_KEY not set — starting in demo mode (deterministic rule engine).")
    else:
        logger.info("LLM_API_KEY detected — starting with optional LLM assist enabled.")
    yield


def _validation_error_code(exc: RequestValidationError) -> tuple[str, str]:
    """Map Pydantic validation errors to standard Voice Khata error codes."""
    errors = exc.errors()
    if not errors:
        return "validation_error", "Invalid request payload."

    first = errors[0]
    loc = [str(part) for part in first.get("loc", ())]
    field = loc[-1] if loc else ""
    msg = str(first.get("msg", "Invalid value."))

    if field == "amount":
        return "invalid_amount", "Amount must be between 1 and 10,000,000"
    if field in {"customer_name", "name"}:
        return "invalid_name", "Customer name must be between 1 and 60 characters"
    if field == "language":
        return "invalid_language", "Language must be one of en-IN, hi-IN, ta-IN"
    if field == "text":
        return "invalid_text", "Text must be between 1 and 300 characters"
    if field == "type":
        return "invalid_type", "Entry type must be credit or payment"
    return "validation_error", msg


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    application = FastAPI(
        title="Voice Khata API",
        version="0.2.0",
        lifespan=lifespan,
    )

    @application.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        code, message = _validation_error_code(exc)
        return JSONResponse(
            status_code=400,
            content={"error": {"code": code, "message": message}},
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": f"http_{exc.status_code}",
                    "message": str(exc.detail),
                }
            },
        )

    @application.get("/health")
    def health() -> dict[str, str]:
        """Healthcheck endpoint used by Docker Compose and load balancers."""
        return {"status": "ok"}

    application.include_router(voice.router)
    application.include_router(entries.router)
    application.include_router(customers.router)
    application.include_router(demo.router)

    return application


app = create_app()
