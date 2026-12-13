"""Supplier lookup and creation helpers scoped to a shop."""

import sqlite3
from typing import Any

from app.nlu.normalize import normalize_text
from app.nlu.translit import phonetic_key
from app.services.customers import utc_now_iso


def find_supplier_by_name(
    conn: sqlite3.Connection,
    name: str,
    *,
    shop_id: int,
) -> dict[str, Any] | None:
    """Find an existing supplier in `shop_id` by name or phonetic key."""
    cleaned = name.strip()
    if not cleaned:
        return None
    row = conn.execute(
        "SELECT id, shop_id, display_name, phonetic_key, phone, created_at "
        "FROM suppliers WHERE shop_id = ? AND lower(display_name) = lower(?) LIMIT 1",
        (shop_id, cleaned),
    ).fetchone()
    if row is None:
        key = phonetic_key(normalize_text(cleaned) or cleaned)
        if key:
            row = conn.execute(
                "SELECT id, shop_id, display_name, phonetic_key, phone, created_at "
                "FROM suppliers WHERE shop_id = ? AND phonetic_key = ? ORDER BY id ASC LIMIT 1",
                (shop_id, key),
            ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "shop_id": int(row["shop_id"]),
        "display_name": str(row["display_name"]),
        "phonetic_key": str(row["phonetic_key"]),
        "phone": row["phone"],
        "created_at": str(row["created_at"]),
    }


def get_or_create_supplier(
    conn: sqlite3.Connection,
    display_name: str,
    *,
    shop_id: int,
    phone: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Return existing supplier in `shop_id` or create a new one."""
    cleaned = display_name.strip()
    if not cleaned or len(cleaned) > 80:
        raise ValueError("Supplier name must be between 1 and 80 characters.")
    existing = find_supplier_by_name(conn, cleaned, shop_id=shop_id)
    if existing is not None:
        return existing

    key = phonetic_key(normalize_text(cleaned) or cleaned)
    ts = created_at or utc_now_iso()
    cur = conn.execute(
        "INSERT INTO suppliers (shop_id, display_name, phonetic_key, phone, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (shop_id, cleaned, key, phone, ts),
    )
    supplier_id = int(cur.lastrowid)
    return {
        "id": supplier_id,
        "shop_id": shop_id,
        "display_name": cleaned,
        "phonetic_key": key,
        "phone": phone,
        "created_at": ts,
    }


def list_suppliers(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
) -> list[dict[str, Any]]:
    """Return all suppliers belonging to `shop_id` sorted alphabetically."""
    rows = conn.execute(
        "SELECT id, shop_id, display_name, phonetic_key, phone, created_at "
        "FROM suppliers WHERE shop_id = ? ORDER BY lower(display_name) ASC",
        (shop_id,),
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "shop_id": int(r["shop_id"]),
            "display_name": str(r["display_name"]),
            "phonetic_key": str(r["phonetic_key"]),
            "phone": r["phone"],
            "created_at": str(r["created_at"]),
        }
        for r in rows
    ]
