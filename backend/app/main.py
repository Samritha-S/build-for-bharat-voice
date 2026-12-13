"""FastAPI application factory, security middleware, router registration, and error handlers."""

import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.config import (
    get_allowed_origins,
    get_llm_api_key,
    get_log_level,
    get_max_request_body_bytes,
    get_max_voice_audio_bytes,
    get_trusted_hosts,
    is_production,
)
from app.db import init_db
from app.errors import AppError
from app.routes import (
    audit,
    auth,
    customers,
    deliveries,
    demo,
    entries,
    inventory,
    lost_sales,
    overview,
    promises,
    security,
    voice,
)
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

LOG_LEVEL = get_log_level()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("voice-khata")

_CSP_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "media-src 'self' blob:; "
    "style-src 'self'; "
    "script-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "worker-src 'self'; "
    "manifest-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


class SecurityHeadersAndLimitsMiddleware(BaseHTTPMiddleware):
    """Enforce maximum request body size and attach defense-in-depth HTTP headers."""

    async def dispatch(self, request: Request, call_next):
        max_bytes = (
            get_max_voice_audio_bytes()
            if request.url.path == "/api/voice/transcribe"
            else get_max_request_body_bytes()
        )
        content_len = request.headers.get("content-length")
        if content_len is not None:
            try:
                if int(content_len) > max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "error": {
                                "code": "payload_too_large",
                                "message": "Request body exceeds maximum allowed size.",
                            }
                        },
                    )
            except ValueError:
                pass

        if request.method in {"POST", "PUT", "PATCH"}:
            body = await request.body()
            if len(body) > max_bytes:
                return JSONResponse(
                    status_code=413,
                    content={
                        "error": {
                            "code": "payload_too_large",
                            "message": "Request body exceeds maximum allowed size.",
                        }
                    },
                )

        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", _CSP_POLICY)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "microphone=(self), on-device-speech-recognition=(self), camera=(), geolocation=()",
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
        elif request.url.path == "/sw.js":
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Service-Worker-Allowed"] = "/"
        elif request.url.path.startswith(("/fonts/", "/img/")):
            response.headers.setdefault("Cache-Control", "public, max-age=604800")
        else:
            response.headers.setdefault("Cache-Control", "no-cache, must-revalidate")

        forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
        if is_production() or request.url.scheme == "https" or forwarded_proto == "https":
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response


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
    if field == "language" or "languages_to_try" in loc:
        from app.languages import get_phase1_codes

        supported = ", ".join(get_phase1_codes())
        return "invalid_language", f"Language must be one of {supported}"
    if field == "text":
        return "invalid_text", "Text must be between 1 and 300 characters"
    if field == "type":
        return "invalid_type", "Entry type must be credit or payment"
    if field == "shop_name":
        return "invalid_shop_name", "Shop name must be between 1 and 80 characters."
    if field == "username":
        return "invalid_username", "Username must be 3-60 characters (letters, numbers, ., _, -)."
    if field == "password":
        return "weak_password", "Password must be between 10 and 128 characters."
    return "validation_error", msg


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    prod = is_production()
    application = FastAPI(
        title="Voice Khata API",
        version="0.3.0",
        lifespan=lifespan,
        docs_url=None if prod else "/docs",
        redoc_url=None if prod else "/redoc",
        openapi_url=None if prod else "/openapi.json",
    )

    # Middlewares (outermost added last: TrustedHost -> CORS -> SecurityHeadersAndLimits)
    application.add_middleware(SecurityHeadersAndLimitsMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=get_allowed_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Accept"],
    )
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=get_trusted_hosts(),
    )

    @application.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        err_body = {"code": exc.code, "message": exc.message}
        if exc.details is not None:
            err_body["details"] = exc.details
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": err_body},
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

    @application.exception_handler(sqlite3.Error)
    async def handle_db_error(_: Request, exc: sqlite3.Error) -> JSONResponse:
        logger.error("Database operation failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "database_unavailable",
                    "message": "Database service is temporarily unavailable.",
                }
            },
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected error occurred.",
                }
            },
        )

    @application.get("/health")
    def health() -> dict[str, str]:
        """Healthcheck endpoint used by Docker Compose and load balancers."""
        return {"status": "ok"}

    application.include_router(auth.router)
    application.include_router(voice.public_languages_router)
    application.include_router(voice.router)
    application.include_router(entries.router)
    application.include_router(customers.router)
    application.include_router(demo.router)
    application.include_router(promises.router)
    application.include_router(lost_sales.router)
    application.include_router(deliveries.router)
    application.include_router(inventory.router)
    application.include_router(overview.router)
    application.include_router(security.router)
    application.include_router(audit.router)

    return application


app = create_app()
