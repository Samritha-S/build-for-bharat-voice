"""Comprehensive test suite for KHATA Voice ID, Owner Lock, RBAC, and Audit History."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from app.db import get_db, init_db
from app.main import create_app
from app.security import (
    api_rate_limiter,
    login_rate_limiter,
    stepup_rate_limiter,
    utc_iso,
)
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sample_cred(suffix: str = "1") -> str:
    return f"ExamplePass!{suffix}99"


@pytest.fixture()
def owner_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    stepup_rate_limiter.reset()
    db_file = str(tmp_path / "owner_lock.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    monkeypatch.setenv("AUDIT_SIGNING_SECRET", "example-audit-signing-key-placeholder-32bytes")
    monkeypatch.setenv("VOICE_TEMPLATE_KEY", "example-voice-template-key-placeholder-32b")
    init_db(db_file)
    return db_file


def _register_owner(
    app,
    *,
    shop_name: str = "Lakshmi Stores",
    username: str = "lakshmi_owner",
) -> tuple[TestClient, dict]:
    tc = TestClient(app, base_url="http://testserver")
    res = tc.post(
        "/api/auth/register",
        json={
            "shop_name": shop_name,
            "username": username,
            "password": _sample_cred("A"),
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    tc.headers["X-CSRF-Token"] = body["csrf_token"]
    return tc, body


def _login_as(app, *, username: str, cred: str) -> tuple[TestClient, dict]:
    tc = TestClient(app, base_url="http://testserver")
    res = tc.post(
        "/api/auth/login",
        json={"username": username, "password": cred},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    tc.headers["X-CSRF-Token"] = body["csrf_token"]
    return tc, body


def test_voice_id_consent_encryption_attribution_and_deletion(owner_env: str) -> None:
    app = create_app()
    owner, _ = _register_owner(app)

    owner_vec = [0.25 if i < 12 else 0.05 for i in range(24)]
    other_vec = [0.02 if i < 12 else 0.30 for i in range(24)]

    # Must reject enrolment without explicit consent
    bad_consent = owner.post(
        "/api/security/voice-id/enrol",
        json={"samples": [owner_vec, owner_vec, owner_vec], "consent_accepted": False},
    )
    assert bad_consent.status_code == 400
    assert bad_consent.json()["error"]["code"] == "consent_required"

    # Enrol with 3 consistent samples + consent
    ok = owner.post(
        "/api/security/voice-id/enrol",
        json={"samples": [owner_vec, owner_vec, owner_vec], "consent_accepted": True},
    )
    assert ok.status_code == 200
    assert ok.json()["voice_id"]["enrolled"] is True

    # Stored template must be encrypted at rest (no raw feature JSON in SQLite)
    with get_db(owner_env) as conn:
        vp = conn.execute("SELECT encrypted_template, nonce FROM voice_profiles").fetchone()
        assert vp is not None
        assert "centroid" not in str(vp["encrypted_template"])
        assert "0.25" not in str(vp["encrypted_template"])

    # Matching owner vector -> owner_voice_likely
    m1 = owner.post(
        "/api/security/voice-id/match",
        json={"sample": owner_vec, "duration_ms": 1800, "snr_db": 18.0},
    )
    assert m1.status_code == 200
    assert m1.json()["attribution"] == "owner_voice_likely"

    # Different speaker -> different_speaker_detected
    m2 = owner.post(
        "/api/security/voice-id/match",
        json={"sample": other_vec, "duration_ms": 1800, "snr_db": 18.0},
    )
    assert m2.status_code == 200
    assert m2.json()["attribution"] == "different_speaker_detected"

    # Short or noisy utterance -> unable_to_determine (never guesses owner)
    m_short = owner.post(
        "/api/security/voice-id/match",
        json={"sample": owner_vec, "duration_ms": 300, "snr_db": 18.0},
    )
    assert m_short.json()["attribution"] == "unable_to_determine"
    m_noisy = owner.post(
        "/api/security/voice-id/match",
        json={"sample": owner_vec, "duration_ms": 1800, "snr_db": 2.0},
    )
    assert m_noisy.json()["attribution"] == "unable_to_determine"

    # Delete enrolment data -> disabled & returns voice_id_unavailable
    deleted = owner.delete("/api/security/voice-id")
    assert deleted.status_code == 200
    assert deleted.json()["voice_id"]["enrolled"] is False
    m_off = owner.post(
        "/api/security/voice-id/match",
        json={"sample": owner_vec, "duration_ms": 1800, "snr_db": 18.0},
    )
    assert m_off.json()["attribution"] == "voice_id_unavailable"


def test_staff_and_readonly_rbac_and_session_revocation(owner_env: str) -> None:
    app = create_app()
    owner, _ = _register_owner(app)

    s1 = owner.post(
        "/api/security/staff",
        json={"username": "shop_staff_1", "password": _sample_cred("S1"), "role": "staff"},
    )
    assert s1.status_code == 201
    staff_id = s1.json()["account"]["id"]

    r1 = owner.post(
        "/api/security/staff",
        json={"username": "shop_reader_1", "password": _sample_cred("R1"), "role": "readonly"},
    )
    assert r1.status_code == 201

    staff_client, _ = _login_as(app, username="shop_staff_1", cred=_sample_cred("S1"))
    readonly_client, _ = _login_as(app, username="shop_reader_1", cred=_sample_cred("R1"))

    # Read-only account can read, cannot create records
    assert readonly_client.get("/api/customers").status_code == 200
    blocked_ro = readonly_client.post(
        "/api/entries",
        json={"customer_name": "Raju", "type": "credit", "amount": 250},
    )
    assert blocked_ro.status_code == 403
    assert blocked_ro.json()["error"]["code"] == "insufficient_permissions"

    # Staff can record ordinary Khata entry, but cannot void, correct, or manage staff
    e_ok = staff_client.post(
        "/api/entries",
        json={"customer_name": "Raju", "type": "credit", "amount": 250, "source": "voice"},
    )
    assert e_ok.status_code == 201
    entry_id = e_ok.json()["entry"]["id"]

    assert staff_client.post(f"/api/entries/{entry_id}/void").status_code == 403
    assert (
        staff_client.post(
            f"/api/entries/{entry_id}/correct",
            json={"amount": 200, "reason": "Unauthorized edit attempt"},
        ).status_code
        == 403
    )
    assert staff_client.get("/api/security/staff").status_code == 403
    assert staff_client.get("/api/audit/events").status_code == 403

    # Downgrading/disabling staff revokes their active session immediately
    upd = owner.patch(
        f"/api/security/staff/{staff_id}",
        json={"role": "readonly", "is_active": False},
    )
    assert upd.status_code == 200
    revoked_check = staff_client.get("/api/customers")
    assert revoked_check.status_code == 401


def test_traceable_correction_preserves_original_and_blocks_hard_delete(owner_env: str) -> None:
    app = create_app()
    owner, _ = _register_owner(app)

    created = owner.post(
        "/api/entries",
        json={
            "customer_name": "Ramesh",
            "type": "credit",
            "amount": 850,
            "source": "voice",
            "client_request_id": "orig-ramesh-850",
        },
    )
    assert created.status_code == 201
    orig_id = created.json()["entry"]["id"]
    cust_id = created.json()["customer"]["id"]

    # Hard-delete must always be rejected
    assert owner.delete(f"/api/entries/{orig_id}").status_code == 403
    assert owner.delete(f"/api/entries/{orig_id}").json()["error"]["code"] == "history_immutable"

    # Owner corrects ₹850 -> ₹650 with reason
    req_id = "corr-ramesh-650"
    corr = owner.post(
        f"/api/entries/{orig_id}/correct",
        json={
            "amount": 650,
            "reason": "₹200 payment was previously omitted",
            "client_request_id": req_id,
        },
    )
    assert corr.status_code == 201
    body = corr.json()
    assert body["original_entry"]["amount"] == 850
    assert body["original_entry"]["voided_at"] is not None
    assert body["corrected_entry"]["amount"] == 650
    assert body["corrected_entry"]["corrected_from_entry_id"] == orig_id
    assert body["customer"]["balance"] == 650

    # Duplicate correction request with same client_request_id is idempotent
    dup = owner.post(
        f"/api/entries/{orig_id}/correct",
        json={
            "amount": 650,
            "reason": "₹200 payment was previously omitted",
            "client_request_id": req_id,
        },
    )
    assert dup.status_code == 200
    assert dup.json()["created"] is False

    # Full history still exposes original ₹850 row + ₹650 corrected row
    ledger = owner.get(f"/api/customers/{cust_id}").json()
    assert ledger["balance"] == 650
    assert [e["amount"] for e in ledger["entries"]] == [650]
    assert [h["amount"] for h in ledger["history_entries"]] == [850, 650]

    # Audit log contains correction event with previous/new/reason/actor
    events = owner.get("/api/audit/events?module=khata").json()["events"]
    corr_events = [e for e in events if e["action_type"] == "entry_corrected"]
    assert len(corr_events) == 1
    assert corr_events[0]["previous_value"]["amount"] == 850
    assert corr_events[0]["new_value"]["amount"] == 650
    assert corr_events[0]["reason"] == "₹200 payment was previously omitted"
    assert corr_events[0]["actor_username"] == "lakshmi_owner"


def test_owner_lock_pin_passkey_and_session_expiry(owner_env: str) -> None:
    app = create_app()
    owner, _ = _register_owner(app)

    # Configure Owner PIN while unlocked
    pin_res = owner.patch("/api/security/settings", json={"owner_pin": "246810"})
    assert pin_res.status_code == 200
    assert pin_res.json()["security"]["has_owner_pin"] is True

    # Register real ECDSA P-256 Passkey
    priv_key = ec.generate_private_key(ec.SECP256R1())
    spki_bytes = priv_key.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    reg_chal = owner.post("/api/security/passkeys/challenge", json={"purpose": "register"})
    assert reg_chal.status_code == 200
    reg_client_data = json.dumps({
        "type": "webauthn.create",
        "challenge": reg_chal.json()["challenge"],
        "origin": "http://testserver",
    }).encode("utf-8")
    cred_id = _b64url(b"test-passkey-cred-1")
    pk_reg = owner.post(
        "/api/security/passkeys/register",
        json={
            "credential_id": cred_id,
            "client_data_b64": _b64url(reg_client_data),
            "public_key_spki_b64": _b64url(spki_bytes),
            "label": "Test Phone Key",
        },
    )
    assert pk_reg.status_code == 201

    # Create an entry, then Lock Owner Controls
    entry_res = owner.post(
        "/api/entries",
        json={"customer_name": "Kiran", "type": "credit", "amount": 500},
    )
    eid = entry_res.json()["entry"]["id"]
    assert owner.post("/api/security/lock").status_code == 200

    # Sensitive action blocked with owner_step_up_required
    locked_void = owner.post(f"/api/entries/{eid}/void", json={"reason": "test"})
    assert locked_void.status_code == 403
    assert locked_void.json()["error"]["code"] == "owner_step_up_required"

    # Unlock via Passkey assertion (cryptographically signed)
    auth_chal = owner.post("/api/security/passkeys/challenge", json={"purpose": "authenticate"})
    auth_client_data = json.dumps({
        "type": "webauthn.get",
        "challenge": auth_chal.json()["challenge"],
        "origin": "http://testserver",
    }).encode("utf-8")
    rp_hash = hashlib.sha256(b"testserver").digest()
    auth_data = rp_hash + bytes([0x01]) + (1).to_bytes(4, "big")
    signed_payload = auth_data + hashlib.sha256(auth_client_data).digest()
    sig = priv_key.sign(signed_payload, ec.ECDSA(hashes.SHA256()))

    stepup_pk = owner.post(
        "/api/security/step-up",
        json={
            "method": "passkey",
            "credential_id": cred_id,
            "client_data_b64": _b64url(auth_client_data),
            "authenticator_data_b64": _b64url(auth_data),
            "signature_b64": _b64url(sig),
        },
    )
    assert stepup_pk.status_code == 200
    owner.headers["X-CSRF-Token"] = stepup_pk.json()["csrf_token"]

    # Now Lock again and test PIN fallback
    assert owner.post("/api/security/lock").status_code == 200
    bad_pin = owner.post("/api/security/step-up", json={"method": "pin", "secret": "999999"})
    assert bad_pin.status_code == 401
    good_pin = owner.post("/api/security/step-up", json={"method": "pin", "secret": "246810"})
    assert good_pin.status_code == 200
    owner.headers["X-CSRF-Token"] = good_pin.json()["csrf_token"]

    # Expire session in DB right before approval -> 401 session_expired
    with get_db(owner_env) as conn:
        conn.execute("UPDATE sessions SET expires_at = '2020-01-01T00:00:00Z'")
    expired = owner.post(f"/api/entries/{eid}/void", json={"reason": "late"})
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "session_expired"


def test_staff_delivery_discrepancy_approval_cross_shop_and_audit_tamper(owner_env: str) -> None:
    app = create_app()
    owner_a, _ = _register_owner(app, shop_name="Shop Alpha", username="owner_alpha")
    owner_b, _ = _register_owner(app, shop_name="Shop Beta", username="owner_beta")

    # Staff A records delivery discrepancy -> saved as pending_owner_approval
    s_res = owner_a.post(
        "/api/security/staff",
        json={"username": "alpha_staff", "password": _sample_cred("A2"), "role": "staff"},
    )
    assert s_res.status_code == 201
    staff_a, _ = _login_as(app, username="alpha_staff", cred=_sample_cred("A2"))

    deliv = staff_a.post(
        "/api/deliveries",
        json={
            "supplier_name": "Mohan Traders",
            "items": [{"product_name": "Oil cartons", "expected_quantity": 10, "received_quantity": 8}],
        },
    )
    assert deliv.status_code == 201
    did = deliv.json()["delivery"]["id"]
    assert deliv.json()["delivery"]["approval_status"] == "pending_owner_approval"
    assert owner_a.delete(f"/api/deliveries/{did}").status_code == 403

    # Cross-shop isolation: Owner B cannot read approvals or approve Shop A's delivery
    assert owner_b.get("/api/security/approvals").json()["approvals"] == []
    assert owner_b.post(f"/api/deliveries/{did}/approve").status_code == 404
    assert owner_b.post(f"/api/security/approvals/deliveries/{did}", json={"decision": "approve"}).status_code == 404

    # Owner A creates checkpoint & verifies intact hash chain
    ckpt = owner_a.post("/api/audit/checkpoints")
    assert ckpt.status_code == 201 or ckpt.status_code == 200
    verify_ok = owner_a.get("/api/audit/verify").json()
    assert verify_ok["valid"] is True
    assert verify_ok["chain_valid"] is True
    assert verify_ok["checkpoint_valid"] is True

    # SQLite triggers block UPDATE and DELETE on audit_events
    with get_db(owner_env) as conn:
        with pytest.raises(Exception, match="audit_events is append-only"):
            conn.execute("UPDATE audit_events SET reason = 'forged'")
        with pytest.raises(Exception, match="audit_events is append-only"):
            conn.execute("DELETE FROM audit_events")

        # Tampering with checkpoint signature must be detected by verify_audit_chain
        conn.execute("UPDATE audit_checkpoints SET signature = 'forged_sig'")

    verify_tampered = owner_a.get("/api/audit/verify").json()
    assert verify_tampered["valid"] is False
    assert verify_tampered["checkpoint_valid"] is False

    # Owner A approves the pending discrepancy after re-enabling clean flow
    app_res = owner_a.post(f"/api/deliveries/{did}/approve", json={"notes": "Verified invoice"})
    assert app_res.status_code == 200
    assert app_res.json()["delivery"]["approval_status"] == "confirmed"
