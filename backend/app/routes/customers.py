"""Route handlers for GET /api/customers, GET /api/customers/{id}, and GET /api/summary/today."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import TodaySummaryResponse
from app.security import AuthContext, require_auth
from app.services.ledger import (
    get_customer_ledger,
    get_today_summary,
    list_customers_with_balances,
)
from fastapi import APIRouter, Depends

router = APIRouter(prefix="/api", tags=["customers"])


@router.get("/customers")
def get_customers(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """Return all customers in the authenticated shop sorted by largest balance first."""
    with get_db() as conn:
        return list_customers_with_balances(conn, shop_id=auth.shop_id)


@router.get("/customers/{customer_id}")
def get_customer_by_id(
    customer_id: int,
    auth: AuthContext = Depends(require_auth),
) -> dict[str, Any]:
    """Return a single customer in the authenticated shop with running balance."""
    with get_db() as conn:
        detail = get_customer_ledger(conn, customer_id, shop_id=auth.shop_id)
        if detail is None:
            raise AppError(
                status_code=404,
                code="customer_not_found",
                message=f"Customer {customer_id} not found.",
            )
        return detail


@router.get("/summary/today", response_model=TodaySummaryResponse)
def get_summary_today(
    auth: AuthContext = Depends(require_auth),
) -> TodaySummaryResponse:
    """Return today's udhaar total, payment total, and entry count for the shop."""
    with get_db() as conn:
        data = get_today_summary(conn, shop_id=auth.shop_id)
        return TodaySummaryResponse(**data)
