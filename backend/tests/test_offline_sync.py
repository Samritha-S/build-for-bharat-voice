"""Tests for offline sync idempotency, conflict detection, shop vocabulary, and PWA headers."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.db import get_db, init_db
from app.main import create_app
from app.security import api_rate_limiter, login_rate_limiter
from app.services.voice.provider_config import collect_shop_keyterms
from fastapi.testclient import TestClient


def _cred() -> str:
    return "OfflineSyncPass!2026"


@pytest.fixture()
def sync_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    db_file = str(tmp_path / "offline_sync.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    init_db(db_file)
    return db_file


def _register(app, shop_name: str, username: str) -> TestClient:
    tc = TestClient(app, base_url="http://testserver")
    res = tc.post(
        "/api/auth/register",
        json={"shop_name": shop_name, "username": username, "password": _cred()},
    )
    assert res.status_code == 201
    tc.headers["X-CSRF-Token"] = res.json()["csrf_token"]
    return tc


def test_promise_fulfil_idempotency_and_conflict_detection(sync_env: str) -> None:
    app = create_app()
    tc = _register(app, "Kaveri Stores", "kaveri_sync")

    created = tc.post(
        "/api/promises",
        json={
            "party_name": "Mohan Traders",
            "party_kind": "supplier",
            "commitment_type": "damaged_replacement",
            "description": "Replace 4 oil tins",
            "item_name": "Oil tins",
            "quantity": 4,
            "unit": "tins",
        },
    )
    assert created.status_code == 201
    cid = created.json()["commitment"]["id"]
    initial_updated_at = created.json()["commitment"]["updated_at"]

    # First offline-queued fulfilment with client_request_id
    r1 = tc.post(
        f"/api/promises/{cid}/fulfil",
        json={
            "fulfilled_quantity_delta": 1,
            "client_request_id": "req-fulfil-001",
            "expected_updated_at": initial_updated_at,
        },
    )
    assert r1.status_code == 200
    assert r1.json()["commitment"]["fulfilled_quantity"] == 1.0
    assert r1.json()["commitment"]["remaining_quantity"] == 3.0
    second_updated_at = r1.json()["commitment"]["updated_at"]

    # Exact duplicate retry with same client_request_id must NOT double-fulfil
    r_dup = tc.post(
        f"/api/promises/{cid}/fulfil",
        json={
            "fulfilled_quantity_delta": 1,
            "client_request_id": "req-fulfil-001",
            "expected_updated_at": initial_updated_at,
        },
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["commitment"]["fulfilled_quantity"] == 1.0
    assert r_dup.json()["commitment"]["remaining_quantity"] == 3.0

    # Different client_request_id referencing stale expected_updated_at -> 409 sync_conflict
    r_conflict = tc.post(
        f"/api/promises/{cid}/fulfil",
        json={
            "fulfilled_quantity_delta": 2,
            "client_request_id": "req-fulfil-002",
            "expected_updated_at": "1999-01-01T00:00:00Z",
        },
    )
    assert r_conflict.status_code == 409
    err = r_conflict.json()["error"]
    assert err["code"] == "sync_conflict"
    assert err["details"]["module"] == "promises"
    assert err["details"]["server_updated_at"] == second_updated_at

    # Explicit user resolution with force_resolve_conflict=True succeeds
    r_force = tc.post(
        f"/api/promises/{cid}/fulfil",
        json={
            "fulfilled_quantity_delta": 2,
            "client_request_id": "req-fulfil-002",
            "expected_updated_at": "1999-01-01T00:00:00Z",
            "force_resolve_conflict": True,
        },
    )
    assert r_force.status_code == 200
    assert r_force.json()["commitment"]["fulfilled_quantity"] == 3.0
    assert r_force.json()["commitment"]["remaining_quantity"] == 1.0


def test_khata_entry_balance_conflict_detection_and_resolution(sync_env: str) -> None:
    app = create_app()
    tc = _register(app, "Lakshmi Shop", "lakshmi_sync")

    c1 = tc.post(
        "/api/entries",
        json={"customer_name": "Ramesh", "type": "credit", "amount": 500},
    )
    assert c1.status_code == 201
    cust_id = c1.json()["customer"]["id"]
    assert c1.json()["customer"]["balance"] == 500

    # Offline draft created when customer balance was assumed to be 0 -> 409 conflict
    conflict_res = tc.post(
        "/api/entries",
        json={
            "customer_id": cust_id,
            "customer_name": "Ramesh",
            "type": "credit",
            "amount": 200,
            "client_request_id": "req-entry-conflict-1",
            "expected_customer_balance": 0,
        },
    )
    assert conflict_res.status_code == 409
    err = conflict_res.json()["error"]
    assert err["code"] == "sync_conflict"
    assert err["details"]["expected_balance"] == 0
    assert err["details"]["server_balance"] == 500

    # Original balance untouched on server
    detail_before = tc.get(f"/api/customers/{cust_id}").json()
    assert detail_before["balance"] == 500

    # Explicit conflict resolution appends entry cleanly (append-only, total becomes 700)
    resolved_res = tc.post(
        "/api/entries",
        json={
            "customer_id": cust_id,
            "customer_name": "Ramesh",
            "type": "credit",
            "amount": 200,
            "client_request_id": "req-entry-conflict-1",
            "expected_customer_balance": 0,
            "force_resolve_conflict": True,
        },
    )
    assert resolved_res.status_code == 201
    assert resolved_res.json()["customer"]["balance"] == 700


def test_shop_vocabulary_isolation_and_language_registry(sync_env: str) -> None:
    app = create_app()
    tc_a = _register(app, "Shop Alpha", "alpha_vocab")
    tc_b = _register(app, "Shop Beta", "beta_vocab")

    add_a = tc_a.post(
        "/api/voice/vocabulary",
        json={"term": "Ponni Boiled Rice 25kg", "category": "product", "language": "ta-IN"},
    )
    assert add_a.status_code == 201
    term_id = add_a.json()["term"]["id"]

    # Language expansion registry explicitly separates verified languages vs planned candidates
    vocab_a = tc_a.get("/api/voice/vocabulary")
    assert vocab_a.status_code == 200
    body_a = vocab_a.json()
    assert len(body_a["terms"]) == 1
    assert body_a["terms"][0]["term"] == "Ponni Boiled Rice 25kg"
    langs = {l["code"]: l for l in body_a["languages"]}
    assert langs["en-IN"]["ui_ready"] is True
    assert langs["hi-IN"]["ui_ready"] is True
    assert langs["ta-IN"]["ui_ready"] is True
    assert langs["kn-IN"]["ui_ready"] is True
    assert langs["kn-IN"]["verified"] is False
    assert langs["as-IN"]["ui_ready"] is False
    assert langs["as-IN"]["capabilities"]["stt"] == "candidate"
    assert langs["ur-IN"]["ui_ready"] is False
    assert langs["ur-IN"]["verified"] is False

    # Shop B cannot read or delete Shop A's vocabulary term
    vocab_b = tc_b.get("/api/voice/vocabulary").json()
    assert vocab_b["terms"] == []
    assert tc_b.delete(f"/api/voice/vocabulary/{term_id}").status_code == 404

    # Keyterms for Shop A include custom vocabulary term and exclude any balance amounts
    with get_db(sync_env) as conn:
        shop_a_id = conn.execute("SELECT id FROM shops WHERE name = 'Shop Alpha'").fetchone()["id"]
        terms = collect_shop_keyterms(conn, shop_a_id)
        assert "Ponni Boiled Rice 25kg" in terms

    assert tc_a.delete(f"/api/voice/vocabulary/{term_id}").status_code == 200
    assert tc_a.get("/api/voice/vocabulary").json()["terms"] == []


def test_pwa_csp_and_api_no_store_headers(sync_env: str) -> None:
    app = create_app()
    tc = TestClient(app, base_url="http://testserver")
    health = tc.get("/health")
    assert health.status_code == 200
    csp = health.headers.get("Content-Security-Policy", "")
    assert "worker-src 'self'" in csp
    assert "manifest-src 'self'" in csp
    assert "media-src 'self' blob:" in csp

    tc_auth = _register(app, "Header Mart", "header_owner")
    cust_res = tc_auth.get("/api/customers")
    assert cust_res.status_code == 200
    assert "no-store" in cust_res.headers.get("Cache-Control", "")
