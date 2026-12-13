"""Route handlers for Promise Ledger (/api/promises)."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import CreateCommitmentRequest, FulfilCommitmentRequest
from app.security import AuthContext, require_auth, require_write_access
from app.services.promises import (
    apply_fulfilment_update,
    create_commitment,
    get_commitment,
    list_commitments,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/promises", tags=["promises"])


@router.get("")
def get_promises(
    status: str | None = Query(default=None),
    party_name: str | None = Query(default=None),
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """List commitments for the authenticated shop."""
    with get_db() as conn:
        return list_commitments(
            conn, shop_id=auth.shop_id, status=status, party_name=party_name
        )


@router.post("")
def post_promise(
    payload: CreateCommitmentRequest,
    auth: AuthContext = Depends(require_write_access),
) -> JSONResponse:
    """Save a confirmed verbal commitment for the authenticated shop."""
    with get_db() as conn:
        try:
            item, created_new = create_commitment(
                conn,
                shop_id=auth.shop_id,
                party_name=payload.party_name,
                party_kind=payload.party_kind,
                commitment_type=payload.commitment_type,
                description=payload.description,
                item_name=payload.item_name,
                quantity=payload.quantity,
                unit=payload.unit,
                amount=payload.amount,
                due_date=payload.due_date,
                due_condition=payload.due_condition,
                source_delivery_id=payload.source_delivery_id,
                source_delivery_item_id=payload.source_delivery_item_id,
                original_transcript=payload.original_transcript,
                client_request_id=payload.client_request_id,
                source=payload.source,
                voice_attribution=payload.voice_attribution,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="not_found", message=str(exc)) from exc
        except ValueError as exc:
            raise AppError(status_code=400, code="invalid_promise", message=str(exc)) from exc

    return JSONResponse(
        status_code=201 if created_new else 200,
        content={"commitment": item},
    )


@router.get("/{commitment_id}")
def get_promise_detail(
    commitment_id: int,
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Fetch a single commitment belonging to the authenticated shop."""
    with get_db() as conn:
        item = get_commitment(conn, commitment_id, shop_id=auth.shop_id)
        if item is None:
            raise AppError(
                status_code=404,
                code="promise_not_found",
                message=f"Commitment {commitment_id} not found.",
            )
        return {"commitment": item}


@router.post("/{commitment_id}/fulfil")
def post_fulfil_promise(
    commitment_id: int,
    payload: FulfilCommitmentRequest,
    auth: AuthContext = Depends(require_write_access),
) -> dict[str, Any]:
    """Record fulfilment or status update on a commitment in the authenticated shop."""
    with get_db() as conn:
        try:
            updated = apply_fulfilment_update(
                conn,
                commitment_id,
                shop_id=auth.shop_id,
                fulfilled_quantity_delta=payload.fulfilled_quantity_delta,
                fulfilled_amount_delta=payload.fulfilled_amount_delta,
                mark_fulfilled=payload.mark_fulfilled,
                new_status=payload.new_status,
                note=payload.note,
                transcript=payload.transcript,
                client_request_id=payload.client_request_id,
                expected_updated_at=payload.expected_updated_at,
                force_resolve_conflict=payload.force_resolve_conflict,
                source=payload.source,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="promise_not_found", message=str(exc)) from exc
        return {"commitment": updated}


@router.delete("/{commitment_id}")
def delete_promise_forbidden(
    commitment_id: int,
    auth: AuthContext = Depends(require_write_access),
) -> None:
    """Reject hard deletion of Promise Ledger commitments."""
    del commitment_id, auth
    raise AppError(
        status_code=403,
        code="history_immutable",
        message="Commitments cannot be hard-deleted; owner may cancel or mark disputed.",
    )
