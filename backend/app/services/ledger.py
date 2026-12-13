"""Ledger service: shop-scoped idempotent entries, balances, today summary, void."""

import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.errors import AppError
from app.security import AuthContext, is_owner_role, utc_iso
from app.services.audit import add_security_notification, append_audit_event
from app.services.customers import (
    add_alias,
    create_customer,
    find_customer_by_phonetic_key,
    get_customer,
    utc_now_iso,
)
from app.services.owner_lock import assert_owner_step_up, ensure_shop_security_settings

IST = ZoneInfo("Asia/Kolkata")


def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": int(row["id"]),
        "customer_id": int(row["customer_id"]),
        "type": str(row["type"]),
        "amount": int(row["amount"]),
        "language": str(row["language"]),
        "spoken_text": row["spoken_text"],
        "item_note": row["item_note"] if "item_note" in keys else None,
        "client_request_id": row["client_request_id"],
        "created_at": str(row["created_at"]),
        "voided_at": row["voided_at"],
        "source": str(row["source"]) if "source" in keys and row["source"] else "manual",
        "approval_status": (
            str(row["approval_status"])
            if "approval_status" in keys and row["approval_status"]
            else "confirmed"
        ),
        "created_by_user_id": row["created_by_user_id"] if "created_by_user_id" in keys else None,
        "created_by_username": row["created_by_username"] if "created_by_username" in keys else None,
        "approved_by_user_id": row["approved_by_user_id"] if "approved_by_user_id" in keys else None,
        "approved_by_username": row["approved_by_username"] if "approved_by_username" in keys else None,
        "approved_at": row["approved_at"] if "approved_at" in keys else None,
        "voice_attribution": (
            str(row["voice_attribution"])
            if "voice_attribution" in keys and row["voice_attribution"]
            else "voice_id_unavailable"
        ),
        "corrected_from_entry_id": (
            row["corrected_from_entry_id"] if "corrected_from_entry_id" in keys else None
        ),
        "correction_reason": row["correction_reason"] if "correction_reason" in keys else None,
    }


def _resolve_approval_state(conn: sqlite3.Connection, auth: AuthContext | None) -> tuple[str, int | None, str | None]:
    if auth is None or is_owner_role(auth.role):
        uid = auth.user_id if auth else None
        return "confirmed", uid, utc_now_iso()
    settings = ensure_shop_security_settings(conn, auth.shop_id)
    if settings["require_staff_approval"]:
        return "pending_owner_approval", None, None
    return "confirmed", None, None


def get_customer_balance(
    conn: sqlite3.Connection,
    customer_id: int,
    *,
    shop_id: int,
) -> int:
    """Compute a customer's confirmed balance within `shop_id` (credit - payment)."""
    row = conn.execute(
        """
        SELECT COALESCE(
            SUM(CASE WHEN type = 'credit' THEN amount ELSE -amount END),
            0
        ) AS balance
        FROM entries
        WHERE shop_id = ?
          AND customer_id = ?
          AND voided_at IS NULL
          AND COALESCE(approval_status, 'confirmed') = 'confirmed'
        """,
        (shop_id, customer_id),
    ).fetchone()
    return int(row["balance"]) if row else 0


def get_customer_last_entry_at(
    conn: sqlite3.Connection,
    customer_id: int,
    *,
    shop_id: int,
) -> str | None:
    """Return the most recent active entry timestamp for a customer in `shop_id`."""
    row = conn.execute(
        """
        SELECT MAX(created_at) AS last_entry_at
        FROM entries
        WHERE shop_id = ? AND customer_id = ? AND voided_at IS NULL
        """,
        (shop_id, customer_id),
    ).fetchone()
    return str(row["last_entry_at"]) if row and row["last_entry_at"] else None


