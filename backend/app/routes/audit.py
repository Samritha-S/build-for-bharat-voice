"""Route handlers for tamper-evident audit history, checkpoints, and security alerts."""

from typing import Any

from app.db import get_db
from app.errors import AppError
from app.security import AuthContext, require_owner, require_owner_auth
from app.services.audit import (
    create_signed_checkpoint,
    list_audit_events,
    list_security_notifications,
    mark_notification_read,
    verify_audit_chain,
)
from app.services.owner_lock import assert_owner_step_up
from fastapi import APIRouter, Depends, Query

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/events")
def get_audit_events(
    module: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_owner_auth),
) -> dict[str, Any]:
    """Return tamper-evident business activity history and signed checkpoints."""
    with get_db() as conn:
        return list_audit_events(conn, shop_id=auth.shop_id, module=module, limit=limit)


@router.post("/checkpoints")
def post_audit_checkpoint(
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Create a fresh HMAC-SHA256 signed checkpoint over the shop's audit chain."""
    with get_db() as conn:
        assert_owner_step_up(conn, auth, action_label="create_audit_checkpoint")
        checkpoint = create_signed_checkpoint(
            conn,
            shop_id=auth.shop_id,
            actor_user_id=auth.user_id,
        )
        return {"checkpoint": checkpoint}


@router.get("/verify")
def get_audit_verify(auth: AuthContext = Depends(require_owner_auth)) -> dict[str, Any]:
    """Verify hash chain continuity and latest signed checkpoint for the shop."""
    with get_db() as conn:
        return verify_audit_chain(conn, shop_id=auth.shop_id)


@router.get("/notifications")
def get_security_notifications(
    limit: int = Query(default=30, ge=1, le=100),
    auth: AuthContext = Depends(require_owner_auth),
) -> dict[str, Any]:
    """List owner security and correction alerts."""
    with get_db() as conn:
        return list_security_notifications(conn, shop_id=auth.shop_id, limit=limit)


@router.post("/notifications/{notification_id}/read")
def post_mark_notification_read(
    notification_id: int,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Mark a security alert as read."""
    with get_db() as conn:
        ok = mark_notification_read(
            conn,
            shop_id=auth.shop_id,
            notification_id=notification_id,
        )
        if not ok:
            raise AppError(
                status_code=404,
                code="notification_not_found",
                message="Security notification not found.",
            )
        return {"read": True, "id": notification_id}
