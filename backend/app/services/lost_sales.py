"""Lost Sale Ledger service: shop-scoped missed-demand events, aggregation, and insights."""

import re
import sqlite3
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.security import AuthContext, is_owner_role
from app.services.audit import append_audit_event
from app.services.customers import utc_now_iso
from app.services.owner_lock import ensure_shop_security_settings

IST = ZoneInfo("Asia/Kolkata")


def normalize_product_key(product_name: str) -> str:
    """Normalize a product name for consistent aggregation across phrasing."""
    cleaned = re.sub(r"\s+", " ", product_name.strip().lower())
    words = cleaned.split(" ")
    if words:
        last = words[-1]
        if len(last) > 4 and last.endswith("s") and not last.endswith("ss"):
            words[-1] = last[:-1]
    return " ".join(words)


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": int(row["id"]),
        "product_name": str(row["product_name"]),
        "product_key": str(row["product_key"]),
        "customer_count": int(row["customer_count"]) if row["customer_count"] is not None else None,
        "requested_quantity": (
            float(row["requested_quantity"]) if row["requested_quantity"] is not None else None
        ),
        "unit": row["unit"],
        "reason": str(row["reason"]),
        "notes": row["notes"],
        "original_transcript": row["original_transcript"],
        "client_request_id": row["client_request_id"],
        "occurred_at": str(row["occurred_at"]),
        "created_at": str(row["created_at"]),
        "source": str(row["source"]) if "source" in keys and row["source"] else "manual",
        "approval_status": (
            str(row["approval_status"])
            if "approval_status" in keys and row["approval_status"]
            else "confirmed"
        ),
        "created_by_user_id": row["created_by_user_id"] if "created_by_user_id" in keys else None,
        "approved_by_user_id": row["approved_by_user_id"] if "approved_by_user_id" in keys else None,
        "approved_at": row["approved_at"] if "approved_at" in keys else None,
        "voice_attribution": (
            str(row["voice_attribution"])
            if "voice_attribution" in keys and row["voice_attribution"]
            else "voice_id_unavailable"
        ),
    }


def create_missed_demand_event(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    product_name: str,
    customer_count: int | None = None,
    requested_quantity: float | None = None,
    unit: str | None = None,
    reason: str = "out_of_stock",
    notes: str | None = None,
    original_transcript: str | None = None,
    client_request_id: str | None = None,
    occurred_at: str | None = None,
    source: str = "manual",
    voice_attribution: str = "voice_id_unavailable",
    auth: AuthContext | None = None,
) -> tuple[dict[str, Any], bool]:
    """Record a missed-demand event for `shop_id` idempotently by `client_request_id`."""
    if client_request_id:
        existing = conn.execute(
            "SELECT * FROM missed_demand_events WHERE shop_id = ? AND client_request_id = ?",
            (shop_id, client_request_id),
        ).fetchone()
        if existing is not None:
            return _row_to_event(existing), False

    cleaned_name = product_name.strip()
    if not cleaned_name or len(cleaned_name) > 100:
        raise ValueError("Product name must be between 1 and 100 characters.")

    pkey = normalize_product_key(cleaned_name)
    now_ts = utc_now_iso()
    occ_ts = occurred_at or now_ts
    approval_status = "confirmed"
    approved_by = auth.user_id if (auth and is_owner_role(auth.role)) else None
    approved_at = now_ts if approved_by is not None else None
    if auth is not None and not is_owner_role(auth.role):
        settings = ensure_shop_security_settings(conn, shop_id)
        if settings["require_staff_approval"]:
            approval_status = "pending_owner_approval"
    actor_uid = auth.user_id if auth else None
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"

    cur = conn.execute(
        """
        INSERT INTO missed_demand_events (
            shop_id, product_name, product_key, customer_count, requested_quantity,
            unit, reason, notes, original_transcript, client_request_id,
            occurred_at, created_at,
            created_by_user_id, source, approval_status, approved_by_user_id, approved_at,
            voice_attribution
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            cleaned_name,
            pkey,
            customer_count,
            requested_quantity,
            unit.strip() if unit else None,
            reason,
            notes.strip() if notes else None,
            original_transcript,
            client_request_id,
            occ_ts,
            now_ts,
            actor_uid,
            clean_source,
            approval_status,
            approved_by,
            approved_at,
            voice_attribution,
        ),
    )
    eid = int(cur.lastrowid)
    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=actor_uid,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="lost_sale_created",
        module="lost_sales",
        record_id=str(eid),
        new_value={
            "product_name": cleaned_name,
            "customer_count": customer_count,
            "requested_quantity": requested_quantity,
            "reason": reason,
            "approval_status": approval_status,
            "voice_attribution": voice_attribution,
        },
        source=clean_source,
        auth_context={"role": auth.role if auth else "owner"},
        client_request_id=client_request_id,
        created_at=now_ts,
    )
    row = conn.execute(
        "SELECT * FROM missed_demand_events WHERE id = ? AND shop_id = ?",
        (eid, shop_id),
    ).fetchone()
    return _row_to_event(row), True


def update_missed_demand_reason(
    conn: sqlite3.Connection,
    event_id: int,
    *,
    shop_id: int,
    reason: str,
    notes: str | None = None,
    source: str = "manual",
    auth: AuthContext | None = None,
) -> dict[str, Any]:
    """Allow shopkeeper to correct the missed-sale reason for their own shop's event."""
    row = conn.execute(
        "SELECT * FROM missed_demand_events WHERE id = ? AND shop_id = ?",
        (event_id, shop_id),
    ).fetchone()
    if row is None:
        raise LookupError(f"Missed demand event {event_id} not found.")
    conn.execute(
        "UPDATE missed_demand_events SET reason = ?, notes = COALESCE(?, notes) "
        "WHERE id = ? AND shop_id = ?",
        (reason, notes, event_id, shop_id),
    )
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"
    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=auth.user_id if auth else None,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="lost_sale_reason_updated",
        module="lost_sales",
        record_id=str(event_id),
        previous_value={"reason": str(row["reason"])},
        new_value={"reason": reason},
        reason=notes,
        source=clean_source,
        auth_context={"role": auth.role if auth else "owner"},
    )
    updated = conn.execute(
        "SELECT * FROM missed_demand_events WHERE id = ? AND shop_id = ?",
        (event_id, shop_id),
    ).fetchone()
    return _row_to_event(updated)


