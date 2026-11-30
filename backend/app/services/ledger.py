"""Ledger service: idempotent entries, balances, running balance, today summary, void."""

import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.services.customers import (
    add_alias,
    create_customer,
    find_customer_by_phonetic_key,
    get_customer,
    utc_now_iso,
)

IST = ZoneInfo("Asia/Kolkata")


def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "customer_id": int(row["customer_id"]),
        "type": str(row["type"]),
        "amount": int(row["amount"]),
        "language": str(row["language"]),
        "spoken_text": row["spoken_text"],
        "client_request_id": row["client_request_id"],
        "created_at": str(row["created_at"]),
        "voided_at": row["voided_at"],
    }


def get_customer_balance(conn: sqlite3.Connection, customer_id: int) -> int:
    """Compute a customer's current balance from active entries (credit - payment)."""
    row = conn.execute(
        """
        SELECT COALESCE(
            SUM(CASE WHEN type = 'credit' THEN amount ELSE -amount END),
            0
        ) AS balance
        FROM entries
        WHERE customer_id = ? AND voided_at IS NULL
        """,
        (customer_id,),
    ).fetchone()
    return int(row["balance"]) if row else 0


def get_customer_last_entry_at(conn: sqlite3.Connection, customer_id: int) -> str | None:
    """Return the most recent active entry timestamp for a customer, or None."""
    row = conn.execute(
        """
        SELECT MAX(created_at) AS last_entry_at
        FROM entries
        WHERE customer_id = ? AND voided_at IS NULL
        """,
        (customer_id,),
    ).fetchone()
    return str(row["last_entry_at"]) if row and row["last_entry_at"] else None


def create_entry(
    conn: sqlite3.Connection,
    *,
    customer_id: int | None,
    customer_name: str | None,
    entry_type: str,
    amount: int,
    language: str,
    spoken_text: str | None = None,
    client_request_id: str | None = None,
    created_at: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Insert a confirmed entry idempotently by `client_request_id`.

    Returns `(entry_dict, customer_summary_dict, created_new)`.
    When `client_request_id` was already recorded, `created_new` is False.
    """
    if client_request_id:
        existing = conn.execute(
            "SELECT * FROM entries WHERE client_request_id = ?",
            (client_request_id,),
        ).fetchone()
        if existing is not None:
            entry = _row_to_entry(existing)
            cust = get_customer(conn, entry["customer_id"])
            balance = get_customer_balance(conn, entry["customer_id"])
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
        existing_cust = find_customer_by_phonetic_key(conn, cleaned_name)
        if existing_cust is not None:
            resolved_customer_id = existing_cust["id"]
            display_name = existing_cust["display_name"]
            add_alias(conn, resolved_customer_id, cleaned_name)
        else:
            cust = create_customer(conn, cleaned_name, created_at=created_at)
            resolved_customer_id = cust["id"]
            display_name = cust["display_name"]
    else:
        cust = get_customer(conn, customer_id)
        if cust is None:
            raise LookupError(f"Customer {customer_id} not found.")
        resolved_customer_id = cust["id"]
        display_name = cust["display_name"]
        if customer_name and customer_name.strip():
            add_alias(conn, resolved_customer_id, customer_name.strip())

    ts = created_at or utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO entries (
            customer_id, type, amount, language, spoken_text, client_request_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            resolved_customer_id,
            entry_type,
            amount,
            language,
            spoken_text,
            client_request_id,
            ts,
        ),
    )
    entry_id = int(cur.lastrowid)
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    balance = get_customer_balance(conn, resolved_customer_id)
    return (
        _row_to_entry(row),
        {
            "id": resolved_customer_id,
            "display_name": display_name,
            "balance": balance,
        },
        True,
    )


def list_customers_with_balances(conn: sqlite3.Connection) -> dict[str, Any]:
    """List all customers ordered by largest balance first, plus total_baaki."""
    rows = conn.execute(
        """
        SELECT
            c.id,
            c.display_name,
            c.created_at,
            COALESCE(
                SUM(
                    CASE
                        WHEN e.voided_at IS NULL AND e.type = 'credit' THEN e.amount
                        WHEN e.voided_at IS NULL AND e.type = 'payment' THEN -e.amount
                        ELSE 0
                    END
                ),
                0
            ) AS balance,
            MAX(CASE WHEN e.voided_at IS NULL THEN e.created_at ELSE NULL END) AS last_entry_at
        FROM customers c
        LEFT JOIN entries e ON e.customer_id = c.id
        GROUP BY c.id
        ORDER BY balance DESC, c.id ASC
        """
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


def get_customer_ledger(conn: sqlite3.Connection, customer_id: int) -> dict[str, Any] | None:
    """Return customer details, current balance, and active entries with running balance."""
    cust = get_customer(conn, customer_id)
    if cust is None:
        return None

    rows = conn.execute(
        """
        SELECT *
        FROM entries
        WHERE customer_id = ? AND voided_at IS NULL
        ORDER BY created_at ASC, id ASC
        """,
        (customer_id,),
    ).fetchall()

    running = 0
    entries_with_running: list[dict[str, Any]] = []
    for r in rows:
        amt = int(r["amount"])
        etype = str(r["type"])
        if etype == "credit":
            running += amt
        else:
            running -= amt
        item = _row_to_entry(r)
        item["running_balance"] = running
        entries_with_running.append(item)

    return {
        "id": cust["id"],
        "display_name": cust["display_name"],
        "created_at": cust["created_at"],
        "balance": running,
        "entries": entries_with_running,
    }


def _parse_iso_to_ist_date(ts: str):
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(IST).date()


def get_today_summary(
    conn: sqlite3.Connection,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Compute today's credit_total, payment_total, and entry count in Asia/Kolkata."""
    ref = now_utc or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    today_ist = ref.astimezone(IST).date()

    rows = conn.execute(
        "SELECT type, amount, created_at FROM entries WHERE voided_at IS NULL"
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


def get_latest_active_entry(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """Return the most recent non-voided entry for the UNDO intent."""
    row = conn.execute(
        """
        SELECT e.id, e.customer_id, c.display_name AS customer, e.type, e.amount, e.created_at
        FROM entries e
        JOIN customers c ON c.id = e.customer_id
        WHERE e.voided_at IS NULL
        ORDER BY e.created_at DESC, e.id DESC
        LIMIT 1
        """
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
    voided_at: str | None = None,
) -> dict[str, Any]:
    """Mark an entry as voided (excluded from balances, preserved in DB)."""
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise LookupError(f"Entry {entry_id} not found.")

    if row["voided_at"] is None:
        ts = voided_at or utc_now_iso()
        conn.execute(
            "UPDATE entries SET voided_at = ? WHERE id = ?",
            (ts, entry_id),
        )
        row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()

    entry = _row_to_entry(row)
    cust = get_customer(conn, entry["customer_id"])
    balance = get_customer_balance(conn, entry["customer_id"])
    return {
        "entry": entry,
        "customer": {
            "id": entry["customer_id"],
            "display_name": cust["display_name"] if cust else "",
            "balance": balance,
        },
    }
