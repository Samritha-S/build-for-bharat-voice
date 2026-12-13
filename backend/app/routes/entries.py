"""Route handlers for POST /api/entries and POST /api/entries/{id}/void."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import CorrectEntryRequest, CreateEntryRequest, VoidEntryRequest
from app.security import AuthContext, require_owner, require_write_access
from app.services.ledger import correct_entry, create_entry, void_entry
from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/entries", tags=["entries"])


@router.post("")
def post_entry(
    payload: CreateEntryRequest,
    auth: AuthContext = Depends(require_write_access),
) -> JSONResponse:
    """Save a confirmed ledger entry for the authenticated shop."""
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
                shop_id=auth.shop_id,
                customer_id=payload.customer_id,
                customer_name=payload.customer_name,
                entry_type=payload.type,
                amount=payload.amount,
                language=payload.language,
                spoken_text=payload.spoken_text,
                item_note=payload.item_note,
                client_request_id=payload.client_request_id,
                source=payload.source,
                voice_attribution=payload.voice_attribution,
                expected_customer_balance=payload.expected_customer_balance,
                force_resolve_conflict=payload.force_resolve_conflict,
                auth=auth,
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
def post_void_entry(
    entry_id: int,
    payload: VoidEntryRequest | None = Body(default=None),
    auth: AuthContext = Depends(require_write_access),
) -> dict[str, Any]:
    """Reverse/void an existing entry belonging to the authenticated shop (owner-locked)."""
    with get_db() as conn:
        try:
            return void_entry(
                conn,
                entry_id,
                shop_id=auth.shop_id,
                reason=payload.reason if payload else None,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(
                status_code=404,
                code="entry_not_found",
                message=str(exc),
            ) from exc


@router.post("/{entry_id}/correct")
def post_correct_entry(
    entry_id: int,
    payload: CorrectEntryRequest,
    auth: AuthContext = Depends(require_owner),
) -> JSONResponse:
    """Create a traceable owner-approved correction preserving the original entry."""
    with get_db() as conn:
        try:
            res = correct_entry(
                conn,
                entry_id,
                shop_id=auth.shop_id,
                new_amount=payload.amount,
                new_type=payload.type,
                new_item_note=payload.item_note,
                reason=payload.reason,
                client_request_id=payload.client_request_id,
                source=payload.source,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="entry_not_found", message=str(exc)) from exc
        except ValueError as exc:
            raise AppError(status_code=400, code="already_superseded", message=str(exc)) from exc

    return JSONResponse(status_code=201 if res["created"] else 200, content=res)


@router.delete("/{entry_id}")
def delete_entry_forbidden(
    entry_id: int,
    auth: AuthContext = Depends(require_write_access),
) -> None:
    """Reject hard deletion of historical financial entries."""
    del entry_id, auth
    raise AppError(
        status_code=403,
        code="history_immutable",
        message="Historical ledger entries cannot be deleted. Use reversal or traceable correction.",
    )
