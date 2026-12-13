"""Route handlers for voice-first Inventory endpoints (`/api/inventory`)."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import (
    CreateInventoryItemRequest,
    CreateStockMovementRequest,
    UpdateInventoryThresholdRequest,
)
from app.security import AuthContext, require_auth, require_csrf
from app.services.inventory import (
    create_inventory_item,
    get_inventory_item,
    list_inventory,
    record_stock_movement,
    update_low_stock_threshold,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("")
def get_inventory(
    low_stock_only: bool = Query(default=False),
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return shop-scoped inventory items, stock balances, recent movements, and module links."""
    with get_db() as conn:
        return list_inventory(conn, shop_id=auth.shop_id, low_stock_only=low_stock_only)


@router.get("/{item_id}")
def get_inventory_detail(
    item_id: int,
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return one inventory item with movement audit history."""
    with get_db() as conn:
        item = get_inventory_item(conn, item_id, shop_id=auth.shop_id)
        if item is None:
            raise AppError(
                status_code=404,
                code="inventory_item_not_found",
                message=f"Inventory item {item_id} not found.",
            )
    return {"item": item}


@router.post("/items")
def post_inventory_item(
    payload: CreateInventoryItemRequest,
    auth: AuthContext = Depends(require_csrf),
) -> JSONResponse:
    """Create a voice-confirmed inventory item with initial accepted stock."""
    with get_db() as conn:
        try:
            item, created = create_inventory_item(
                conn,
                shop_id=auth.shop_id,
                product_name=payload.product_name,
                brand=payload.brand,
                variant=payload.variant,
                package_size=payload.package_size,
                base_unit=payload.base_unit,
                purchase_unit=payload.purchase_unit,
                conversion_factor=payload.conversion_factor,
                initial_quantity=payload.initial_quantity,
                low_stock_threshold=payload.low_stock_threshold,
                aliases=payload.aliases,
                original_transcript=payload.original_transcript,
                client_request_id=payload.client_request_id,
                source=payload.source,
                auth=auth,
            )
        except ValueError as exc:
            raise AppError(status_code=400, code="invalid_inventory_item", message=str(exc)) from exc
    return JSONResponse(status_code=201 if created else 200, content={"item": item, "created": created})


@router.post("/movements")
def post_stock_movement(
    payload: CreateStockMovementRequest,
    auth: AuthContext = Depends(require_csrf),
) -> JSONResponse:
    """Record a voice-confirmed stock movement idempotently."""
    with get_db() as conn:
        try:
            item, created = record_stock_movement(
                conn,
                shop_id=auth.shop_id,
                item_id=payload.item_id,
                movement_type=payload.movement_type,
                quantity=payload.quantity,
                unit=payload.unit,
                conversion_factor=payload.conversion_factor,
                save_conversion=payload.save_conversion,
                source=payload.source,
                confirmation_status=payload.confirmation_status,
                note=payload.note,
                original_transcript=payload.original_transcript,
                client_request_id=payload.client_request_id,
                auth=auth,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="inventory_item_not_found", message=str(exc)) from exc
        except ValueError as exc:
            msg = str(exc)
            code = "unit_conversion_required" if "Conversion factor required" in msg else "invalid_stock_movement"
            raise AppError(status_code=400, code=code, message=msg) from exc
    return JSONResponse(status_code=201 if created else 200, content={"item": item, "created": created})


@router.patch("/{item_id}/threshold")
def patch_inventory_threshold(
    item_id: int,
    payload: UpdateInventoryThresholdRequest,
    auth: AuthContext = Depends(require_csrf),
) -> dict[str, Any]:
    """Configure or clear the low-stock threshold for an existing item."""
    with get_db() as conn:
        try:
            item = update_low_stock_threshold(
                conn,
                shop_id=auth.shop_id,
                item_id=item_id,
                low_stock_threshold=payload.low_stock_threshold,
            )
        except LookupError as exc:
            raise AppError(status_code=404, code="inventory_item_not_found", message=str(exc)) from exc
    return {"item": item}
