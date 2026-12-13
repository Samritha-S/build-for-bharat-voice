"""End-to-end tests for Promise Ledger, Lost Sale Ledger, Aaya Kya?, and their integration."""

import pytest
from app.db import init_db
from app.main import create_app
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app.security import api_rate_limiter, login_rate_limiter

    login_rate_limiter.reset()
    api_rate_limiter.reset()
    db_file = tmp_path / "test_pillars.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    monkeypatch.setenv("APP_ENV", "development")
    init_db(str(db_file))
    app = create_app()
    with TestClient(app) as c:
        reg = c.post(
            "/api/auth/register",
            json={
                "shop_name": "Pillars Kirana",
                "username": "pillars_owner",
                "password": "TestPassword123",
            },
        )
        assert reg.status_code == 201
        c.headers["X-CSRF-Token"] = reg.json()["csrf_token"]
        yield c


def test_promise_ledger_voice_and_partial_fulfilment(client):
    # Scenario 1: Voice interpret creates structured preview without mutating DB
    res = client.post(
        "/api/voice/interpret",
        json={
            "text": "Mohan Traders promised to replace two damaged oil bottles in the next delivery",
            "language": "en-IN",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "ADD_PROMISE"
    md = body["module_data"]
    assert md["party_name"] == "Mohan Traders"
    assert md["quantity"] == 2
    assert md["due_condition"] == "next delivery"
    assert md["commitment_type"] == "damaged_replacement"

    # Confirm and save via POST /api/promises (idempotent)
    create_payload = {
        "party_name": md["party_name"],
        "party_kind": "supplier",
        "commitment_type": md["commitment_type"],
        "description": md["description"],
        "item_name": md["item_name"],
        "quantity": md["quantity"],
        "unit": md["unit"],
        "due_condition": md["due_condition"],
        "original_transcript": md["original_transcript"],
        "client_request_id": "req-promise-1",
    }
    r1 = client.post("/api/promises", json=create_payload)
    assert r1.status_code == 201
    r2 = client.post("/api/promises", json=create_payload)
    assert r2.status_code == 200  # idempotent
    cid = r1.json()["commitment"]["id"]

    # Partial fulfilment via voice update
    upd_voice = client.post(
        "/api/voice/interpret",
        json={"text": "Mohan brought one of the two bottles", "language": "en-IN"},
    )
    assert upd_voice.status_code == 200
    ubody = upd_voice.json()
    assert ubody["intent"] == "UPDATE_PROMISE"
    assert ubody["module_data"]["fulfilled_quantity_delta"] == 1
    assert len(ubody["result"]["matches"]) == 1

    # Apply partial fulfilment
    f1 = client.post(
        f"/api/promises/{cid}/fulfil",
        json={"fulfilled_quantity_delta": 1, "note": "Brought 1 bottle"},
    )
    assert f1.status_code == 200
    c_after_1 = f1.json()["commitment"]
    assert c_after_1["status"] == "partially_fulfilled"
    assert c_after_1["remaining_quantity"] == 1

    # Complete fulfilment
    f2 = client.post(
        f"/api/promises/{cid}/fulfil",
        json={"fulfilled_quantity_delta": 1, "note": "Brought 2nd bottle"},
    )
    assert f2.status_code == 200
    c_after_2 = f2.json()["commitment"]
    assert c_after_2["status"] == "fulfilled"
    assert c_after_2["remaining_quantity"] == 0
    assert len(c_after_2["events"]) == 3


def test_promise_ambiguous_update_returns_multiple_matches(client):
    client.post(
        "/api/promises",
        json={
            "party_name": "Mohan Traders",
            "description": "Replace 2 oil bottles",
            "item_name": "oil bottles",
            "quantity": 2,
        },
    )
    client.post(
        "/api/promises",
        json={
            "party_name": "Mohan Traders",
            "description": "Deliver 5 biscuit packets",
            "item_name": "biscuit packets",
            "quantity": 5,
        },
    )
    res = client.post(
        "/api/voice/interpret",
        json={"text": "Mohan fulfilled the replacement", "language": "en-IN"},
    )
    assert res.status_code == 200
    matches = res.json()["result"]["matches"]
    assert len(matches) == 2


def test_lost_sale_ledger_customer_count_vs_quantity_and_aggregation(client):
    # Distinguish customer_count (2) from requested_quantity (3)
    res = client.post(
        "/api/voice/interpret",
        json={
            "text": "Two customers asked for three packets of Aavin butter, but I didn't have any",
            "language": "en-IN",
        },
    )
    assert res.status_code == 200
    md = res.json()["module_data"]
    assert res.json()["intent"] == "ADD_LOST_SALE"
    assert md["customer_count"] == 2
    assert md["requested_quantity"] == 3
    assert md["unit"] == "packets"
    assert "aavin butter" in md["product_name"].lower()
    assert md["reason"] == "out_of_stock"

    # Save twice to trigger insight (>= 3 customers)
    s1 = client.post(
        "/api/lost-sales",
        json={
            "product_name": "Aavin butter",
            "customer_count": 2,
            "requested_quantity": 3,
            "unit": "packets",
            "reason": "out_of_stock",
            "client_request_id": "ls-1",
        },
    )
    assert s1.status_code == 201
    ev_id = s1.json()["event"]["id"]

    client.post(
        "/api/lost-sales",
        json={
            "product_name": "Aavin butter",
            "customer_count": 2,
            "reason": "out_of_stock",
            "client_request_id": "ls-2",
        },
    )

    intel = client.get("/api/lost-sales?period=30d").json()
    assert intel["total_customers"] == 4
    assert len(intel["products"]) == 1
    assert intel["products"][0]["requests"] == 2
    assert len(intel["insights"]) == 1

    # Correct reason
    patched = client.patch(
        f"/api/lost-sales/{ev_id}/reason",
        json={"reason": "not_stocked"},
    )
    assert patched.status_code == 200
    assert patched.json()["event"]["reason"] == "not_stocked"


def test_aaya_kya_deterministic_discrepancy_and_promise_integration(client):
    # Scenario 3: Multi-item delivery audit
    res = client.post(
        "/api/voice/interpret",
        json={
            "text": (
                "From Mohan Traders: Ten oil cartons were billed, but only eight arrived. "
                "Five sugar bags arrived, one is damaged. "
                "Only eighteen biscuit boxes came instead of twenty."
            ),
            "language": "en-IN",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["intent"] == "AUDIT_DELIVERY"
    md = body["module_data"]
    assert md["supplier_name"] == "Mohan Traders"
    items = md["items"]
    assert len(items) == 3

    oil, sugar, biscuit = items
    assert oil["expected_quantity"] == 10
    assert oil["received_quantity"] == 8
    assert oil["missing_quantity"] == 2
    assert oil["damaged_quantity"] == 0

    assert sugar["expected_quantity"] == 5
    assert sugar["received_quantity"] == 5
    assert sugar["missing_quantity"] == 0
    assert sugar["damaged_quantity"] == 1

    assert biscuit["expected_quantity"] == 20
    assert biscuit["received_quantity"] == 18
    assert biscuit["missing_quantity"] == 2

    # Save delivery audit
    saved = client.post(
        "/api/deliveries",
        json={
            "supplier_name": md["supplier_name"],
            "items": items,
            "original_transcript": md["original_transcript"],
            "client_request_id": "del-1",
        },
    )
    assert saved.status_code == 201
    delivery = saved.json()["delivery"]
    assert delivery["has_discrepancy"] is True
    did = delivery["id"]

    # Scenario 4: Create commitments from delivery discrepancy
    comm_res = client.post(
        f"/api/deliveries/{did}/commitments",
        json={"due_condition": "next delivery"},
    )
    assert comm_res.status_code == 201
    assert comm_res.json()["count"] == 3  # 2 missing + 1 damaged

    # Cross-module voice query retrieves newly created commitments
    q_res = client.post(
        "/api/voice/interpret",
        json={"text": "What am I still waiting for from Mohan Traders?", "language": "en-IN"},
    )
    assert q_res.status_code == 200
    q_body = q_res.json()
    assert q_body["intent"] == "QUERY_PROMISES"
    assert len(q_body["result"]["commitments"]) == 3


def test_demo_seed_and_overview(client):
    seed = client.post("/api/demo/seed?reset=true")
    assert seed.status_code == 200
    sdata = seed.json()
    assert sdata["seeded"] is True
    assert sdata["customers"] == 5
    assert sdata["promises"] == 3
    assert sdata["lost_sales"] == 3
    assert sdata["deliveries"] == 1

    ov = client.get("/api/overview")
    assert ov.status_code == 200
    odata = ov.json()
    assert odata["promises"]["open_count"] >= 3
    assert odata["lost_sales"]["week_requests"] >= 1
    assert odata["deliveries"]["discrepancy_count"] >= 1
    assert len(odata["attention"]) >= 1
