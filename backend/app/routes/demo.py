"""Route handler for POST /api/demo/seed with production and role protection."""

import logging
from typing import Any

from app.config import get_allow_demo_reset, is_production
from app.db import get_db
from app.errors import AppError
from app.security import AuthContext, require_owner
from app.services.seed import seed_demo_data
from fastapi import APIRouter, Depends, Query

logger = logging.getLogger("voice-khata.demo")
router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.post("/seed")
def post_demo_seed(
    reset: bool = Query(default=False, description="Wipe existing shop data before seeding."),
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Load sample khata scoped strictly to the authenticated shop."""
    if is_production():
        if not get_allow_demo_reset() or auth.role != "admin":
            logger.warning(
                "Blocked production demo seed attempt: shop_id=%s user_id=%s role=%s",
                auth.shop_id,
                auth.user_id,
                auth.role,
            )
            raise AppError(
                status_code=403,
                code="demo_disabled",
                message="Demo seeding is disabled in production.",
            )
    elif reset and not get_allow_demo_reset():
        raise AppError(
            status_code=403,
            code="reset_not_allowed",
            message="Demo reset is disabled (ALLOW_DEMO_RESET is false).",
        )

    logger.info("Demo seed invoked: shop_id=%s reset=%s", auth.shop_id, reset)
    with get_db() as conn:
        return seed_demo_data(conn, shop_id=auth.shop_id, reset=reset)
