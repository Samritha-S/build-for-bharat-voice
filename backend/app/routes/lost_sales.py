"""Route handlers for Lost Sale Ledger (/api/lost-sales)."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import CreateMissedDemandRequest, UpdateMissedDemandReasonRequest
from app.security import AuthContext, require_auth, require_write_access
from app.services.lost_sales import (
    create_missed_demand_event,
    get_lost_sales_intelligence,
    update_missed_demand_reason,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/lost-sales", tags=["lost-sales"])


@router.get("")
def get_lost_sales(
    period: str = Query(default="30d"),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return missed-demand events, aggregations, and insights for the authenticated shop."""
    with get_db() as conn:
        return get_lost_sales_intelligence(
            conn,
            shop_id=auth.shop_id,
            period=period,
            start_date=start_date,
            end_date=end_date,
        )


@router.post("")
def post_lost_sale(
    payload: CreateMissedDemandRequest,
    auth: AuthContext = Depends(require_write_access),
) -> JSONResponse:
    """Save a confirmed missed-demand event for the authenticated shop."""
    with get_db() as conn:
        try:
            event, created_new = create_missed_demand_event(
                conn,
                shop_id=auth.shop_id,
                product_name=payload.product_name,
                customer_count=payload.customer_count,
                requested_quantity=payload.requested_quantity,
                unit=payload.unit,
                reason=payload.reason,
                notes=payload.notes,
                original_transcript=payload.original_transcript,
                client_request_id=payload.client_request_id,
                source=payload.source,
                voice_attribution=payload.voice_attribution,
                auth=auth,
            )
        except ValueError as exc:
            raise AppError(status_code=400, code="invalid_lost_sale", message=str(exc)) from exc

    return JSONResponse(
        status_code=201 if created_new else 200,
        content={"event": event},
    )


@router.patch("/{event_id}/reason")
def patch_lost_sale_reason(
    event_id: int,
    payload: UpdateMissedDemandReasonRequest,
    auth: AuthContext = Depends(require_write_access),
) -> dict[str, Any]:
    """Correct the missed-sale reason for an event belonging to the authenticated shop."""
    with get_db() as conn:
        try:
            event = update_missed_demand_reason(
                conn,
                event_id,
                shop_id=auth.shop_id,
                reason=payload.reason,
                notes=payload.notes,
                source=payload.source,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="lost_sale_not_found", message=str(exc)) from exc
        return {"event": event}