def create_entry(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    customer_id: int | None,
    customer_name: str | None,
    entry_type: str,
    amount: int,
    language: str,
    spoken_text: str | None = None,
    item_note: str | None = None,
    client_request_id: str | None = None,
    created_at: str | None = None,
    source: str = "manual",
    voice_attribution: str = "voice_id_unavailable",
    expected_customer_balance: int | None = None,
    force_resolve_conflict: bool = False,
    auth: AuthContext | None = None,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Insert a confirmed entry for `shop_id` idempotently by `client_request_id`."""
    if client_request_id:
        existing = conn.execute(
            "SELECT * FROM entries WHERE shop_id = ? AND client_request_id = ?",
            (shop_id, client_request_id),
        ).fetchone()
        if existing is not None:
            entry = _row_to_entry(existing)
            cust = get_customer(conn, entry["customer_id"], shop_id=shop_id)
            balance = get_customer_balance(conn, entry["customer_id"], shop_id=shop_id)
            return (
                entry,
                {
                    "id": entry["customer_id"],
                    "display_name": cust["display_name"] if cust else "",
                    "balance": balance,
                },
                False,
            )

    if customer_id is None:
        cleaned_name = (customer_name or "").strip()
        if not cleaned_name:
            raise ValueError("customer_name is required when customer_id is null.")
        existing_cust = find_customer_by_phonetic_key(conn, cleaned_name, shop_id=shop_id)
        if existing_cust is not None:
            resolved_customer_id = existing_cust["id"]
            display_name = existing_cust["display_name"]
            add_alias(conn, resolved_customer_id, cleaned_name, shop_id=shop_id)
        else:
            cust = create_customer(conn, cleaned_name, shop_id=shop_id, created_at=created_at)
            resolved_customer_id = cust["id"]
            display_name = cust["display_name"]
    else:
        cust = get_customer(conn, customer_id, shop_id=shop_id)
        if cust is None:
            raise LookupError(f"Customer {customer_id} not found.")
        resolved_customer_id = cust["id"]
        display_name = cust["display_name"]
        if customer_name and customer_name.strip():
            add_alias(conn, resolved_customer_id, customer_name.strip(), shop_id=shop_id)

    conflict_resolved = False
    if expected_customer_balance is not None and not force_resolve_conflict:
        current_balance = get_customer_balance(conn, resolved_customer_id, shop_id=shop_id)
        if current_balance != expected_customer_balance:
            raise AppError(
                status_code=409,
                code="sync_conflict",
                message="Customer balance changed on server since this offline draft was created.",
                details={
                    "module": "khata",
                    "customer_id": resolved_customer_id,
                    "customer_name": display_name,
                    "expected_balance": expected_customer_balance,
                    "server_balance": current_balance,
                },
            )
    elif expected_customer_balance is not None and force_resolve_conflict:
        conflict_resolved = True

    ts = created_at or utc_now_iso()
    approval_status, approved_by, approved_at = _resolve_approval_state(conn, auth)
    actor_uid = auth.user_id if auth else None
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"
    cur = conn.execute(
        """
        INSERT INTO entries (
            shop_id, customer_id, type, amount, language, spoken_text, item_note,
            client_request_id, created_at,
            created_by_user_id, source, approval_status, approved_by_user_id, approved_at,
            voice_attribution
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            resolved_customer_id,
            entry_type,
            amount,
            language,
            spoken_text,
            item_note,
            client_request_id,
            ts,
            actor_uid,
            clean_source,
            approval_status,
            approved_by,
            approved_at,
            voice_attribution,
        ),
    )
    entry_id = int(cur.lastrowid)
    row = conn.execute(
        """
        SELECT e.*, u.username AS created_by_username, au.username AS approved_by_username
        FROM entries e
        LEFT JOIN users u ON u.id = e.created_by_user_id
        LEFT JOIN users au ON au.id = e.approved_by_user_id
        WHERE e.id = ? AND e.shop_id = ?
        """,
        (entry_id, shop_id),
    ).fetchone()
    entry_out = _row_to_entry(row)
    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=actor_uid,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="entry_created",
        module="khata",
        record_id=str(entry_id),
        new_value={
            "customer_id": resolved_customer_id,
            "customer_name": display_name,
            "type": entry_type,
            "amount": amount,
            "approval_status": approval_status,
            "voice_attribution": voice_attribution,
        },
        source=clean_source,
        auth_context={
            "role": auth.role if auth else "owner",
            **({"conflict_resolved": True} if conflict_resolved else {}),
        },
        client_request_id=client_request_id,
        created_at=ts,
    )
    balance = get_customer_balance(conn, resolved_customer_id, shop_id=shop_id)
    return (
        entry_out,
        {
            "id": resolved_customer_id,
            "display_name": display_name,
            "balance": balance,
        },
        True,
    )


