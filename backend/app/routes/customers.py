"""Route handlers for GET /api/customers, GET /api/customers/{id}, and GET /api/summary/today."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.schemas import TodaySummaryResponse
from app.services.ledger import (
    get_customer_ledger,
    get_today_summary,
    list_customers_with_balances,
)
from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["customers"])


@router.get("/customers")
def get_customers() -> dict[str, Any]:
    """Return all customers sorted by largest balance first, plus total_baaki."""
    with get_db() as conn:
        return list_customers_with_balances(conn)


@router.get("/customers/{customer_id}")
def get_customer_by_id(customer_id: int) -> dict[str, Any]:
    """Return a single customer with current balance and entries with running balance."""
    with get_db() as conn:
        detail = get_customer_ledger(conn, customer_id)
        if detail is None:
            raise AppError(
                status_code=404,
                code="customer_not_found",
                message=f"Customer {customer_id} not found.",
            )
        return detail


@router.get("/summary/today", response_model=TodaySummaryResponse)
def get_summary_today() -> TodaySummaryResponse:
    """Return today's udhaar total, payment total, and entry count in Asia/Kolkata."""
    with get_db() as conn:
        data = get_today_summary(conn)
        return TodaySummaryResponse(**data)
