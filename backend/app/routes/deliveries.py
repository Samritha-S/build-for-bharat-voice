"""Route handlers for Aaya Kya? delivery auditor (/api/deliveries)."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import (
    ApproveDeliveryRequest,
    CreateDeliveryCommitmentsRequest,
    CreateDeliveryRequest,
)
from app.security import AuthContext, require_auth, require_owner, require_write_access
from app.services.deliveries import (
    approve_delivery_discrepancy,
    create_commitments_from_delivery,
    create_delivery_audit,
    get_delivery,
    list_deliveries,
)
from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/deliveries", tags=["deliveries"])


@router.get("")
def get_deliveries(
    limit: int = Query(default=30, ge=1, le=100),
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """List recent delivery audits for the authenticated shop."""
    with get_db() as conn:
        return list_deliveries(conn, shop_id=auth.shop_id, limit=limit)


@router.post("")
def post_delivery(
    payload: CreateDeliveryRequest,
    auth: AuthContext = Depends(require_write_access),
) -> JSONResponse:
    """Save a confirmed delivery audit for the authenticated shop."""
    with get_db() as conn:
        try:
            delivery, created_new = create_delivery_audit(
                conn,
                shop_id=auth.shop_id,
                supplier_name=payload.supplier_name,
                delivery_reference=payload.delivery_reference,
                delivery_date=payload.delivery_date,
                notes=payload.notes,
                items=[item.model_dump() for item in payload.items],
                original_transcript=payload.original_transcript,
                client_request_id=payload.client_request_id,
                source=payload.source,
                voice_attribution=payload.voice_attribution,
                auth=auth,
            )
        except ValueError as exc:
            raise AppError(status_code=400, code="invalid_delivery", message=str(exc)) from exc

    return JSONResponse(
        status_code=201 if created_new else 200,
        content={"delivery": delivery},
    )


@router.get("/{delivery_id}")
def get_delivery_detail(
    delivery_id: int,
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Fetch a single delivery audit belonging to the authenticated shop."""
    with get_db() as conn:
        delivery = get_delivery(conn, delivery_id, shop_id=auth.shop_id)
        if delivery is None:
            raise AppError(
                status_code=404,
                code="delivery_not_found",
                message=f"Delivery {delivery_id} not found.",
            )
        return {"delivery": delivery}


@router.post("/{delivery_id}/commitments")
def post_delivery_commitments(
    delivery_id: int,
    payload: CreateDeliveryCommitmentsRequest,
    auth: AuthContext = Depends(require_write_access),
) -> JSONResponse:
    """Create Promise Ledger commitments from a delivery audit in the authenticated shop."""
    with get_db() as conn:
        try:
            created = create_commitments_from_delivery(
                conn,
                delivery_id,
                shop_id=auth.shop_id,
                item_ids=payload.item_ids,
                due_condition=payload.due_condition,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="delivery_not_found", message=str(exc)) from exc

    return JSONResponse(
        status_code=201,
        content={"commitments": created, "count": len(created)},
    )


@router.post("/{delivery_id}/approve")
def post_approve_delivery(
    delivery_id: int,
    payload: ApproveDeliveryRequest | None = Body(default=None),
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Owner-step-up approval for flagged delivery discrepancies."""
    with get_db() as conn:
        try:
            updated = approve_delivery_discrepancy(
                conn,
                delivery_id,
                shop_id=auth.shop_id,
                auth=auth,
                notes=payload.notes if payload else None,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="delivery_not_found", message=str(exc)) from exc
    return {"delivery": updated}


@router.delete("/{delivery_id}")
def delete_delivery_forbidden(
    delivery_id: int,
    auth: AuthContext = Depends(require_write_access),
) -> None:
    """Reject hard deletion of historical delivery audit records."""
    del delivery_id, auth
    raise AppError(
        status_code=403,
        code="history_immutable",
        message="Delivery audit records cannot be deleted.",
    )
