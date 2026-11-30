"""Route handler for POST /api/demo/seed."""

from typing import Any

from app.config import get_allow_demo_reset
from app.db import get_db
from app.errors import AppError
from app.services.seed import seed_demo_data
from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.post("/seed")
def post_demo_seed(
    reset: bool = Query(default=False, description="Wipe existing data before seeding."),
) -> dict[str, Any]:
    """Load sample khata with 5 customers and a week of entries (R11)."""
    if reset and not get_allow_demo_reset():
        raise AppError(
            status_code=403,
            code="reset_not_allowed",
            message="Demo reset is disabled (ALLOW_DEMO_RESET is false).",
        )

    with get_db() as conn:
        return seed_demo_data(conn, reset=reset)