def list_customers_with_balances(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
) -> dict[str, Any]:
    """List all customers in `shop_id` ordered by largest balance first."""
    rows = conn.execute(
        """
        SELECT
            c.id,
            c.display_name,
            c.created_at,
            COALESCE(
                SUM(
                    CASE
                        WHEN e.voided_at IS NULL AND COALESCE(e.approval_status, 'confirmed') = 'confirmed' AND e.type = 'credit' THEN e.amount
                        WHEN e.voided_at IS NULL AND COALESCE(e.approval_status, 'confirmed') = 'confirmed' AND e.type = 'payment' THEN -e.amount
                        ELSE 0
                    END
                ),
                0
            ) AS balance,
            MAX(CASE WHEN e.voided_at IS NULL THEN e.created_at ELSE NULL END) AS last_entry_at
        FROM customers c
        LEFT JOIN entries e ON e.customer_id = c.id AND e.shop_id = c.shop_id
        WHERE c.shop_id = ?
        GROUP BY c.id
        ORDER BY balance DESC, c.id ASC
        """,
        (shop_id,),
    ).fetchall()

    customers = [
        {
            "id": int(r["id"]),
            "display_name": str(r["display_name"]),
            "balance": int(r["balance"]),
            "last_entry_at": r["last_entry_at"],
            "created_at": str(r["created_at"]),
        }
        for r in rows
    ]
    total_baaki = sum(c["balance"] for c in customers)
    return {
        "customers": customers,
        "total_baaki": total_baaki,
    }


def get_customer_ledger(
    conn: sqlite3.Connection,
    customer_id: int,
    *,
    shop_id: int,
) -> dict[str, Any] | None:
    """Return customer details, active entries, and full immutable history for `shop_id`."""
    cust = get_customer(conn, customer_id, shop_id=shop_id)
    if cust is None:
        return None

    rows = conn.execute(
        """
        SELECT e.*, u.username AS created_by_username, au.username AS approved_by_username
        FROM entries e
        LEFT JOIN users u ON u.id = e.created_by_user_id
        LEFT JOIN users au ON au.id = e.approved_by_user_id
        WHERE e.shop_id = ? AND e.customer_id = ?
        ORDER BY e.created_at ASC, e.id ASC
        """,
        (shop_id, customer_id),
    ).fetchall()

    running = 0
    entries_with_running: list[dict[str, Any]] = []
    history_entries: list[dict[str, Any]] = []
    for r in rows:
        item = _row_to_entry(r)
        is_active_confirmed = (
            item["voided_at"] is None and item["approval_status"] == "confirmed"
        )
        if is_active_confirmed:
            amt = int(r["amount"])
            etype = str(r["type"])
            if etype == "credit":
                running += amt
            else:
                running -= amt
            active_item = dict(item)
            active_item["running_balance"] = running
            entries_with_running.append(active_item)
        history_entries.append(item)

    return {
        "id": cust["id"],
        "display_name": cust["display_name"],
        "created_at": cust["created_at"],
        "balance": running,
        "entries": entries_with_running,
        "history_entries": history_entries,
    }


def _parse_iso_to_ist_date(ts: str):
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(IST).date()


