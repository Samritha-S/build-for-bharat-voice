"""Customer lookup, creation, and cross-script alias management (R5)."""

import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.nlu.names import CustomerCandidate, NameMatchResult, match_customer_name
from app.nlu.normalize import normalize_text
from app.nlu.translit import phonetic_key


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (YYYY-MM-DDTHH:MM:SSZ)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_customer_candidates(conn: sqlite3.Connection) -> list[CustomerCandidate]:
    """Fetch all customer alias records as CustomerCandidate objects."""
    rows = conn.execute(
        """
        SELECT c.id AS customer_id, c.display_name, ca.phonetic_key
        FROM customer_aliases ca
        JOIN customers c ON c.id = ca.customer_id
        ORDER BY c.id ASC, ca.id ASC
        """
    ).fetchall()
    return [
        CustomerCandidate(
            customer_id=int(r["customer_id"]),
            display_name=str(r["display_name"]),
            phonetic_key=str(r["phonetic_key"]),
        )
        for r in rows
    ]


def match_spoken_customer(
    conn: sqlite3.Connection,
    spoken_name: str | None,
) -> NameMatchResult:
    """Match a spoken customer name against all stored customer aliases."""
    candidates = list_customer_candidates(conn)
    return match_customer_name(spoken_name, candidates)


def add_alias(
    conn: sqlite3.Connection,
    customer_id: int,
    alias: str,
) -> None:
    """Record a spoken spelling as an alias for `customer_id` if not already present."""
    cleaned = normalize_text(alias) or alias.strip()
    if not cleaned:
        return
    key = phonetic_key(cleaned)
    if not key:
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO customer_aliases (customer_id, alias, phonetic_key)
        VALUES (?, ?, ?)
        """,
        (customer_id, cleaned, key),
    )


def create_customer(
    conn: sqlite3.Connection,
    display_name: str,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Create a new customer and register their initial display_name alias."""
    name = display_name.strip()
    if not name or len(name) > 60:
        raise ValueError("Customer display_name must be between 1 and 60 characters.")

    ts = created_at or utc_now_iso()
    cur = conn.execute(
        "INSERT INTO customers (display_name, created_at) VALUES (?, ?)",
        (name, ts),
    )
    customer_id = int(cur.lastrowid)
    add_alias(conn, customer_id, name)
    return {
        "id": customer_id,
        "display_name": name,
        "created_at": ts,
    }


def find_customer_by_phonetic_key(
    conn: sqlite3.Connection,
    name: str,
) -> dict[str, Any] | None:
    """Find the earliest existing customer whose alias shares the same phonetic key."""
    key = phonetic_key(normalize_text(name) or name.strip())
    if not key:
        return None
    row = conn.execute(
        """
        SELECT c.id, c.display_name, c.created_at
        FROM customer_aliases ca
        JOIN customers c ON c.id = ca.customer_id
        WHERE ca.phonetic_key = ?
        ORDER BY c.id ASC
        LIMIT 1
        """,
        (key,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "display_name": str(row["display_name"]),
        "created_at": str(row["created_at"]),
    }


def get_customer(conn: sqlite3.Connection, customer_id: int) -> dict[str, Any] | None:
    """Fetch a single customer row by ID."""
    row = conn.execute(
        "SELECT id, display_name, created_at FROM customers WHERE id = ?",
        (customer_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "display_name": str(row["display_name"]),
        "created_at": str(row["created_at"]),
    }
