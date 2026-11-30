"""Route handlers for POST /api/entries and POST /api/entries/{id}/void."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import CreateEntryRequest
from app.services.ledger import create_entry, void_entry
from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/entries", tags=["entries"])


@router.post("")
def post_entry(payload: CreateEntryRequest) -> JSONResponse:
    """Save a confirmed ledger entry (idempotent by client_request_id)."""
    if payload.customer_id is None and not (
        payload.customer_name and payload.customer_name.strip()
    ):
        raise AppError(
            status_code=400,
            code="invalid_name",
            message="Customer name is required when creating a new customer.",
        )

    with get_db() as conn:
        try:
            entry, customer, created_new = create_entry(
                conn,
                customer_id=payload.customer_id,
                customer_name=payload.customer_name,
                entry_type=payload.type,
                amount=payload.amount,
                language=payload.language,
                spoken_text=payload.spoken_text,
                client_request_id=payload.client_request_id,
            )
        except LookupError as exc:
            raise AppError(
                status_code=404,
                code="customer_not_found",
                message=str(exc),
            ) from exc
        except ValueError as exc:
            raise AppError(
                status_code=400,
                code="invalid_name",
                message=str(exc),
            ) from exc

    status_code = 201 if created_new else 200
    return JSONResponse(
        status_code=status_code,
        content={"entry": entry, "customer": customer},
    )


@router.post("/{entry_id}/void")
def post_void_entry(entry_id: int) -> dict[str, Any]:
    """Void an existing entry by ID (R10)."""
    with get_db() as conn:
        try:
            return void_entry(conn, entry_id)
        except LookupError as exc:
            raise AppError(
                status_code=404,
                code="entry_not_found",
                message=str(exc),
            ) from exc