def get_today_summary(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Compute today's credit_total, payment_total, and entry count in Asia/Kolkata."""
    ref = now_utc or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    today_ist = ref.astimezone(IST).date()

    rows = conn.execute(
        """
        SELECT type, amount, created_at
        FROM entries
        WHERE shop_id = ?
          AND voided_at IS NULL
          AND COALESCE(approval_status, 'confirmed') = 'confirmed'
        """,
        (shop_id,),
    ).fetchall()

    credit_total = 0
    payment_total = 0
    count = 0

    for r in rows:
        if _parse_iso_to_ist_date(str(r["created_at"])) == today_ist:
            count += 1
            amt = int(r["amount"])
            if r["type"] == "credit":
                credit_total += amt
            else:
                payment_total += amt

    return {
        "credit_total": credit_total,
        "payment_total": payment_total,
        "entries": count,
    }


def get_latest_active_entry(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
) -> dict[str, Any] | None:
    """Return the most recent non-voided entry in `shop_id` for the UNDO intent."""
    row = conn.execute(
        """
        SELECT e.id, e.customer_id, c.display_name AS customer, e.type, e.amount, e.created_at
        FROM entries e
        JOIN customers c ON c.id = e.customer_id AND c.shop_id = e.shop_id
        WHERE e.shop_id = ? AND e.voided_at IS NULL
        ORDER BY e.created_at DESC, e.id DESC
        LIMIT 1
        """,
        (shop_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "customer_id": int(row["customer_id"]),
        "customer": str(row["customer"]),
        "type": str(row["type"]),
        "amount": int(row["amount"]),
        "created_at": str(row["created_at"]),
    }


def void_entry(
    conn: sqlite3.Connection,
    entry_id: int,
    *,
    shop_id: int,
    voided_at: str | None = None,
    reason: str | None = None,
    auth: AuthContext | None = None,
) -> dict[str, Any]:
    """Reverse/void a confirmed entry belonging to `shop_id` while preserving history."""
    auth_ctx: dict[str, Any] | None = None
    if auth is not None:
        auth_ctx = assert_owner_step_up(conn, auth, action_label="void_entry")

    row = conn.execute(
        "SELECT * FROM entries WHERE id = ? AND shop_id = ?",
        (entry_id, shop_id),
    ).fetchone()
    if row is None:
        raise LookupError(f"Entry {entry_id} not found.")

    if row["voided_at"] is None:
        ts = voided_at or utc_now_iso()
        conn.execute(
            "UPDATE entries SET voided_at = ? WHERE id = ? AND shop_id = ?",
            (ts, entry_id, shop_id),
        )
        row = conn.execute(
            """
            SELECT e.*, u.username AS created_by_username, au.username AS approved_by_username
            FROM entries e
            LEFT JOIN users u ON u.id = e.created_by_user_id
            LEFT JOIN users au ON au.id = e.approved_by_user_id
            WHERE e.id = ? AND e.shop_id = ?
            """,
            (entry_id, shop_id),
        ).fetchone()
        append_audit_event(
            conn,
            shop_id=shop_id,
            actor_user_id=auth.user_id if auth else None,
            actor_username=auth.username if auth else "system",
            actor_role=auth.role if auth else "owner",
            action_type="entry_reversed",
            module="khata",
            record_id=str(entry_id),
            previous_value={
                "customer_id": int(row["customer_id"]),
                "type": str(row["type"]),
                "amount": int(row["amount"]),
            },
            new_value={"voided_at": ts},
            reason=reason,
            source="manual",
            auth_context=auth_ctx,
        )
        if auth is not None:
            add_security_notification(
                conn,
                shop_id=shop_id,
                category="financial_correction",
                title_key="notif_entry_reversed",
                params={"amount": str(int(row["amount"]))},
                actor_username=auth.username,
            )

    entry = _row_to_entry(row)
    cust = get_customer(conn, entry["customer_id"], shop_id=shop_id)
    balance = get_customer_balance(conn, entry["customer_id"], shop_id=shop_id)
    return {
        "entry": entry,
        "customer": {
            "id": entry["customer_id"],
            "display_name": cust["display_name"] if cust else "",
            "balance": balance,
        },
    }


def correct_entry(
    conn: sqlite3.Connection,
    entry_id: int,
    *,
    shop_id: int,
    new_amount: int,
    new_type: str | None = None,
    new_item_note: str | None = None,
    reason: str,
    client_request_id: str | None = None,
    source: str = "manual",
    auth: AuthContext,
) -> dict[str, Any]:
    """Traceably correct a financial entry without overwriting the original record."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="correct_entry")

    if client_request_id:
        dup = conn.execute(
            """
            SELECT e.*, u.username AS created_by_username, au.username AS approved_by_username
            FROM entries e
            LEFT JOIN users u ON u.id = e.created_by_user_id
            LEFT JOIN users au ON au.id = e.approved_by_user_id
            WHERE e.shop_id = ? AND e.client_request_id = ?
            """,
            (shop_id, client_request_id),
        ).fetchone()
        if dup is not None:
            orig_row = conn.execute(
                "SELECT * FROM entries WHERE id = ? AND shop_id = ?",
                (entry_id, shop_id),
            ).fetchone()
            new_entry = _row_to_entry(dup)
            cust = get_customer(conn, new_entry["customer_id"], shop_id=shop_id)
            balance = get_customer_balance(conn, new_entry["customer_id"], shop_id=shop_id)
            return {
                "original_entry": _row_to_entry(orig_row) if orig_row else None,
                "corrected_entry": new_entry,
                "customer": {
                    "id": new_entry["customer_id"],
                    "display_name": cust["display_name"] if cust else "",
                    "balance": balance,
                },
                "created": False,
            }

    orig = conn.execute(
        "SELECT * FROM entries WHERE id = ? AND shop_id = ?",
        (entry_id, shop_id),
    ).fetchone()
    if orig is None:
        raise LookupError(f"Entry {entry_id} not found.")
    if orig["voided_at"] is not None:
        raise ValueError("Entry has already been reversed or superseded.")

    now_str = utc_now_iso()
    resolved_type = new_type if new_type in {"credit", "payment"} else str(orig["type"])
    resolved_note = new_item_note if new_item_note is not None else orig["item_note"]
    clean_source = source if source in {"voice", "typed", "manual"} else "manual"

    # Supersede the original row cleanly while leaving its amount, type, and timestamp untouched
    conn.execute(
        "UPDATE entries SET voided_at = ? WHERE id = ? AND shop_id = ?",
        (now_str, entry_id, shop_id),
    )

    cur = conn.execute(
        """
        INSERT INTO entries (
            shop_id, customer_id, type, amount, language, spoken_text, item_note,
            client_request_id, created_at,
            created_by_user_id, source, approval_status, approved_by_user_id, approved_at,
            voice_attribution, corrected_from_entry_id, correction_reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, 'voice_id_unavailable', ?, ?)
        """,
        (
            shop_id,
            int(orig["customer_id"]),
            resolved_type,
            new_amount,
            str(orig["language"]),
            orig["spoken_text"],
            resolved_note,
            client_request_id,
            now_str,
            auth.user_id,
            clean_source,
            auth.user_id,
            now_str,
            entry_id,
            reason.strip(),
        ),
    )
    new_id = int(cur.lastrowid)

    orig_after = conn.execute(
        """
        SELECT e.*, u.username AS created_by_username, au.username AS approved_by_username
        FROM entries e
        LEFT JOIN users u ON u.id = e.created_by_user_id
        LEFT JOIN users au ON au.id = e.approved_by_user_id
        WHERE e.id = ? AND e.shop_id = ?
        """,
        (entry_id, shop_id),
    ).fetchone()
    new_row = conn.execute(
        """
        SELECT e.*, u.username AS created_by_username, au.username AS approved_by_username
        FROM entries e
        LEFT JOIN users u ON u.id = e.created_by_user_id
        LEFT JOIN users au ON au.id = e.approved_by_user_id
        WHERE e.id = ? AND e.shop_id = ?
        """,
        (new_id, shop_id),
    ).fetchone()

    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="entry_corrected",
        module="khata",
        record_id=str(new_id),
        previous_value={
            "entry_id": entry_id,
            "type": str(orig["type"]),
            "amount": int(orig["amount"]),
        },
        new_value={
            "entry_id": new_id,
            "type": resolved_type,
            "amount": new_amount,
            "corrected_from_entry_id": entry_id,
        },
        reason=reason.strip(),
        source=clean_source,
        auth_context=auth_ctx,
        client_request_id=client_request_id,
        created_at=now_str,
    )
    add_security_notification(
        conn,
        shop_id=shop_id,
        category="financial_correction",
        title_key="notif_entry_corrected",
        params={"prev": str(int(orig["amount"])), "next": str(new_amount)},
        actor_username=auth.username,
    )

    cust = get_customer(conn, int(orig["customer_id"]), shop_id=shop_id)
    balance = get_customer_balance(conn, int(orig["customer_id"]), shop_id=shop_id)
    return {
        "original_entry": _row_to_entry(orig_after),
        "corrected_entry": _row_to_entry(new_row),
        "customer": {
            "id": int(orig["customer_id"]),
            "display_name": cust["display_name"] if cust else "",
            "balance": balance,
        },
        "created": True,
    }
