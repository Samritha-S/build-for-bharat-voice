"""Aaya Kya? delivery auditor service: shop-scoped discrepancy math & Promise link."""

import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.security import AuthContext, is_owner_role
from app.services.audit import add_security_notification, append_audit_event
from app.services.customers import utc_now_iso
from app.services.inventory import apply_confirmed_delivery_to_inventory
from app.services.owner_lock import assert_owner_step_up, ensure_shop_security_settings
from app.services.promises import create_commitment
from app.services.suppliers import get_or_create_supplier

IST = ZoneInfo("Asia/Kolkata")


def compute_item_discrepancy(
    expected_quantity: float,
    received_quantity: float,
    damaged_quantity: float = 0.0,
) -> dict[str, float]:
    """Compute missing, excess, and damaged quantities deterministically."""
    exp = max(float(expected_quantity), 0.0)
    rec = max(float(received_quantity), 0.0)
    dmg = max(float(damaged_quantity), 0.0)
    missing = round(max(exp - rec, 0.0), 3)
    excess = round(max(rec - exp, 0.0), 3)
    return {
        "expected_quantity": exp,
        "received_quantity": rec,
        "damaged_quantity": dmg,
        "missing_quantity": missing,
        "excess_quantity": excess,
    }


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "delivery_id": int(row["delivery_id"]),
        "product_name": str(row["product_name"]),
        "expected_quantity": float(row["expected_quantity"]),
        "received_quantity": float(row["received_quantity"]),
        "damaged_quantity": float(row["damaged_quantity"]),
        "missing_quantity": float(row["missing_quantity"]),
        "excess_quantity": float(row["excess_quantity"]),
        "unit": row["unit"],
        "discrepancy_notes": row["discrepancy_notes"],
    }


