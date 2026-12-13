"""Promise Ledger service: shop-scoped verbal commitments, fulfilment updates, and history."""

import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.errors import AppError
from app.nlu.normalize import normalize_text
from app.nlu.translit import phonetic_key
from app.security import AuthContext, is_owner_role
from app.services.audit import add_security_notification, append_audit_event
from app.services.customers import find_customer_by_phonetic_key, utc_now_iso
from app.services.owner_lock import assert_owner_step_up, ensure_shop_security_settings
from app.services.suppliers import find_supplier_by_name, get_or_create_supplier

IST = ZoneInfo("Asia/Kolkata")
OPEN_STATUSES = ("pending", "partially_fulfilled", "overdue", "disputed")


def _today_ist_str() -> str:
    return datetime.now(UTC).astimezone(IST).date().isoformat()


def _effective_status(row: sqlite3.Row) -> str:
    """Compute effective status, flagging past-due open commitments as overdue."""
    status = str(row["status"])
    due_date = row["due_date"]
    if (
        status in ("pending", "partially_fulfilled")
        and due_date
        and str(due_date) < _today_ist_str()
    ):
        return "overdue"
    return status


def _row_to_commitment(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    qty = float(row["quantity"]) if row["quantity"] is not None else None
    fulfilled_qty = float(row["fulfilled_quantity"] or 0)
    amt = int(row["amount"]) if row["amount"] is not None else None
    fulfilled_amt = int(row["fulfilled_amount"] or 0)

    remaining_qty = max(round(qty - fulfilled_qty, 3), 0.0) if qty is not None else None
    remaining_amt = max(amt - fulfilled_amt, 0) if amt is not None else None

    return {
        "id": int(row["id"]),
        "party_kind": str(row["party_kind"]),
        "supplier_id": int(row["supplier_id"]) if row["supplier_id"] is not None else None,
        "customer_id": int(row["customer_id"]) if row["customer_id"] is not None else None,
        "party_name": str(row["party_name"]),
        "commitment_type": str(row["commitment_type"]),
        "description": str(row["description"]),
        "item_name": row["item_name"],
        "quantity": qty,
        "unit": row["unit"],
        "amount": amt,
        "fulfilled_quantity": fulfilled_qty,
        "fulfilled_amount": fulfilled_amt,
        "remaining_quantity": remaining_qty,
        "remaining_amount": remaining_amt,
        "due_date": row["due_date"],
        "due_condition": row["due_condition"],
        "status": _effective_status(row),
        "stored_status": str(row["status"]),
        "source_delivery_id": (
            int(row["source_delivery_id"]) if row["source_delivery_id"] is not None else None
        ),
        "source_delivery_item_id": (
            int(row["source_delivery_item_id"])
            if row["source_delivery_item_id"] is not None
            else None
        ),
        "original_transcript": row["original_transcript"],
        "client_request_id": row["client_request_id"],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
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


def _record_event(
    conn: sqlite3.Connection,
    *,
    commitment_id: int,
    event_type: str,
    new_status: str,
    previous_status: str | None = None,
    delta_quantity: float | None = None,
    delta_amount: int | None = None,
    note: str | None = None,
    transcript: str | None = None,
    client_request_id: str | None = None,
    created_at: str | None = None,
) -> None:
    ts = created_at or utc_now_iso()
    conn.execute(
        """
        INSERT INTO commitment_events (
            commitment_id, event_type, delta_quantity, delta_amount,
            previous_status, new_status, note, transcript, client_request_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            commitment_id,
            event_type,
            delta_quantity,
            delta_amount,
            previous_status,
            new_status,
            note,
            transcript,
            client_request_id,
            ts,
        ),
    )


def create_commitment(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    party_name: str,
    party_kind: str = "supplier",
    commitment_type: str = "product_delivery",
    description: str,
    item_name: str | None = None,
    quantity: float | None = None,
    unit: str | None = None,
    amount: int | None = None,
    due_date: str | None = None,
    due_condition: str | None = None,
    source_delivery_id: int | None = None,
    source_delivery_item_id: int | None = None,
    original_transcript: str | None = None,
    client_request_id: str | None = None,
    created_at: str | None = None,
    source: str = "manual",
    voice_attribution: str = "voice_id_unavailable",
    auth: AuthContext | None = None,
) -> tuple[dict[str, Any], bool]:
    """Create a commitment for `shop_id` idempotently by `client_request_id`."""
    if client_request_id:
        existing = conn.execute(
            "SELECT * FROM commitments WHERE shop_id = ? AND client_request_id = ?",
            (shop_id, client_request_id),
        ).fetchone()
        if existing is not None:
            return _row_to_commitment(existing), False

    if source_delivery_id is not None:
        del_row = conn.execute(
            "SELECT id FROM deliveries WHERE id = ? AND shop_id = ?",
            (source_delivery_id, shop_id),
        ).fetchone()
        if del_row is None:
            raise LookupError(f"Delivery {source_delivery_id} not found.")

    if source_delivery_item_id is not None:
        item_row = conn.execute(
            """
            SELECT di.id
            FROM delivery_items di
            JOIN deliveries d ON d.id = di.delivery_id
            WHERE di.id = ? AND d.shop_id = ?
            """,
            (source_delivery_item_id, shop_id),
        ).fetchone()
        if item_row is None:
            raise LookupError(f"Delivery item {source_delivery_item_id} not found.")

    cleaned_party = party_name.strip()
    if not cleaned_party or len(cleaned_party) > 80:
        raise ValueError("Party name must be between 1 and 80 characters.")

    supplier_id: int | None = None
    customer_id: int | None = None
    resolved_party_name = cleaned_party

    if party_kind == "customer":
        cust = find_customer_by_phonetic_key(conn, cleaned_party, shop_id=shop_id)
        if cust is not None:
            customer_id = cust["id"]
            resolved_party_name = cust["display_name"]
    elif party_kind == "supplier":
        sup = get_or_create_supplier(conn, cleaned_party, shop_id=shop_id, created_at=created_at)
        supplier_id = sup["id"]
        resolved_party_name = sup["display_name"]
    else:
        existing_sup = find_supplier_by_name(conn, cleaned_party, shop_id=shop_id)
        if existing_sup is not None:
            supplier_id = existing_sup["id"]
            resolved_party_name = existing_sup["display_name"]
        else:
            existing_cust = find_customer_by_phonetic_key(conn, cleaned_party, shop_id=shop_id)
            if existing_cust is not None:
                customer_id = existing_cust["id"]
                resolved_party_name = existing_cust["display_name"]

    party_key = phonetic_key(normalize_text(resolved_party_name) or resolved_party_name)
    ts = created_at or utc_now_iso()
    initial_status = "pending"
    if due_date and due_date < _today_ist_str():
        initial_status = "overdue"

    approval_status = "confirmed"
    approved_by = auth.user_id if (auth and is_owner_role(auth.role)) else None
    approved_at = ts if approved_by is not None else None
    if auth is not None and not is_owner_role(auth.role):
        settings = ensure_shop_security_settings(conn, shop_id)
        if settings["require_staff_approval"]:
            approval_status = "pending_owner_approval"
    actor_uid = auth.user_id if auth else None
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"

    cur = conn.execute(
        """
        INSERT INTO commitments (
            shop_id, party_kind, supplier_id, customer_id, party_name, party_phonetic_key,
            commitment_type, description, item_name, quantity, unit, amount,
            fulfilled_quantity, fulfilled_amount, due_date, due_condition,
            status, source_delivery_id, source_delivery_item_id,
            original_transcript, client_request_id, created_at, updated_at,
            created_by_user_id, source, approval_status, approved_by_user_id, approved_at,
            voice_attribution
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            party_kind,
            supplier_id,
            customer_id,
            resolved_party_name,
            party_key,
            commitment_type,
            description.strip(),
            item_name.strip() if item_name else None,
            quantity,
            unit.strip() if unit else None,
            amount,
            due_date,
            due_condition.strip() if due_condition else None,
            initial_status,
            source_delivery_id,
            source_delivery_item_id,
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
    cid = int(cur.lastrowid)
    _record_event(
        conn,
        commitment_id=cid,
        event_type="created",
        new_status=initial_status,
        note=description.strip(),
        transcript=original_transcript,
        created_at=ts,
    )
    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=actor_uid,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="commitment_created",
        module="promises",
        record_id=str(cid),
        new_value={
            "party_name": resolved_party_name,
            "commitment_type": commitment_type,
            "quantity": quantity,
            "amount": amount,
            "approval_status": approval_status,
            "voice_attribution": voice_attribution,
        },
        source=clean_source,
        auth_context={"role": auth.role if auth else "owner"},
        client_request_id=client_request_id,
        created_at=ts,
    )
    row = conn.execute(
        "SELECT * FROM commitments WHERE id = ? AND shop_id = ?",
        (cid, shop_id),
    ).fetchone()
    return _row_to_commitment(row), True


def get_commitment(
    conn: sqlite3.Connection,
    commitment_id: int,
    *,
    shop_id: int,
) -> dict[str, Any] | None:
    """Return a single commitment belonging to `shop_id` with its event history."""
    row = conn.execute(
        "SELECT * FROM commitments WHERE id = ? AND shop_id = ?",
        (commitment_id, shop_id),
    ).fetchone()
    if row is None:
        return None
    item = _row_to_commitment(row)
    events = conn.execute(
        "SELECT * FROM commitment_events WHERE commitment_id = ? ORDER BY created_at ASC, id ASC",
        (commitment_id,),
    ).fetchall()
    item["events"] = [
        {
            "id": int(e["id"]),
            "event_type": str(e["event_type"]),
            "delta_quantity": float(e["delta_quantity"]) if e["delta_quantity"] is not None else None,
            "delta_amount": int(e["delta_amount"]) if e["delta_amount"] is not None else None,
            "previous_status": e["previous_status"],
            "new_status": str(e["new_status"]),
            "note": e["note"],
            "transcript": e["transcript"],
            "created_at": str(e["created_at"]),
        }
        for e in events
    ]
    return item


def list_commitments(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    status: str | None = None,
    party_name: str | None = None,
) -> dict[str, Any]:
    """List commitments for `shop_id` with summary counts and party groupings."""
    rows = conn.execute(
        "SELECT * FROM commitments WHERE shop_id = ? ORDER BY updated_at DESC, id DESC",
        (shop_id,),
    ).fetchall()
    all_items = [_row_to_commitment(r) for r in rows]

    counts = {
        "total": len(all_items),
        "pending": 0,
        "partially_fulfilled": 0,
        "overdue": 0,
        "fulfilled": 0,
        "cancelled": 0,
        "disputed": 0,
    }
    for c in all_items:
        st = c["status"]
        if st in counts:
            counts[st] += 1

    filtered = all_items
    if status and status != "all":
        if status == "open":
            filtered = [c for c in filtered if c["status"] in OPEN_STATUSES]
        else:
            filtered = [c for c in filtered if c["status"] == status]

    if party_name and party_name.strip():
        target_key = phonetic_key(normalize_text(party_name) or party_name.strip())
        needle = party_name.strip().lower()
        filtered = [
            c
            for c in filtered
            if needle in c["party_name"].lower()
            or (
                target_key
                and phonetic_key(normalize_text(c["party_name"]) or c["party_name"]) == target_key
            )
        ]

    groups_map: dict[str, dict[str, Any]] = {}
    for c in all_items:
        if c["status"] not in OPEN_STATUSES:
            continue
        pname = c["party_name"]
        if pname not in groups_map:
            groups_map[pname] = {
                "party_name": pname,
                "party_kind": c["party_kind"],
                "open_count": 0,
                "overdue_count": 0,
            }
        groups_map[pname]["open_count"] += 1
        if c["status"] == "overdue":
            groups_map[pname]["overdue_count"] += 1

    party_groups = sorted(
        groups_map.values(),
        key=lambda g: (-g["overdue_count"], -g["open_count"], g["party_name"].lower()),
    )

    return {
        "commitments": filtered,
        "counts": counts,
        "party_groups": party_groups,
    }


def find_matching_open_commitments(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    party_name: str | None = None,
    item_name: str | None = None,
) -> list[dict[str, Any]]:
    """Find open commitments in `shop_id` matching party and/or item."""
    rows = conn.execute(
        "SELECT * FROM commitments "
        "WHERE shop_id = ? AND status IN ('pending', 'partially_fulfilled', 'overdue', 'disputed') "
        "ORDER BY created_at ASC, id ASC",
        (shop_id,),
    ).fetchall()
    open_items = [_row_to_commitment(r) for r in rows]
    if not open_items:
        return []

    matches = open_items
    if party_name and party_name.strip():
        p_needle = party_name.strip().lower()
        p_key = phonetic_key(normalize_text(party_name) or party_name.strip())
        party_matches = [
            c
            for c in matches
            if p_needle in c["party_name"].lower()
            or c["party_name"].lower() in p_needle
            or (
                p_key
                and phonetic_key(normalize_text(c["party_name"]) or c["party_name"]) == p_key
            )
        ]
        if party_matches:
            matches = party_matches
        else:
            return []

    if item_name and item_name.strip():
        i_needle = item_name.strip().lower()
        item_matches = [
            c
            for c in matches
            if (c["item_name"] and (i_needle in c["item_name"].lower() or c["item_name"].lower() in i_needle))
            or i_needle in c["description"].lower()
        ]
        if item_matches:
            matches = item_matches

    return matches


def apply_fulfilment_update(
    conn: sqlite3.Connection,
    commitment_id: int,
    *,
    shop_id: int,
    fulfilled_quantity_delta: float | None = None,
    fulfilled_amount_delta: int | None = None,
    mark_fulfilled: bool = False,
    new_status: str | None = None,
    note: str | None = None,
    transcript: str | None = None,
    client_request_id: str | None = None,
    expected_updated_at: str | None = None,
    force_resolve_conflict: bool = False,
    source: str = "manual",
    auth: AuthContext | None = None,
) -> dict[str, Any]:
    """Update fulfilment progress or status deterministically within `shop_id`."""
    auth_ctx: dict[str, Any] = {"role": auth.role if auth else "owner"}
    if auth is not None and new_status in ("cancelled", "disputed"):
        auth_ctx = assert_owner_step_up(conn, auth, action_label="commitment_sensitive_status")

    row = conn.execute(
        "SELECT * FROM commitments WHERE id = ? AND shop_id = ?",
        (commitment_id, shop_id),
    ).fetchone()
    if row is None:
        raise LookupError(f"Commitment {commitment_id} not found.")

    if client_request_id:
        existing_evt = conn.execute(
            "SELECT id FROM commitment_events WHERE commitment_id = ? AND client_request_id = ?",
            (commitment_id, client_request_id),
        ).fetchone()
        if existing_evt is not None:
            return get_commitment(conn, commitment_id, shop_id=shop_id)  # type: ignore[return-value]

    if expected_updated_at and str(row["updated_at"]) != expected_updated_at and not force_resolve_conflict:
        raise AppError(
            status_code=409,
            code="sync_conflict",
            message="Commitment was updated on server since this offline draft was created.",
            details={
                "module": "promises",
                "commitment_id": commitment_id,
                "party_name": str(row["party_name"]),
                "expected_updated_at": expected_updated_at,
                "server_updated_at": str(row["updated_at"]),
                "server_record": _row_to_commitment(row),
            },
        )
    if expected_updated_at and force_resolve_conflict:
        auth_ctx["conflict_resolved"] = True

    prev_status = _effective_status(row)
    qty = float(row["quantity"]) if row["quantity"] is not None else None
    amt = int(row["amount"]) if row["amount"] is not None else None
    curr_qty = float(row["fulfilled_quantity"] or 0)
    curr_amt = int(row["fulfilled_amount"] or 0)

    next_qty = curr_qty
    next_amt = curr_amt
    event_type = "status_change"

    if mark_fulfilled:
        if qty is not None:
            fulfilled_quantity_delta = max(qty - curr_qty, 0.0)
            next_qty = qty
        if amt is not None:
            fulfilled_amount_delta = max(amt - curr_amt, 0)
            next_amt = amt
        computed_status = "fulfilled"
        event_type = "fulfilled"
    elif fulfilled_quantity_delta is not None or fulfilled_amount_delta is not None:
        if fulfilled_quantity_delta is not None:
            next_qty = round(curr_qty + max(fulfilled_quantity_delta, 0.0), 3)
            if qty is not None:
                next_qty = min(next_qty, qty)
        if fulfilled_amount_delta is not None:
            next_amt = curr_amt + max(fulfilled_amount_delta, 0)
            if amt is not None:
                next_amt = min(next_amt, amt)

        qty_done = qty is None or next_qty >= qty
        amt_done = amt is None or next_amt >= amt
        if (qty is not None or amt is not None) and qty_done and amt_done:
            computed_status = "fulfilled"
            event_type = "fulfilled"
        else:
            computed_status = "partially_fulfilled"
            event_type = "partial_fulfilment"
    elif new_status:
        computed_status = new_status
        event_type = "fulfilled" if new_status == "fulfilled" else "status_change"
    else:
        computed_status = prev_status

    ts = utc_now_iso()
    conn.execute(
        """
        UPDATE commitments
        SET fulfilled_quantity = ?, fulfilled_amount = ?, status = ?, updated_at = ?
        WHERE id = ? AND shop_id = ?
        """,
        (next_qty, next_amt, computed_status, ts, commitment_id, shop_id),
    )
    _record_event(
        conn,
        commitment_id=commitment_id,
        event_type=event_type,
        delta_quantity=fulfilled_quantity_delta,
        delta_amount=fulfilled_amount_delta,
        previous_status=prev_status,
        new_status=computed_status,
        note=note,
        transcript=transcript,
        client_request_id=client_request_id,
        created_at=ts,
    )
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"
    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=auth.user_id if auth else None,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="commitment_updated",
        module="promises",
        record_id=str(commitment_id),
        previous_value={
            "status": prev_status,
            "fulfilled_quantity": curr_qty,
            "fulfilled_amount": curr_amt,
        },
        new_value={
            "status": computed_status,
            "fulfilled_quantity": next_qty,
            "fulfilled_amount": next_amt,
        },
        reason=note,
        source=clean_source,
        auth_context=auth_ctx,
        client_request_id=client_request_id,
        created_at=ts,
    )
    if auth is not None and computed_status in ("cancelled", "disputed"):
        add_security_notification(
            conn,
            shop_id=shop_id,
            category="owner_action",
            title_key="notif_commitment_status",
            params={"party": str(row["party_name"]), "status": computed_status},
            actor_username=auth.username,
        )
    return get_commitment(conn, commitment_id, shop_id=shop_id)  # type: ignore[return-value]
