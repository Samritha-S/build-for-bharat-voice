"""Tests for ledger service: balances, running balance, idempotency, voiding, and IST midnight."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.db import get_db, init_db
from app.services.customers import match_spoken_customer
from app.services.ledger import (
    create_entry,
    get_customer_balance,
    get_customer_ledger,
    get_today_summary,
    list_customers_with_balances,
    void_entry,
)
from app.services.seed import seed_demo_data


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    db_file = str(tmp_path / "test_khata.db")
    monkeypatch.setenv("DB_PATH", db_file)
    init_db(db_file)
    with get_db(db_file) as conn:
        conn.execute(
            "INSERT INTO shops (id, name, created_at) VALUES (1, 'Test Shop', '2026-01-01T00:00:00Z')"
        )
    return db_file


def test_idempotent_insert_and_running_balance(temp_db: str) -> None:
    with get_db(temp_db) as conn:
        e1, cust1, created1 = create_entry(
            conn,
            shop_id=1,
            customer_id=None,
            customer_name="Ramesh",
            entry_type="credit",
            amount=500,
            language="en-IN",
            spoken_text="Ramesh 500 udhaar",
            client_request_id="req-1",
            created_at="2026-11-29T10:00:00Z",
        )
        assert created1 is True
        assert cust1["balance"] == 500

        # Repeat with the exact same client_request_id -> does not insert again
        e1_dup, cust1_dup, created_dup = create_entry(
            conn,
            shop_id=1,
            customer_id=cust1["id"],
            customer_name="Ramesh",
            entry_type="credit",
            amount=500,
            language="en-IN",
            spoken_text="Ramesh 500 udhaar",
            client_request_id="req-1",
            created_at="2026-11-29T10:00:05Z",
        )
        assert created_dup is False
        assert e1_dup["id"] == e1["id"]
        assert cust1_dup["balance"] == 500

        # Add a payment entry with a new script alias ("रमेश")
        _, cust2, created2 = create_entry(
            conn,
            shop_id=1,
            customer_id=cust1["id"],
            customer_name="रमेश",
            entry_type="payment",
            amount=200,
            language="hi-IN",
            spoken_text="रमेश ने 200 दिए",
            client_request_id="req-2",
            created_at="2026-11-29T11:00:00Z",
        )
        assert created2 is True
        assert cust2["balance"] == 300

        # Check running balance in customer ledger detail
        ledger = get_customer_ledger(conn, cust1["id"], shop_id=1)
        assert ledger is not None
        assert ledger["balance"] == 300
        assert [row["running_balance"] for row in ledger["entries"]] == [500, 300]

        # Confirm the Devanagari alias was recorded
        match = match_spoken_customer(conn, "रमेश", shop_id=1)
        assert match.status == "existing"
        assert match.customer_id == cust1["id"]


def test_new_customer_entry_reuses_existing_phonetic_key(temp_db: str) -> None:
    """When customer_id is None but an existing customer has the same phonetic key,
    do not create a duplicate customer; attach the entry and store the new alias.
    """
    with get_db(temp_db) as conn:
        _, cust1, _ = create_entry(
            conn,
            shop_id=1,
            customer_id=None,
            customer_name="Ramesh",
            entry_type="credit",
            amount=300,
            language="en-IN",
            client_request_id="dedup-1",
        )

        # Save with customer_id=None and Devanagari "रमेश" (same phonetic key RMS)
        _, cust2, _ = create_entry(
            conn,
            shop_id=1,
            customer_id=None,
            customer_name="रमेश",
            entry_type="credit",
            amount=200,
            language="hi-IN",
            client_request_id="dedup-2",
        )
        assert cust2["id"] == cust1["id"]
        assert cust2["display_name"] == "Ramesh"
        assert cust2["balance"] == 500

        listing = list_customers_with_balances(conn, shop_id=1)
        assert len(listing["customers"]) == 1

        # Spoken query for "रमेश" still resolves to the single existing customer
        match = match_spoken_customer(conn, "रमेश", shop_id=1)
        assert match.status == "existing"
        assert match.customer_id == cust1["id"]


def test_void_entry_and_negative_balance(temp_db: str) -> None:
    with get_db(temp_db) as conn:
        entry_c, cust, _ = create_entry(
            conn,
            shop_id=1,
            customer_id=None,
            customer_name="Sunita",
            entry_type="credit",
            amount=200,
            language="en-IN",
            client_request_id="sunita-1",
        )
        cid = cust["id"]

        create_entry(
            conn,
            shop_id=1,
            customer_id=cid,
            customer_name="Sunita",
            entry_type="payment",
            amount=350,
            language="en-IN",
            client_request_id="sunita-2",
        )
        # Customer paid 150 ahead -> negative balance (-150)
        assert get_customer_balance(conn, cid, shop_id=1) == -150

        # Void the initial 200 credit -> balance becomes -350
        void_res = void_entry(conn, entry_c["id"], shop_id=1)
        assert void_res["entry"]["voided_at"] is not None
        assert void_res["customer"]["balance"] == -350

        # Active ledger excludes the voided row, but database still holds it
        ledger = get_customer_ledger(conn, cid, shop_id=1)
        assert ledger is not None
        assert len(ledger["entries"]) == 1
        total_rows = conn.execute(
            "SELECT COUNT(*) AS cnt FROM entries WHERE customer_id = ?", (cid,)
        ).fetchone()["cnt"]
        assert total_rows == 2


def test_today_summary_asia_kolkata_midnight_edge(temp_db: str) -> None:
    """Verify 'today' boundary at midnight Asia/Kolkata (UTC+05:30)."""
    ref_now = datetime(2026, 11, 30, 6, 0, 0, tzinfo=UTC)  # 11:30 AM IST on 30 Nov

    with get_db(temp_db) as conn:
        _, cust, _ = create_entry(
            conn,
            shop_id=1,
            customer_id=None,
            customer_name="Karthik",
            entry_type="credit",
            amount=999,
            language="ta-IN",
            created_at="2026-11-29T18:29:59Z",  # 23:59:59 IST on 29 Nov
        )
        cid = cust["id"]

        create_entry(
            conn,
            shop_id=1,
            customer_id=cid,
            customer_name="Karthik",
            entry_type="credit",
            amount=400,
            language="ta-IN",
            created_at="2026-11-29T18:30:01Z",  # 00:00:01 IST on 30 Nov
        )
        create_entry(
            conn,
            shop_id=1,
            customer_id=cid,
            customer_name="Karthik",
            entry_type="payment",
            amount=150,
            language="ta-IN",
            created_at="2026-11-30T18:29:59Z",  # 23:59:59 IST on 30 Nov
        )
        create_entry(
            conn,
            shop_id=1,
            customer_id=cid,
            customer_name="Karthik",
            entry_type="credit",
            amount=777,
            language="ta-IN",
            created_at="2026-11-30T18:30:00Z",  # 00:00:00 IST on 1 Dec
        )

        summary = get_today_summary(conn, shop_id=1, now_utc=ref_now)
        assert summary == {
            "credit_total": 400,
            "payment_total": 150,
            "entries": 2,
        }


def test_seed_demo_data_and_sorting(temp_db: str) -> None:
    with get_db(temp_db) as conn:
        res1 = seed_demo_data(conn, shop_id=1)
        assert res1["seeded"] is True
        assert res1["customers"] == 5

        # Second call without reset does nothing
        res2 = seed_demo_data(conn, shop_id=1, reset=False)
        assert res2["seeded"] is False
        assert res2["customers"] == 5

        listing = list_customers_with_balances(conn, shop_id=1)
        balances = [c["balance"] for c in listing["customers"]]
        assert balances == sorted(balances, reverse=True)
        assert listing["total_baaki"] == sum(balances)
