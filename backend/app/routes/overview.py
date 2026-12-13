"""Route handlers for Unified Business Overview & Suppliers (/api/overview, /api/suppliers)."""

from typing import Any

from app.db import get_db
from app.security import AuthContext, require_auth
from app.services.intelligence import get_business_overview
from app.services.suppliers import list_suppliers
from fastapi import APIRouter, Depends

router = APIRouter(prefix="/api", tags=["overview"])


@router.get("/overview")
def get_overview(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """Return unified business overview metrics for the authenticated shop."""
    with get_db() as conn:
        return get_business_overview(conn, shop_id=auth.shop_id)


@router.get("/suppliers")
def get_suppliers(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """Return all known suppliers for the authenticated shop."""
    with get_db() as conn:
        return {"suppliers": list_suppliers(conn, shop_id=auth.shop_id)}
