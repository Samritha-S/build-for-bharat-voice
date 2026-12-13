"""Hackathon readiness tests: off-script NLU, full 4-part demo, edge math, and persistence."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.db import init_db
from app.main import create_app
from app.nlu.business_parser import parse_business_utterance
from app.security import api_rate_limiter, login_rate_limiter
from fastapi.testclient import TestClient


@pytest.fixture()
def env_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    db_file = str(tmp_path / "hackathon_ready.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    init_db(db_file)
    return db_file


def _auth_client(app, username: str = "kirana_owner", password: str = "KiranaPass123") -> TestClient:
    tc = TestClient(app)
    reg = tc.post(
        "/api/auth/register",
        json={"shop_name": "Demo Kirana", "username": username, "password": password},
    )
    assert reg.status_code == 201
    tc.headers["X-CSRF-Token"] = reg.json()["csrf_token"]
    return tc


def test_off_script_natural_language_flexibility_and_ambiguity() -> None:
    # Promise Ledger off-script phrasings
    p1 = parse_business_utterance("Mohan promised me two oil cartons tomorrow.")
    assert p1 is not None and p1.intent == "ADD_PROMISE"
    assert p1.data["party_name"] == "Mohan"
    assert p1.data["quantity"] == 2.0
    assert p1.data["due_date"] is not None

    p2 = parse_business_utterance("Two cartons are still pending from Mohan.")
    assert p2 is not None and p2.intent == "ADD_PROMISE"
    assert p2.data["party_name"] == "Mohan"
    assert p2.data["quantity"] == 2.0

    p3 = parse_business_utterance("Add two missing oil cartons to Mohan's pending list.")
    assert p3 is not None and p3.intent == "ADD_PROMISE"
    assert p3.data["party_name"] == "Mohan"
    assert p3.data["commitment_type"] == "missing_replacement"
    assert p3.data["quantity"] == 2.0

    p4 = parse_business_utterance("Mohan said he'd bring two more in the next delivery.")
    assert p4 is not None and p4.intent == "ADD_PROMISE"
    assert p4.data["party_name"] == "Mohan"
    assert p4.data["quantity"] == 2.0
    assert p4.data["due_condition"] == "next delivery"

    # Lost Sale Ledger off-script phrasings
    l1 = parse_business_utterance("Three people came asking for butter.")
    assert l1 is not None and l1.intent == "ADD_LOST_SALE"
    assert l1.data["customer_count"] == 3
    assert l1.data["product_name"] == "butter"

    l2 = parse_business_utterance("We lost two sales because there was no brown bread.")
    assert l2 is not None and l2.intent == "ADD_LOST_SALE"
    assert l2.data["customer_count"] == 2
    assert l2.data["product_name"] == "brown bread"

    l3 = parse_business_utterance("Customers keep asking for Ponni rice.")
    assert l3 is not None and l3.intent == "ADD_LOST_SALE"
    assert l3.data["product_name"] == "Ponni rice"

    # Generic product placeholder must trigger clarification instead of saving "a product"
    l4 = parse_business_utterance("Five people asked for a product we don't stock.")
    assert l4 is not None and l4.intent == "ADD_LOST_SALE"
    assert l4.data["customer_count"] == 5
    assert l4.data["product_name"] is None
    assert l4.data["reason"] == "not_stocked"
    assert "product_name" in l4.missing

    # Aaya Kya? off-script phrasings
    d1 = parse_business_utterance("Invoice says ten cartons, but eight arrived.")
    assert d1 is not None and d1.intent == "AUDIT_DELIVERY"
    assert d1.data["items"][0]["expected_quantity"] == 10.0
    assert d1.data["items"][0]["received_quantity"] == 8.0
    assert d1.data["items"][0]["missing_quantity"] == 2.0

    d2 = parse_business_utterance("Two cartons are missing.")
    assert d2 is not None and d2.intent == "AUDIT_DELIVERY"
    assert d2.data["items"][0]["missing_quantity"] == 2.0

    d3 = parse_business_utterance("One sugar bag is damaged.")
    assert d3 is not None and d3.intent == "AUDIT_DELIVERY"
    assert d3.data["items"][0]["damaged_quantity"] == 1.0
    assert d3.data["items"][0]["missing_quantity"] == 0.0

    d4 = parse_business_utterance("Everything arrived except two biscuit boxes.")
    assert d4 is not None and d4.intent == "AUDIT_DELIVERY"
    assert d4.data["items"][0]["missing_quantity"] == 2.0

    # Partial fulfilment update phrasing
    u1 = parse_business_utterance("Mohan delivered one carton today.")
    assert u1 is not None and u1.intent == "UPDATE_PROMISE"
    assert u1.data["party_name"] == "Mohan"
    assert u1.data["fulfilled_quantity_delta"] == 1.0


def test_full_four_part_demo_sequence_and_duplicate_prevention(env_db: str) -> None:
    app = create_app()
    tc = _auth_client(app)

    # Demo 1: Promise Ledger
    v1 = tc.post(
        "/api/voice/interpret",
        json={"text": "Mohan Traders promised two oil cartons in the next delivery."},
    )
    assert v1.status_code == 200
    assert v1.json()["intent"] == "ADD_PROMISE"
    md1 = v1.json()["module_data"]
    assert md1["party_name"] == "Mohan Traders"
    assert md1["quantity"] == 2.0
    assert md1["due_condition"] == "next delivery"

    # Demo 2: Lost Sale Ledger
    v2 = tc.post(
        "/api/voice/interpret",
        json={"text": "Two customers asked for three packets of Aavin butter, but I didn't have any."},
    )
    assert v2.status_code == 200
    assert v2.json()["intent"] == "ADD_LOST_SALE"
    md2 = v2.json()["module_data"]
    assert md2["customer_count"] == 2
    assert md2["requested_quantity"] == 3.0
    s2 = tc.post(
        "/api/lost-sales",
        json={
            "product_name": md2["product_name"],
            "customer_count": md2["customer_count"],
            "requested_quantity": md2["requested_quantity"],
            "unit": md2["unit"],
            "reason": md2["reason"],
            "original_transcript": md2["original_transcript"],
            "client_request_id": "demo-ls-1",
        },
    )
    assert s2.status_code == 201
    ls_list = tc.get("/api/lost-sales?period=30d").json()
    assert ls_list["total_customers"] == 2
    assert ls_list["products"][0]["total_requested_quantity"] == 3.0

    # Demo 3: Aaya Kya? -> Linked Promise Ledger commitment (with duplicate prevention)
    v3 = tc.post(
        "/api/voice/interpret",
        json={"text": "Ten oil cartons were billed, but only eight arrived."},
    )
    assert v3.status_code == 200
    assert v3.json()["intent"] == "AUDIT_DELIVERY"
    items3 = v3.json()["module_data"]["items"]
    assert items3[0]["expected_quantity"] == 10.0
    assert items3[0]["received_quantity"] == 8.0
    assert items3[0]["missing_quantity"] == 2.0

    del_res = tc.post(
        "/api/deliveries",
        json={
            "supplier_name": "Mohan Traders",
            "items": items3,
            "original_transcript": v3.json()["module_data"]["original_transcript"],
            "client_request_id": "demo-del-1",
        },
    )
    assert del_res.status_code == 201
    delivery_id = del_res.json()["delivery"]["id"]

    # Confirm creating linked commitment twice -> still only 1 row in Promise Ledger
    c_link_1 = tc.post(f"/api/deliveries/{delivery_id}/commitments", json={"due_condition": "next delivery"})
    c_link_2 = tc.post(f"/api/deliveries/{delivery_id}/commitments", json={"due_condition": "next delivery"})
    assert c_link_1.status_code == 201
    assert c_link_2.status_code == 201

    promises_after = tc.get("/api/promises?party_name=Mohan%20Traders").json()["commitments"]
    assert len(promises_after) == 1
    linked_cid = promises_after[0]["id"]
    assert promises_after[0]["source_delivery_id"] == delivery_id
    assert promises_after[0]["quantity"] == 2.0

    # Demo 4: Cross-module voice query + partial fulfilment
    q4 = tc.post(
        "/api/voice/interpret",
        json={"text": "What am I still waiting for from Mohan Traders?"},
    )
    assert q4.status_code == 200
    assert q4.json()["intent"] == "QUERY_PROMISES"
    assert len(q4.json()["result"]["commitments"]) == 1

    u4 = tc.post(
        "/api/voice/interpret",
        json={"text": "Mohan delivered one carton today."},
    )
    assert u4.status_code == 200
    assert u4.json()["intent"] == "UPDATE_PROMISE"
    assert u4.json()["module_data"]["fulfilled_quantity_delta"] == 1.0
    assert len(u4.json()["result"]["matches"]) == 1

    f4 = tc.post(
        f"/api/promises/{linked_cid}/fulfil",
        json={"fulfilled_quantity_delta": 1.0, "transcript": "Mohan delivered one carton today."},
    )
    assert f4.status_code == 200
    updated = f4.json()["commitment"]
    assert updated["fulfilled_quantity"] == 1.0
    assert updated["remaining_quantity"] == 1.0
    assert updated["status"] == "partially_fulfilled"
    assert len(updated["events"]) == 2


def test_excess_delivery_overdue_and_relogin_persistence(env_db: str) -> None:
    app = create_app()
    tc1 = _auth_client(app, username="persist_owner", password="PersistPass123")

    # Excess delivery + damaged item math
    d_res = tc1.post(
        "/api/deliveries",
        json={
            "supplier_name": "Lakshmi Wholesale",
            "items": [
                {
                    "product_name": "Rice bags",
                    "expected_quantity": 5,
                    "received_quantity": 7,
                    "damaged_quantity": 1,
                    "unit": "bags",
                }
            ],
        },
    )
    assert d_res.status_code == 201
    it = d_res.json()["delivery"]["items"][0]
    assert it["missing_quantity"] == 0.0
    assert it["excess_quantity"] == 2.0
    assert it["damaged_quantity"] == 1.0

    # Overdue detection when due_date is in the past
    past_date = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%d")
    p_res = tc1.post(
        "/api/promises",
        json={
            "party_name": "Ramesh",
            "party_kind": "customer",
            "commitment_type": "customer_repayment",
            "description": "Repay ₹400",
            "amount": 400,
            "due_date": past_date,
        },
    )
    assert p_res.status_code == 201
    assert p_res.json()["commitment"]["status"] == "overdue"

    # Logout and sign back in via a brand-new TestClient -> records persist
    assert tc1.post("/api/auth/logout").status_code == 200
    tc2 = TestClient(app)
    login_res = tc2.post(
        "/api/auth/login",
        json={"username": "persist_owner", "password": "PersistPass123"},
    )
    assert login_res.status_code == 200
    tc2.headers["X-CSRF-Token"] = login_res.json()["csrf_token"]

    ov = tc2.get("/api/overview").json()
    assert ov["promises"]["overdue_count"] == 1
    assert ov["deliveries"]["discrepancy_count"] == 1