def _row_to_delivery(row: sqlite3.Row, items: list[dict[str, Any]]) -> dict[str, Any]:
    keys = set(row.keys())
    has_missing = any(it["missing_quantity"] > 0 for it in items)
    has_damaged = any(it["damaged_quantity"] > 0 for it in items)
    has_excess = any(it["excess_quantity"] > 0 for it in items)
    return {
        "id": int(row["id"]),
        "supplier_id": int(row["supplier_id"]) if row["supplier_id"] is not None else None,
        "supplier_name": str(row["supplier_name"]),
        "delivery_reference": row["delivery_reference"],
        "delivery_date": str(row["delivery_date"]),
        "status": str(row["status"]),
        "notes": row["notes"],
        "original_transcript": row["original_transcript"],
        "client_request_id": row["client_request_id"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "items": items,
        "has_discrepancy": has_missing or has_damaged or has_excess,
        "missing_item_count": sum(1 for it in items if it["missing_quantity"] > 0),
        "damaged_item_count": sum(1 for it in items if it["damaged_quantity"] > 0),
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


def create_delivery_audit(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    supplier_name: str,
    items: list[dict[str, Any]],
    delivery_reference: str | None = None,
    delivery_date: str | None = None,
    notes: str | None = None,
    original_transcript: str | None = None,
    client_request_id: str | None = None,
    created_at: str | None = None,
    source: str = "manual",
    voice_attribution: str = "voice_id_unavailable",
    auth: AuthContext | None = None,
) -> tuple[dict[str, Any], bool]:
    """Save a confirmed delivery audit for `shop_id` idempotently by `client_request_id`."""
    if client_request_id:
        existing = conn.execute(
            "SELECT * FROM deliveries WHERE shop_id = ? AND client_request_id = ?",
            (shop_id, client_request_id),
        ).fetchone()
        if existing is not None:
            return get_delivery(conn, int(existing["id"]), shop_id=shop_id) or {}, False

    cleaned_supplier = supplier_name.strip()
    if not cleaned_supplier or len(cleaned_supplier) > 80:
        raise ValueError("Supplier name must be between 1 and 80 characters.")
    if not items:
        raise ValueError("At least one delivery line item is required.")

    sup = get_or_create_supplier(conn, cleaned_supplier, shop_id=shop_id, created_at=created_at)
    ts = created_at or utc_now_iso()
    ddate = delivery_date or datetime.now(UTC).astimezone(IST).date().isoformat()

    computed_items: list[dict[str, Any]] = []
    any_discrepancy = False
    for raw in items:
        calc = compute_item_discrepancy(
            expected_quantity=float(raw["expected_quantity"]),
            received_quantity=float(raw["received_quantity"]),
            damaged_quantity=float(raw.get("damaged_quantity") or 0.0),
        )
        if calc["missing_quantity"] > 0 or calc["damaged_quantity"] > 0 or calc["excess_quantity"] > 0:
            any_discrepancy = True
        computed_items.append(
            {
                "product_name": str(raw["product_name"]).strip(),
                "unit": raw.get("unit"),
                "discrepancy_notes": raw.get("discrepancy_notes"),
                **calc,
            }
        )

    status = "discrepancy_recorded" if any_discrepancy else "verified_ok"
    approval_status = "confirmed"
    approved_by = auth.user_id if (auth and is_owner_role(auth.role)) else None
    approved_at = ts if approved_by is not None else None
    if auth is not None and not is_owner_role(auth.role):
        settings = ensure_shop_security_settings(conn, shop_id)
        if any_discrepancy or settings["require_staff_approval"]:
            approval_status = "pending_owner_approval"
    actor_uid = auth.user_id if auth else None
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"

    cur = conn.execute(
        """
        INSERT INTO deliveries (
            shop_id, supplier_id, supplier_name, delivery_reference, delivery_date,
            status, notes, original_transcript, client_request_id,
            created_at, updated_at,
            created_by_user_id, source, approval_status, approved_by_user_id, approved_at,
            voice_attribution
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            sup["id"],
            sup["display_name"],
            delivery_reference.strip() if delivery_reference else None,
            ddate,
            status,
            notes.strip() if notes else None,
            original_transcript,
            client_request_id,
            ts,
            ts,
            actor_uid,
            clean_source,
            approval_status,
            approved_by,
            approved_at,
            voice_attribution,
        ),
    )
    delivery_id = int(cur.lastrowid)

    for item in computed_items:
        conn.execute(
            """
            INSERT INTO delivery_items (
                delivery_id, product_name, expected_quantity, received_quantity,
                damaged_quantity, missing_quantity, excess_quantity, unit, discrepancy_notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                delivery_id,
                item["product_name"],
                item["expected_quantity"],
                item["received_quantity"],
                item["damaged_quantity"],
                item["missing_quantity"],
                item["excess_quantity"],
                item["unit"],
                item["discrepancy_notes"],
            ),
        )

    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=actor_uid,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="delivery_recorded",
        module="deliveries",
        record_id=str(delivery_id),
        new_value={
            "supplier_name": sup["display_name"],
            "status": status,
            "item_count": len(computed_items),
            "approval_status": approval_status,
            "voice_attribution": voice_attribution,
        },
        source=clean_source,
        auth_context={"role": auth.role if auth else "owner"},
        client_request_id=client_request_id,
        created_at=ts,
    )
    if auth is not None and any_discrepancy and approval_status == "pending_owner_approval":
        add_security_notification(
            conn,
            shop_id=shop_id,
            category="delivery_discrepancy",
            title_key="notif_delivery_pending_approval",
            params={"supplier": sup["display_name"]},
            actor_username=auth.username,
        )

    saved_delivery = get_delivery(conn, delivery_id, shop_id=shop_id) or {}
    if approval_status == "confirmed":
        apply_confirmed_delivery_to_inventory(
            conn, shop_id=shop_id, delivery=saved_delivery, auth=auth
        )
    return saved_delivery, True


def approve_delivery_discrepancy(
    conn: sqlite3.Connection,
    delivery_id: int,
    *,
    shop_id: int,
    auth: AuthContext,
    notes: str | None = None,
) -> dict[str, Any]:
    """Approve a flagged delivery discrepancy after fresh owner step-up authentication."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="approve_delivery_discrepancy")
    delivery = get_delivery(conn, delivery_id, shop_id=shop_id)
    if delivery is None:
        raise LookupError(f"Delivery {delivery_id} not found.")

    now_str = utc_now_iso()
    conn.execute(
        """
        UPDATE deliveries
        SET approval_status = 'confirmed',
            approved_by_user_id = ?,
            approved_at = ?,
            notes = COALESCE(?, notes),
            updated_at = ?
        WHERE id = ? AND shop_id = ?
        """,
        (auth.user_id, now_str, notes, now_str, delivery_id, shop_id),
    )
    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="delivery_discrepancy_approved",
        module="deliveries",
        record_id=str(delivery_id),
        previous_value={"approval_status": delivery["approval_status"]},
        new_value={"approval_status": "confirmed", "supplier_name": delivery["supplier_name"]},
        reason=notes,
        source="manual",
        auth_context=auth_ctx,
        created_at=now_str,
    )
    updated_delivery = get_delivery(conn, delivery_id, shop_id=shop_id) or {}
    apply_confirmed_delivery_to_inventory(
        conn, shop_id=shop_id, delivery=updated_delivery, auth=auth
    )
    return updated_delivery


def get_delivery(
    conn: sqlite3.Connection,
    delivery_id: int,
    *,
    shop_id: int,
) -> dict[str, Any] | None:
    """Fetch a delivery audit belonging to `shop_id` with items and linked commitments."""
    row = conn.execute(
        "SELECT * FROM deliveries WHERE id = ? AND shop_id = ?",
        (delivery_id, shop_id),
    ).fetchone()
    if row is None:
        return None
    item_rows = conn.execute(
        "SELECT * FROM delivery_items WHERE delivery_id = ? ORDER BY id ASC",
        (delivery_id,),
    ).fetchall()
    items = [_row_to_item(r) for r in item_rows]
    result = _row_to_delivery(row, items)

    linked = conn.execute(
        "SELECT id, party_name, commitment_type, item_name, quantity, unit, amount, "
        "due_condition, description, status "
        "FROM commitments WHERE shop_id = ? AND source_delivery_id = ? ORDER BY id ASC",
        (shop_id, delivery_id),
    ).fetchall()
    result["linked_commitments"] = [
        {
            "id": int(c["id"]),
            "party_name": str(c["party_name"]),
            "commitment_type": str(c["commitment_type"]),
            "item_name": c["item_name"],
            "quantity": float(c["quantity"]) if c["quantity"] is not None else None,
            "unit": c["unit"],
            "amount": int(c["amount"]) if c["amount"] is not None else None,
            "due_condition": c["due_condition"],
            "description": str(c["description"]),
            "status": str(c["status"]),
        }
        for c in linked
    ]
    return result


def list_deliveries(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    limit: int = 30,
) -> dict[str, Any]:
    """List recent delivery audits for `shop_id`."""
    rows = conn.execute(
        "SELECT * FROM deliveries WHERE shop_id = ? ORDER BY delivery_date DESC, id DESC LIMIT ?",
        (shop_id, limit),
    ).fetchall()
    deliveries: list[dict[str, Any]] = []
    for r in rows:
        item_rows = conn.execute(
            "SELECT * FROM delivery_items WHERE delivery_id = ? ORDER BY id ASC",
            (int(r["id"]),),
        ).fetchall()
        deliveries.append(_row_to_delivery(r, [_row_to_item(ir) for ir in item_rows]))

    discrepancy_count = sum(1 for d in deliveries if d["has_discrepancy"])
    return {
        "deliveries": deliveries,
        "total": len(deliveries),
        "discrepancy_count": discrepancy_count,
    }


def create_commitments_from_delivery(
    conn: sqlite3.Connection,
    delivery_id: int,
    *,
    shop_id: int,
    item_ids: list[int] | None = None,
    due_condition: str = "next delivery",
    auth: AuthContext | None = None,
) -> list[dict[str, Any]]:
    """Create Promise Ledger commitments for missing/damaged items in `shop_id`'s delivery."""
    delivery = get_delivery(conn, delivery_id, shop_id=shop_id)
    if delivery is None:
        raise LookupError(f"Delivery {delivery_id} not found.")

    created: list[dict[str, Any]] = []
    for item in delivery["items"]:
        if item_ids is not None and item["id"] not in item_ids:
            continue

        unit_label = f" {item['unit']}" if item["unit"] else ""
        if item["missing_quantity"] > 0:
            qty = item["missing_quantity"]
            req_id = f"delivery-{delivery_id}-item-{item['id']}-missing"
            qty_str = int(qty) if qty == int(qty) else qty
            desc = (
                f"Deliver {qty_str}{unit_label} missing {item['product_name']} "
                f"(from {delivery['delivery_date']} delivery)"
            )
            comm, _ = create_commitment(
                conn,
                shop_id=shop_id,
                party_name=delivery["supplier_name"],
                party_kind="supplier",
                commitment_type="missing_replacement",
                description=desc,
                item_name=item["product_name"],
                quantity=qty,
                unit=item["unit"],
                due_condition=due_condition,
                source_delivery_id=delivery_id,
                source_delivery_item_id=item["id"],
                client_request_id=req_id,
                source="manual",
                auth=auth,
            )
            created.append(comm)

        if item["damaged_quantity"] > 0:
            qty = item["damaged_quantity"]
            req_id = f"delivery-{delivery_id}-item-{item['id']}-damaged"
            qty_str = int(qty) if qty == int(qty) else qty
            desc = (
                f"Replace {qty_str}{unit_label} damaged {item['product_name']} "
                f"(from {delivery['delivery_date']} delivery)"
            )
            comm, _ = create_commitment(
                conn,
                shop_id=shop_id,
                party_name=delivery["supplier_name"],
                party_kind="supplier",
                commitment_type="damaged_replacement",
                description=desc,
                item_name=item["product_name"],
                quantity=qty,
                unit=item["unit"],
                due_condition=due_condition,
                source_delivery_id=delivery_id,
                source_delivery_item_id=item["id"],
                client_request_id=req_id,
                source="manual",
                auth=auth,
            )
            created.append(comm)

    return created
