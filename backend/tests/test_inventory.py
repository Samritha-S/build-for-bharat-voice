"""Comprehensive unit & integration tests for KHATA Voice-First Inventory."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.db import init_db
from app.main import create_app
from app.security import api_rate_limiter, login_rate_limiter
from fastapi.testclient import TestClient


@pytest.fixture()
def inv_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    db_file = str(tmp_path / "inventory.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    init_db(db_file)
    app = create_app()
    tc = TestClient(app, base_url="http://testserver")
    res = tc.post(
        "/api/auth/register",
        json={
            "shop_name": "Lakshmi Kirana",
            "username": "lakshmi_owner",
            "password": "ExamplePass!Inv99",
        },
    )
    assert res.status_code == 201
    tc.headers["X-CSRF-Token"] = res.json()["csrf_token"]
    return tc


def test_voice_create_receive_sell_query_and_idempotency(inv_client: TestClient) -> None:
    tc = inv_client

    # 1. Voice-based item creation -> Parchi preview only (no persistence yet!)
    interp_create = tc.post(
        "/api/voice/interpret",
        json={
            "text": "We sell Aashirvaad atta, 5 kilo packets. There are 12 packets currently.",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert interp_create.status_code == 200
    body_c = interp_create.json()
    assert body_c["intent"] == "INVENTORY_CREATE"
    mod = body_c["module_data"]
    assert mod["product_name"] == "Atta"
    assert mod["brand"] == "Aashirvaad"
    assert mod["package_size"] == "5 kg"
    assert mod["base_unit"] == "packet"
    assert mod["initial_quantity"] == 12
    assert "Aashirvaad Atta, 5 kg packets, 12 packets in stock. Should I save this?" == mod["parchi_summary"]

    # Nothing persisted before Parchi confirmation
    assert tc.get("/api/inventory").json()["items"] == []

    # 2. Confirm initial stock via POST /api/inventory/items
    saved_item = tc.post(
        "/api/inventory/items",
        json={
            "product_name": mod["product_name"],
            "brand": mod["brand"],
            "variant": mod["variant"],
            "package_size": mod["package_size"],
            "base_unit": mod["base_unit"],
            "initial_quantity": mod["initial_quantity"],
            "original_transcript": mod["original_transcript"],
            "client_request_id": "inv-create-1",
            "source": "voice",
        },
    )
    assert saved_item.status_code == 201
    item = saved_item.json()["item"]
    item_id = item["id"]
    assert item["current_quantity"] == 12.0
    assert item["movements"][0]["movement_type"] == "initial_stock"

    # 3. Receive additional stock via voice -> confirm
    interp_rec = tc.post(
        "/api/voice/interpret",
        json={
            "text": "We received 10 more packets of Aashirvaad atta.",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert interp_rec.status_code == 200
    rec_data = interp_rec.json()["module_data"]
    assert interp_rec.json()["intent"] == "INVENTORY_RECEIVE"
    assert rec_data["item_id"] == item_id
    assert rec_data["converted_quantity"] == 10.0

    # Duplicate movement prevention via client_request_id
    mov1 = tc.post(
        "/api/inventory/movements",
        json={
            "item_id": item_id,
            "movement_type": "stock_received",
            "quantity": 10,
            "unit": "packet",
            "client_request_id": "mov-rec-1",
            "source": "voice",
        },
    )
    assert mov1.status_code == 201
    assert mov1.json()["item"]["current_quantity"] == 22.0

    mov1_dup = tc.post(
        "/api/inventory/movements",
        json={
            "item_id": item_id,
            "movement_type": "stock_received",
            "quantity": 10,
            "unit": "packet",
            "client_request_id": "mov-rec-1",
            "source": "voice",
        },
    )
    assert mov1_dup.status_code == 200
    assert mov1_dup.json()["created"] is False
    assert mov1_dup.json()["item"]["current_quantity"] == 22.0

    # 4. Record a sale via voice -> confirm
    interp_sell = tc.post(
        "/api/voice/interpret",
        json={
            "text": "Five packets of atta were sold.",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert interp_sell.status_code == 200
    assert interp_sell.json()["intent"] == "INVENTORY_SELL"
    assert interp_sell.json()["module_data"]["item_id"] == item_id
    assert interp_sell.json()["module_data"]["quantity"] == 5.0

    mov_sell = tc.post(
        "/api/inventory/movements",
        json={
            "item_id": item_id,
            "movement_type": "stock_sold",
            "quantity": 5,
            "unit": "packet",
            "client_request_id": "mov-sell-1",
            "source": "voice",
        },
    )
    assert mov_sell.status_code == 201
    assert mov_sell.json()["item"]["current_quantity"] == 17.0

    # 5. Query current stock via voice
    interp_q = tc.post(
        "/api/voice/interpret",
        json={
            "text": "How many packets of atta are left?",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert interp_q.status_code == 200
    q_body = interp_q.json()
    assert q_body["intent"] == "INVENTORY_QUERY"
    assert q_body["result"]["status"] == "exact"
    assert q_body["result"]["item"]["current_quantity"] == 17.0

    # Original Khata financial ledger remains completely untouched
    assert tc.get("/api/customers").json()["customers"] == []


def test_unit_conversion_and_ambiguous_product_unit_handling(inv_client: TestClient) -> None:
    tc = inv_client

    # Create Oil with base_unit="packet", no conversion yet
    oil = tc.post(
        "/api/inventory/items",
        json={"product_name": "Oil", "brand": "Fortune", "base_unit": "packet", "initial_quantity": 2},
    ).json()["item"]

    # Unknown unit conversion ("box") must request conversion_factor instead of guessing
    unk_conv = tc.post(
        "/api/voice/interpret",
        json={"text": "We received 2 boxes of oil.", "language": "en-IN", "expecting": "command"},
    )
    assert unk_conv.status_code == 200
    assert unk_conv.json()["intent"] == "INVENTORY_RECEIVE"
    assert "conversion_factor" in unk_conv.json()["missing"]
    assert unk_conv.json()["module_data"]["needs_conversion"] is True

    # Spoken conversion: "We received one carton of oil containing 12 packets."
    conv_res = tc.post(
        "/api/voice/interpret",
        json={
            "text": "We received one carton of oil containing 12 packets.",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert conv_res.status_code == 200
    c_data = conv_res.json()["module_data"]
    assert c_data["item_id"] == oil["id"]
    assert c_data["conversion_factor"] == 12.0
    assert c_data["converted_quantity"] == 12.0

    mov_carton = tc.post(
        "/api/inventory/movements",
        json={
            "item_id": oil["id"],
            "movement_type": "stock_received",
            "quantity": 1,
            "unit": "carton",
            "conversion_factor": 12,
            "client_request_id": "oil-carton-1",
        },
    )
    assert mov_carton.status_code == 201
    assert mov_carton.json()["item"]["current_quantity"] == 14.0
    assert mov_carton.json()["item"]["purchase_unit"] == "carton"
    assert mov_carton.json()["item"]["conversion_factor"] == 12.0

    # Ambiguous product: two Atta brands
    tc.post("/api/inventory/items", json={"product_name": "Atta", "brand": "Aashirvaad", "base_unit": "packet", "initial_quantity": 10})
    tc.post("/api/inventory/items", json={"product_name": "Atta", "brand": "Pillsbury", "base_unit": "packet", "initial_quantity": 8})

    ambig = tc.post(
        "/api/voice/interpret",
        json={"text": "Five packets of atta were sold.", "language": "en-IN", "expecting": "command"},
    )
    assert ambig.status_code == 200
    assert ambig.json()["intent"] == "INVENTORY_SELL"
    assert "item_disambiguation" in ambig.json()["missing"]
    assert len(ambig.json()["module_data"]["candidates"]) == 2


def test_cross_module_delivery_promise_lost_sales_and_low_stock(inv_client: TestClient) -> None:
    tc = inv_client

    oil = tc.post(
        "/api/inventory/items",
        json={"product_name": "Sunpure Oil", "base_unit": "packet", "initial_quantity": 3, "low_stock_threshold": 5},
    ).json()["item"]

    # 1. Promise Ledger: link supplier delivery promise -> must NOT increase available stock
    prom = tc.post(
        "/api/promises",
        json={
            "party_name": "Mohan Traders",
            "party_kind": "supplier",
            "commitment_type": "product_delivery",
            "description": "10 packets Sunpure Oil tomorrow",
            "item_name": "Sunpure Oil",
            "quantity": 10,
            "unit": "packet",
        },
    )
    assert prom.status_code == 201

    # 2. Lost Sale Ledger: record unmet demand -> provides restock suggestion without altering stock
    ls = tc.post(
        "/api/lost-sales",
        json={"product_name": "Sunpure Oil", "customer_count": 4, "reason": "out_of_stock"},
    )
    assert ls.status_code == 201

    inv_mid = tc.get("/api/inventory").json()
    oil_mid = next(x for x in inv_mid["items"] if x["id"] == oil["id"])
    assert oil_mid["current_quantity"] == 3.0  # Promised incoming NOT added!
    assert oil_mid["is_low_stock"] is True
    assert oil_mid["expected_incoming"]["quantity"] == 10.0
    assert oil_mid["restock_suggestion"]["missed_customers_30d"] == 4

    # Voice low-stock query
    low_q = tc.post(
        "/api/voice/interpret",
        json={"text": "Show me items running low.", "language": "en-IN", "expecting": "command"},
    )
    assert low_q.status_code == 200
    assert low_q.json()["intent"] == "INVENTORY_LOW_STOCK"
    assert any(x["id"] == oil["id"] for x in low_q.json()["result"]["items"])

    # 3. Aaya Kya? delivery: 10 expected, 9 received, 2 damaged -> 7 accepted added, 2 damaged & 1 missing delta=0
    deliv = tc.post(
        "/api/deliveries",
        json={
            "supplier_name": "Mohan Traders",
            "items": [
                {
                    "product_name": "Sunpure Oil",
                    "expected_quantity": 10,
                    "received_quantity": 9,
                    "damaged_quantity": 2,
                    "unit": "packet",
                }
            ],
            "client_request_id": "deliv-inv-1",
        },
    )
    assert deliv.status_code == 201

    # Duplicate delivery retry must not double-count inventory
    deliv_dup = tc.post(
        "/api/deliveries",
        json={
            "supplier_name": "Mohan Traders",
            "items": [
                {
                    "product_name": "Sunpure Oil",
                    "expected_quantity": 10,
                    "received_quantity": 9,
                    "damaged_quantity": 2,
                    "unit": "packet",
                }
            ],
            "client_request_id": "deliv-inv-1",
        },
    )
    assert deliv_dup.status_code == 200

    oil_after = tc.get(f"/api/inventory/{oil['id']}").json()["item"]
    assert oil_after["current_quantity"] == 10.0  # 3 + (9 - 2) = 10
    mov_types = {m["movement_type"]: m["quantity_delta"] for m in oil_after["movements"]}
    assert mov_types["stock_received"] == 7.0
    assert mov_types["damaged_goods"] == 0.0
    assert mov_types["missing_goods"] == 0.0
    assert tc.get("/api/customers").json()["customers"] == []


def test_hindi_and_codemixed_inventory_voice_commands(inv_client: TestClient) -> None:
    tc = inv_client

    # Hindi create
    hi_c = tc.post(
        "/api/voice/interpret",
        json={
            "text": "हम आशीर्वाद आटा 5 किलो पैकेट बेचते हैं, अभी 12 पैकेट हैं",
            "language": "hi-IN",
            "expecting": "command",
        },
    )
    assert hi_c.status_code == 200
    assert hi_c.json()["intent"] == "INVENTORY_CREATE"
    assert hi_c.json()["module_data"]["initial_quantity"] == 12.0
    assert hi_c.json()["module_data"]["package_size"] == "5 kg"

    created = tc.post(
        "/api/inventory/items",
        json={
            "product_name": "आटा",
            "brand": "आशीर्वाद",
            "variant": "5 kg",
            "base_unit": "packet",
            "initial_quantity": 12,
        },
    ).json()["item"]

    # Hindi receive
    hi_r = tc.post(
        "/api/voice/interpret",
        json={"text": "आशीर्वाद आटा के 10 पैकेट आए", "language": "hi-IN", "expecting": "command"},
    )
    assert hi_r.status_code == 200
    assert hi_r.json()["intent"] == "INVENTORY_RECEIVE"
    assert hi_r.json()["module_data"]["item_id"] == created["id"]
    assert hi_r.json()["module_data"]["quantity"] == 10.0

    # Code-mixed sell
    cm_s = tc.post(
        "/api/voice/interpret",
        json={"text": "आटा के 5 packet बिके", "language": "hi-IN", "expecting": "command"},
    )
    assert cm_s.status_code == 200
    assert cm_s.json()["intent"] == "INVENTORY_SELL"
    assert cm_s.json()["module_data"]["item_id"] == created["id"]
    assert cm_s.json()["module_data"]["quantity"] == 5.0

    # Hindi stock & low-stock queries
    hi_q = tc.post(
        "/api/voice/interpret",
        json={"text": "आटा के कितने पैकेट बचे हैं?", "language": "hi-IN", "expecting": "command"},
    )
    assert hi_q.status_code == 200
    assert hi_q.json()["intent"] == "INVENTORY_QUERY"
    assert hi_q.json()["result"]["item"]["id"] == created["id"]

    hi_low = tc.post(
        "/api/voice/interpret",
        json={"text": "कौन सा सामान कम है?", "language": "hi-IN", "expecting": "command"},
    )
    assert hi_low.status_code == 200
    assert hi_low.json()["intent"] == "INVENTORY_LOW_STOCK"


def test_four_critical_voice_interactions_routing(inv_client: TestClient) -> None:
    tc = inv_client

    # Before items exist, receiving without an item name returns item_status="none" (never literal "packets")
    r_empty = tc.post(
        "/api/voice/interpret",
        json={"text": "We received 10 more packets.", "language": "en-IN", "expecting": "command"},
    )
    assert r_empty.status_code == 200
    assert r_empty.json()["intent"] == "INVENTORY_RECEIVE"
    assert r_empty.json()["module_data"]["item_status"] == "none"

    # Seed one inventory item + one open supplier commitment
    created = tc.post(
        "/api/inventory/items",
        json={
            "product_name": "Atta",
            "brand": "Aashirvaad",
            "variant": "5 kg",
            "base_unit": "packet",
            "initial_quantity": 12,
        },
    ).json()["item"]
    tc.post(
        "/api/promises",
        json={
            "party_name": "Gupta Distributors",
            "party_kind": "supplier",
            "commitment_type": "product_delivery",
            "description": "Atta 5kg",
            "item_name": "Atta",
            "quantity": 10,
            "unit": "packet",
        },
    )

    # 1. "How much atta is in stock?" -> INVENTORY_QUERY
    q_stock = tc.post(
        "/api/voice/interpret",
        json={"text": "How much atta is in stock?", "language": "en-IN", "expecting": "command"},
    )
    assert q_stock.status_code == 200
    assert q_stock.json()["intent"] == "INVENTORY_QUERY"
    assert q_stock.json()["result"]["item"]["id"] == created["id"]

    # 2. "We received 10 more packets." -> INVENTORY_RECEIVE prompts item disambiguation
    r_ambig = tc.post(
        "/api/voice/interpret",
        json={"text": "We received 10 more packets.", "language": "en-IN", "expecting": "command"},
    )
    assert r_ambig.status_code == 200
    assert r_ambig.json()["intent"] == "INVENTORY_RECEIVE"
    assert r_ambig.json()["module_data"]["item_status"] == "ambiguous"
    assert len(r_ambig.json()["module_data"]["candidates"]) == 1

    # 3. "Ramesh owes 200 rupees." -> ADD_CREDIT (Khata)
    r_credit = tc.post(
        "/api/voice/interpret",
        json={"text": "Ramesh owes 200 rupees.", "language": "en-IN", "expecting": "command"},
    )
    assert r_credit.status_code == 200
    assert r_credit.json()["intent"] == "ADD_CREDIT"
    assert r_credit.json()["slots"]["amount"] == 200
    assert r_credit.json()["slots"]["name"] == "Ramesh"

    # 4. "What deliveries are pending?" -> QUERY_PROMISES (open supplier deliveries)
    q_deliv = tc.post(
        "/api/voice/interpret",
        json={"text": "What deliveries are pending?", "language": "en-IN", "expecting": "command"},
    )
    assert q_deliv.status_code == 200
    assert q_deliv.json()["intent"] == "QUERY_PROMISES"
    assert len(q_deliv.json()["result"]["commitments"]) >= 1