def _date_bounds_for_period(
    period: str,
    start_date: str | None = None,
    end_date: str | None = None,
    now_utc: datetime | None = None,
) -> tuple[str | None, str | None]:
    ref = (now_utc or datetime.now(UTC)).astimezone(IST).date()
    if period == "today":
        return ref.isoformat(), ref.isoformat()
    if period == "7d":
        return (ref - timedelta(days=6)).isoformat(), ref.isoformat()
    if period == "30d":
        return (ref - timedelta(days=29)).isoformat(), ref.isoformat()
    if period == "custom":
        return start_date, end_date
    return None, None


def _ist_date_of(ts: str) -> str:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(IST).date().isoformat()


def get_lost_sales_intelligence(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    period: str = "30d",
    start_date: str | None = None,
    end_date: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Return filtered missed-demand events, product aggregations, and insights for `shop_id`."""
    rows = conn.execute(
        "SELECT * FROM missed_demand_events WHERE shop_id = ? ORDER BY occurred_at DESC, id DESC",
        (shop_id,),
    ).fetchall()
    all_events = [_row_to_event(r) for r in rows]

    bound_start, bound_end = _date_bounds_for_period(
        period, start_date=start_date, end_date=end_date, now_utc=now_utc
    )
    filtered: list[dict[str, Any]] = []
    for ev in all_events:
        d = _ist_date_of(ev["occurred_at"])
        if bound_start and d < bound_start:
            continue
        if bound_end and d > bound_end:
            continue
        filtered.append(ev)

    agg: dict[str, dict[str, Any]] = {}
    reason_counts: Counter[str] = Counter()
    total_customers = 0

    for ev in filtered:
        pkey = ev["product_key"]
        cust_n = ev["customer_count"] if ev["customer_count"] is not None else 1
        total_customers += cust_n
        reason_counts[ev["reason"]] += 1

        if pkey not in agg:
            agg[pkey] = {
                "product_key": pkey,
                "product_name": ev["product_name"],
                "requests": 0,
                "customers": 0,
                "total_requested_quantity": 0.0,
                "unit": ev["unit"],
                "reasons": Counter(),
                "last_occurred_at": ev["occurred_at"],
            }
        entry = agg[pkey]
        entry["requests"] += 1
        entry["customers"] += cust_n
        if ev["requested_quantity"] is not None:
            entry["total_requested_quantity"] += float(ev["requested_quantity"])
        if not entry["unit"] and ev["unit"]:
            entry["unit"] = ev["unit"]
        entry["reasons"][ev["reason"]] += 1

    products: list[dict[str, Any]] = []
    for item in agg.values():
        main_reason = item["reasons"].most_common(1)[0][0]
        products.append(
            {
                "product_key": item["product_key"],
                "product_name": item["product_name"],
                "requests": item["requests"],
                "customers": item["customers"],
                "total_requested_quantity": (
                    round(item["total_requested_quantity"], 2)
                    if item["total_requested_quantity"] > 0
                    else None
                ),
                "unit": item["unit"],
                "main_reason": main_reason,
                "reasons_breakdown": dict(item["reasons"]),
                "last_occurred_at": item["last_occurred_at"],
            }
        )

    products.sort(key=lambda p: (-p["customers"], -p["requests"], p["product_name"].lower()))

    insights: list[dict[str, Any]] = []
    for p in products:
        if p["main_reason"] == "not_stocked" and p["customers"] >= 3:
            insights.append(
                {
                    "type": "consider_stocking",
                    "product_name": p["product_name"],
                    "customers": p["customers"],
                    "requests": p["requests"],
                    "message": (
                        f"You recorded {p['customers']} customer requests for "
                        f"{p['product_name']} (not stocked). Consider including it "
                        f"in your next supplier order."
                    ),
                }
            )
        elif p["main_reason"] in ("out_of_stock", "quantity_unavailable") and p["customers"] >= 3:
            insights.append(
                {
                    "type": "restock_alert",
                    "product_name": p["product_name"],
                    "customers": p["customers"],
                    "requests": p["requests"],
                    "message": (
                        f"{p['product_name']} was unavailable on {p['requests']} occasions "
                        f"({p['customers']} customers). Check whether stock levels need adjustment."
                    ),
                }
            )

    return {
        "period": period,
        "total_events": len(filtered),
        "total_customers": total_customers,
        "products": products,
        "reason_breakdown": dict(reason_counts),
        "insights": insights[:5],
        "events": filtered,
    }
