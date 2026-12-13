"""Owner Lock service: RBAC, step-up authentication (Password, PIN, Passkey), staff & approvals."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.config import get_owner_step_up_ttl_seconds, get_session_ttl_seconds
from app.errors import AppError
from app.security import (
    AuthContext,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    is_owner_role,
    session_expires_iso,
    utc_iso,
    utc_now_dt,
    validate_password_strength,
    validate_pin_format,
    validate_username,
    verify_password,
)
from app.services.audit import (
    add_security_notification,
    append_audit_event,
    count_unread_notifications,
)


def _b64url_decode(data: str) -> bytes:
    cleaned = data.strip()
    padding = "=" * ((4 - len(cleaned) % 4) % 4)
    return base64.urlsafe_b64decode(cleaned + padding)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _parse_utc_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def ensure_shop_security_settings(
    conn: sqlite3.Connection,
    shop_id: int,
) -> dict[str, Any]:
    """Ensure a shop_security_settings row exists and return safe settings."""
    row = conn.execute(
        """
        SELECT shop_id, owner_lock_enabled, owner_pin_hash,
               require_staff_approval, voice_id_enabled,
               step_up_ttl_seconds, updated_at
        FROM shop_security_settings
        WHERE shop_id = ?
        """,
        (shop_id,),
    ).fetchone()
    if row is None:
        now_str = utc_iso()
        ttl = get_owner_step_up_ttl_seconds()
        conn.execute(
            """
            INSERT OR IGNORE INTO shop_security_settings (
                shop_id, owner_lock_enabled, require_staff_approval,
                voice_id_enabled, step_up_ttl_seconds, updated_at
            )
            VALUES (?, 1, 0, 0, ?, ?)
            """,
            (shop_id, ttl, now_str),
        )
        row = conn.execute(
            """
            SELECT shop_id, owner_lock_enabled, owner_pin_hash,
                   require_staff_approval, voice_id_enabled,
                   step_up_ttl_seconds, updated_at
            FROM shop_security_settings
            WHERE shop_id = ?
            """,
            (shop_id,),
        ).fetchone()
    assert row is not None
    return {
        "shop_id": int(row["shop_id"]),
        "owner_lock_enabled": bool(int(row["owner_lock_enabled"])),
        "has_owner_pin": bool(row["owner_pin_hash"]),
        "require_staff_approval": bool(int(row["require_staff_approval"])),
        "voice_id_enabled": bool(int(row["voice_id_enabled"])),
        "step_up_ttl_seconds": int(row["step_up_ttl_seconds"]),
        "updated_at": str(row["updated_at"]),
    }


def _step_up_status_for_session(
    conn: sqlite3.Connection,
    auth: AuthContext,
    settings: dict[str, Any],
) -> tuple[bool, int]:
    if not is_owner_role(auth.role):
        return False, 0
    if not settings["owner_lock_enabled"]:
        return True, int(settings["step_up_ttl_seconds"])
    verified_dt = _parse_utc_iso(auth.step_up_verified_at)
    if verified_dt is None:
        return False, 0
    elapsed = (utc_now_dt() - verified_dt).total_seconds()
    remaining = int(settings["step_up_ttl_seconds"] - elapsed)
    if remaining <= 0:
        return False, 0
    return True, remaining


def get_available_step_up_methods(
    conn: sqlite3.Connection,
    shop_id: int,
    user_id: int,
) -> list[str]:
    """List step-up methods configured for the shop owner."""
    settings = ensure_shop_security_settings(conn, shop_id)
    methods: list[str] = ["password"]
    if settings["has_owner_pin"]:
        methods.insert(0, "pin")
    passkey_cnt = int(
        conn.execute(
            "SELECT COUNT(*) FROM owner_passkeys WHERE shop_id = ? AND user_id = ?",
            (shop_id, user_id),
        ).fetchone()[0]
    )
    if passkey_cnt > 0:
        methods.insert(0, "passkey")
    return methods


def get_security_summary(
    conn: sqlite3.Connection,
    auth: AuthContext,
) -> dict[str, Any]:
    """Return safe Owner Lock, Voice ID, and notification summary for /auth/me & UI."""
    settings = ensure_shop_security_settings(conn, auth.shop_id)
    step_up_active, step_up_remaining = _step_up_status_for_session(conn, auth, settings)

    passkeys = conn.execute(
        """
        SELECT id, credential_id, label, sign_count, created_at
        FROM owner_passkeys
        WHERE shop_id = ? AND user_id = ?
        ORDER BY id DESC
        """,
        (auth.shop_id, auth.user_id),
    ).fetchall()

    voice_row = conn.execute(
        """
        SELECT enrolled_sample_count, consent_version, consent_granted_at, updated_at
        FROM voice_profiles
        WHERE shop_id = ?
        """,
        (auth.shop_id,),
    ).fetchone()

    pending_approvals = count_pending_approvals(conn, auth.shop_id) if is_owner_role(auth.role) else 0
    unread_notifs = count_unread_notifications(conn, auth.shop_id) if is_owner_role(auth.role) else 0

    return {
        "role": auth.role,
        "is_owner": is_owner_role(auth.role),
        "owner_lock_enabled": settings["owner_lock_enabled"],
        "has_owner_pin": settings["has_owner_pin"],
        "require_staff_approval": settings["require_staff_approval"],
        "voice_id_enabled": settings["voice_id_enabled"],
        "voice_enrolled": voice_row is not None,
        "voice_sample_count": int(voice_row["enrolled_sample_count"]) if voice_row else 0,
        "voice_consent_version": str(voice_row["consent_version"]) if voice_row else None,
        "voice_updated_at": str(voice_row["updated_at"]) if voice_row else None,
        "step_up_active": step_up_active,
        "step_up_method": auth.step_up_method,
        "step_up_verified_at": auth.step_up_verified_at,
        "step_up_remaining_seconds": step_up_remaining,
        "step_up_ttl_seconds": settings["step_up_ttl_seconds"],
        "available_methods": (
            get_available_step_up_methods(conn, auth.shop_id, auth.user_id)
            if is_owner_role(auth.role)
            else []
        ),
        "passkeys": [
            {
                "id": int(r["id"]),
                "credential_id": str(r["credential_id"]),
                "label": str(r["label"]),
                "sign_count": int(r["sign_count"]),
                "created_at": str(r["created_at"]),
            }
            for r in passkeys
        ],
        "passkey_count": len(passkeys),
        "pending_approvals_count": pending_approvals,
        "unread_notifications_count": unread_notifs,
    }


def assert_owner_step_up(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    action_label: str,
) -> dict[str, Any]:
    """Enforce owner/admin role AND fresh owner verification when Owner Lock is enabled."""
    if not is_owner_role(auth.role):
        raise AppError(
            status_code=403,
            code="owner_only",
            message="Only the shop owner can perform this sensitive operation.",
        )

    settings = ensure_shop_security_settings(conn, auth.shop_id)
    active, remaining = _step_up_status_for_session(conn, auth, settings)
    if not active:
        methods = get_available_step_up_methods(conn, auth.shop_id, auth.user_id)
        raise AppError(
            status_code=403,
            code="owner_step_up_required",
            message="Fresh owner authentication is required for this action.",
            details={
                "action": action_label,
                "methods": methods,
            },
        )

    return {
        "role": auth.role,
        "owner_lock_enabled": settings["owner_lock_enabled"],
        "step_up_method": auth.step_up_method or "session",
        "step_up_verified_at": auth.step_up_verified_at,
        "step_up_remaining_seconds": remaining,
    }


def lock_owner_session(conn: sqlite3.Connection, auth: AuthContext) -> None:
    """Clear current session step-up grant so next sensitive action prompts Owner Lock."""
    conn.execute(
        """
        UPDATE sessions
        SET step_up_verified_at = NULL, step_up_method = NULL
        WHERE id_hash = ? AND user_id = ?
        """,
        (auth.session_id_hash, auth.user_id),
    )


def _rotate_session_after_step_up(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    method: str,
) -> tuple[str, str, str]:
    raw_token = generate_session_token()
    new_hash = hash_session_token(raw_token)
    new_csrf = generate_csrf_token()
    now_str = utc_iso()
    expires_str = session_expires_iso(get_session_ttl_seconds())

    conn.execute("DELETE FROM sessions WHERE id_hash = ?", (auth.session_id_hash,))
    conn.execute(
        """
        INSERT INTO sessions (
            id_hash, user_id, shop_id, csrf_token,
            step_up_verified_at, step_up_method,
            created_at, expires_at, last_seen_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_hash,
            auth.user_id,
            auth.shop_id,
            new_csrf,
            now_str,
            method,
            now_str,
            expires_str,
            now_str,
        ),
    )
    return raw_token, new_csrf, now_str


def verify_owner_step_up(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    method: str,
    secret_value: str | None = None,
    credential_id: str | None = None,
    client_data_b64: str | None = None,
    authenticator_data_b64: str | None = None,
    signature_b64: str | None = None,
    expected_origin: str | None = None,
    expected_rp_id: str | None = None,
) -> tuple[str, str, dict[str, Any]]:
    """Verify owner identity via passkey, owner PIN, or account password and rotate session."""
    if not is_owner_role(auth.role):
        raise AppError(
            status_code=403,
            code="owner_only",
            message="Only the shop owner can unlock owner controls.",
        )

    cleaned_method = method.strip().lower()
    if cleaned_method == "password":
        if not secret_value:
            raise AppError(status_code=400, code="missing_secret", message="Password is required.")
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ? AND shop_id = ? AND is_active = 1",
            (auth.user_id, auth.shop_id),
        ).fetchone()
        if row is None or not verify_password(str(row["password_hash"]), secret_value):
            raise AppError(
                status_code=401,
                code="step_up_failed",
                message="Owner password verification failed.",
            )

    elif cleaned_method == "pin":
        if not secret_value:
            raise AppError(status_code=400, code="missing_secret", message="Owner PIN is required.")
        row = conn.execute(
            "SELECT owner_pin_hash FROM shop_security_settings WHERE shop_id = ?",
            (auth.shop_id,),
        ).fetchone()
        pin_hash = row["owner_pin_hash"] if row else None
        if not pin_hash or not verify_password(str(pin_hash), secret_value.strip()):
            raise AppError(
                status_code=401,
                code="step_up_failed",
                message="Owner PIN verification failed.",
            )

    elif cleaned_method == "passkey":
        _verify_passkey_assertion(
            conn,
            auth,
            credential_id=credential_id or "",
            client_data_b64=client_data_b64 or "",
            authenticator_data_b64=authenticator_data_b64 or "",
            signature_b64=signature_b64 or "",
            expected_origin=expected_origin,
            expected_rp_id=expected_rp_id,
        )

    else:
        raise AppError(
            status_code=400,
            code="invalid_step_up_method",
            message="Unsupported verification method.",
        )

    raw_token, new_csrf, now_str = _rotate_session_after_step_up(
        conn,
        auth,
        method=cleaned_method,
    )
    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="owner_step_up_verified",
        module="security",
        record_id=str(auth.user_id),
        new_value={"method": cleaned_method},
        source="manual",
        auth_context={"method": cleaned_method, "verified_at": now_str},
    )
    refreshed_auth = AuthContext(
        session_id_hash=hash_session_token(raw_token),
        user_id=auth.user_id,
        shop_id=auth.shop_id,
        username=auth.username,
        shop_name=auth.shop_name,
        role=auth.role,
        csrf_token=new_csrf,
        step_up_verified_at=now_str,
        step_up_method=cleaned_method,
    )
    return raw_token, new_csrf, get_security_summary(conn, refreshed_auth)


def create_webauthn_challenge(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    purpose: str,
) -> dict[str, Any]:
    """Generate and persist a short-lived WebAuthn challenge for register or authenticate."""
    if not is_owner_role(auth.role):
        raise AppError(status_code=403, code="owner_only", message="Owner role required.")
    if purpose not in {"register", "authenticate"}:
        raise AppError(status_code=400, code="invalid_purpose", message="Invalid challenge purpose.")

    challenge = _b64url_encode(generate_session_token().encode("ascii")[:32])
    now_dt = utc_now_dt()
    now_str = utc_iso(now_dt)
    expires_str = utc_iso(now_dt + timedelta(minutes=5))

    conn.execute(
        "DELETE FROM webauthn_challenges WHERE shop_id = ? AND user_id = ? AND purpose = ?",
        (auth.shop_id, auth.user_id, purpose),
    )
    conn.execute(
        """
        INSERT INTO webauthn_challenges (shop_id, user_id, purpose, challenge, expires_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (auth.shop_id, auth.user_id, purpose, challenge, expires_str, now_str),
    )

    passkeys = conn.execute(
        "SELECT credential_id FROM owner_passkeys WHERE shop_id = ? AND user_id = ?",
        (auth.shop_id, auth.user_id),
    ).fetchall()

    return {
        "challenge": challenge,
        "expires_at": expires_str,
        "allow_credentials": [str(r["credential_id"]) for r in passkeys],
        "user": {
            "id": _b64url_encode(str(auth.user_id).encode("utf-8")),
            "name": auth.username,
            "displayName": f"{auth.username} ({auth.shop_name})",
        },
    }


def _consume_webauthn_challenge(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    purpose: str,
    challenge: str,
) -> None:
    row = conn.execute(
        """
        SELECT id, challenge, expires_at
        FROM webauthn_challenges
        WHERE shop_id = ? AND user_id = ? AND purpose = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (auth.shop_id, auth.user_id, purpose),
    ).fetchone()
    conn.execute(
        "DELETE FROM webauthn_challenges WHERE shop_id = ? AND user_id = ? AND purpose = ?",
        (auth.shop_id, auth.user_id, purpose),
    )
    if row is None or str(row["expires_at"]) <= utc_iso():
        raise AppError(
            status_code=400,
            code="challenge_expired",
            message="Passkey challenge expired. Please try again.",
        )
    if str(row["challenge"]) != challenge:
        raise AppError(
            status_code=400,
            code="challenge_mismatch",
            message="Passkey challenge mismatch.",
        )


def register_owner_passkey(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    credential_id: str,
    client_data_b64: str,
    public_key_spki_b64: str,
    label: str = "Owner Device",
    expected_origin: str | None = None,
) -> dict[str, Any]:
    """Verify registration clientData & P-256 public key and bind passkey to shop owner."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="register_passkey")

    try:
        client_json = json.loads(_b64url_decode(client_data_b64).decode("utf-8"))
        spki_bytes = _b64url_decode(public_key_spki_b64)
        pub_key = serialization.load_der_public_key(spki_bytes)
    except Exception as exc:
        raise AppError(
            status_code=400,
            code="invalid_passkey_payload",
            message="Could not decode passkey registration payload.",
        ) from exc

    if client_json.get("type") != "webauthn.create":
        raise AppError(status_code=400, code="invalid_passkey_type", message="Invalid WebAuthn type.")

    _consume_webauthn_challenge(
        conn,
        auth,
        purpose="register",
        challenge=str(client_json.get("challenge") or ""),
    )

    if expected_origin and client_json.get("origin") and client_json.get("origin") != expected_origin:
        raise AppError(status_code=400, code="origin_mismatch", message="Passkey origin mismatch.")

    if not isinstance(pub_key, ec.EllipticCurvePublicKey):
        raise AppError(
            status_code=400,
            code="unsupported_passkey_alg",
            message="Passkey must use ECDSA P-256.",
        )

    pem_text = pub_key.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")

    existing = conn.execute(
        "SELECT id FROM owner_passkeys WHERE credential_id = ?",
        (credential_id,),
    ).fetchone()
    if existing is not None:
        raise AppError(
            status_code=409,
            code="passkey_exists",
            message="This passkey is already registered.",
        )

    now_str = utc_iso()
    cleaned_label = (label or "Owner Device").strip()[:60] or "Owner Device"
    cur = conn.execute(
        """
        INSERT INTO owner_passkeys (shop_id, user_id, credential_id, public_key_pem, sign_count, label, created_at)
        VALUES (?, ?, ?, ?, 0, ?, ?)
        """,
        (auth.shop_id, auth.user_id, credential_id, pem_text, cleaned_label, now_str),
    )
    pk_id = int(cur.lastrowid)

    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="passkey_registered",
        module="security",
        record_id=str(pk_id),
        new_value={"label": cleaned_label, "credential_id": credential_id[:16] + "..."},
        source="manual",
        auth_context=auth_ctx,
    )
    add_security_notification(
        conn,
        shop_id=auth.shop_id,
        category="owner_security",
        title_key="notif_passkey_added",
        params={"label": cleaned_label},
        actor_username=auth.username,
    )
    return {
        "id": pk_id,
        "credential_id": credential_id,
        "label": cleaned_label,
        "created_at": now_str,
    }


def _verify_passkey_assertion(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    credential_id: str,
    client_data_b64: str,
    authenticator_data_b64: str,
    signature_b64: str,
    expected_origin: str | None,
    expected_rp_id: str | None,
) -> None:
    if not credential_id or not client_data_b64 or not authenticator_data_b64 or not signature_b64:
        raise AppError(
            status_code=400,
            code="invalid_passkey_payload",
            message="Incomplete passkey assertion.",
        )

    row = conn.execute(
        """
        SELECT id, public_key_pem, sign_count
        FROM owner_passkeys
        WHERE shop_id = ? AND user_id = ? AND credential_id = ?
        """,
        (auth.shop_id, auth.user_id, credential_id),
    ).fetchone()
    if row is None:
        raise AppError(
            status_code=401,
            code="step_up_failed",
            message="Passkey is not recognised for this shop owner.",
        )

    try:
        client_bytes = _b64url_decode(client_data_b64)
        auth_data = _b64url_decode(authenticator_data_b64)
        signature = _b64url_decode(signature_b64)
        client_json = json.loads(client_bytes.decode("utf-8"))
        pub_key = serialization.load_pem_public_key(str(row["public_key_pem"]).encode("ascii"))
    except Exception as exc:
        raise AppError(
            status_code=400,
            code="invalid_passkey_payload",
            message="Invalid passkey assertion encoding.",
        ) from exc

    if client_json.get("type") != "webauthn.get":
        raise AppError(status_code=401, code="step_up_failed", message="Invalid passkey type.")

    _consume_webauthn_challenge(
        conn,
        auth,
        purpose="authenticate",
        challenge=str(client_json.get("challenge") or ""),
    )

    if expected_origin and client_json.get("origin") and client_json.get("origin") != expected_origin:
        raise AppError(status_code=401, code="step_up_failed", message="Passkey origin mismatch.")

    if len(auth_data) < 37:
        raise AppError(status_code=400, code="invalid_passkey_payload", message="Short authenticatorData.")

    if expected_rp_id:
        expected_rp_hash = hashlib.sha256(expected_rp_id.encode("utf-8")).digest()
        if auth_data[:32] != expected_rp_hash:
            raise AppError(status_code=401, code="step_up_failed", message="Passkey RP ID mismatch.")

    flags = auth_data[32]
    if (flags & 0x01) == 0:
        raise AppError(status_code=401, code="step_up_failed", message="User presence flag not set.")

    sign_count = int.from_bytes(auth_data[33:37], "big")
    prev_count = int(row["sign_count"])
    if prev_count > 0 and sign_count > 0 and sign_count <= prev_count:
        raise AppError(status_code=401, code="step_up_failed", message="Passkey counter regression.")

    client_hash = hashlib.sha256(client_bytes).digest()
    signed_data = auth_data + client_hash
    try:
        assert isinstance(pub_key, ec.EllipticCurvePublicKey)
        pub_key.verify(signature, signed_data, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise AppError(
            status_code=401,
            code="step_up_failed",
            message="Passkey signature verification failed.",
        ) from exc

    conn.execute(
        "UPDATE owner_passkeys SET sign_count = ? WHERE id = ?",
        (max(sign_count, prev_count + 1 if sign_count else prev_count), int(row["id"])),
    )


def delete_owner_passkey(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    passkey_id: int,
) -> dict[str, Any]:
    """Delete a registered passkey after owner step-up check."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="delete_passkey")
    cur = conn.execute(
        "DELETE FROM owner_passkeys WHERE id = ? AND shop_id = ? AND user_id = ?",
        (passkey_id, auth.shop_id, auth.user_id),
    )
    if cur.rowcount == 0:
        raise AppError(status_code=404, code="passkey_not_found", message="Passkey not found.")
    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="passkey_deleted",
        module="security",
        record_id=str(passkey_id),
        source="manual",
        auth_context=auth_ctx,
    )
    return {"deleted": True, "id": passkey_id}


def update_security_settings(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    owner_lock_enabled: bool | None = None,
    require_staff_approval: bool | None = None,
    step_up_ttl_seconds: int | None = None,
    owner_pin: str | None = None,
    clear_owner_pin: bool = False,
) -> dict[str, Any]:
    """Update Owner Lock settings after verifying fresh owner step-up."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="update_security_settings")
    current = ensure_shop_security_settings(conn, auth.shop_id)

    new_lock = current["owner_lock_enabled"] if owner_lock_enabled is None else bool(owner_lock_enabled)
    new_req_approval = (
        current["require_staff_approval"]
        if require_staff_approval is None
        else bool(require_staff_approval)
    )
    new_ttl = current["step_up_ttl_seconds"]
    if step_up_ttl_seconds is not None:
        if not 60 <= int(step_up_ttl_seconds) <= 3600:
            raise AppError(
                status_code=400,
                code="invalid_ttl",
                message="Step-up timeout must be between 60 and 3600 seconds.",
            )
        new_ttl = int(step_up_ttl_seconds)

    now_str = utc_iso()
    if clear_owner_pin:
        conn.execute(
            "UPDATE shop_security_settings SET owner_pin_hash = NULL WHERE shop_id = ?",
            (auth.shop_id,),
        )
    elif owner_pin is not None:
        cleaned_pin = validate_pin_format(owner_pin)
        pin_hash = hash_password(cleaned_pin)
        conn.execute(
            "UPDATE shop_security_settings SET owner_pin_hash = ? WHERE shop_id = ?",
            (pin_hash, auth.shop_id),
        )

    conn.execute(
        """
        UPDATE shop_security_settings
        SET owner_lock_enabled = ?,
            require_staff_approval = ?,
            step_up_ttl_seconds = ?,
            updated_at = ?
        WHERE shop_id = ?
        """,
        (1 if new_lock else 0, 1 if new_req_approval else 0, new_ttl, now_str, auth.shop_id),
    )

    updated = ensure_shop_security_settings(conn, auth.shop_id)
    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="security_settings_updated",
        module="security",
        record_id=str(auth.shop_id),
        previous_value={
            "owner_lock_enabled": current["owner_lock_enabled"],
            "require_staff_approval": current["require_staff_approval"],
            "step_up_ttl_seconds": current["step_up_ttl_seconds"],
            "has_owner_pin": current["has_owner_pin"],
        },
        new_value={
            "owner_lock_enabled": updated["owner_lock_enabled"],
            "require_staff_approval": updated["require_staff_approval"],
            "step_up_ttl_seconds": updated["step_up_ttl_seconds"],
            "has_owner_pin": updated["has_owner_pin"],
        },
        source="manual",
        auth_context=auth_ctx,
    )
    add_security_notification(
        conn,
        shop_id=auth.shop_id,
        category="owner_security",
        title_key="notif_security_settings_updated",
        params={"lock": str(updated["owner_lock_enabled"]).lower()},
        actor_username=auth.username,
    )
    return updated


def list_staff_users(conn: sqlite3.Connection, shop_id: int) -> list[dict[str, Any]]:
    """List accounts belonging to the current shop without exposing credential hashes."""
    rows = conn.execute(
        """
        SELECT id, username, role, is_active, created_at
        FROM users
        WHERE shop_id = ?
        ORDER BY id ASC
        """,
        (shop_id,),
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "username": str(r["username"]),
            "role": str(r["role"]),
            "is_active": bool(int(r["is_active"])),
            "created_at": str(r["created_at"]),
        }
        for r in rows
    ]


def create_staff_user(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    username: str,
    password: str,
    role: str,
) -> dict[str, Any]:
    """Create a staff or readonly user scoped strictly to the owner's shop."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="create_staff")
    if role not in {"staff", "readonly"}:
        raise AppError(
            status_code=400,
            code="invalid_role",
            message="Staff role must be 'staff' or 'readonly'.",
        )
    cleaned_user = validate_username(username)
    validate_password_strength(password)

    existing = conn.execute(
        "SELECT id FROM users WHERE lower(username) = lower(?)",
        (cleaned_user,),
    ).fetchone()
    if existing is not None:
        raise AppError(
            status_code=409,
            code="username_taken",
            message="Username is already registered.",
        )

    now_str = utc_iso()
    pw_hash = hash_password(password)
    cur = conn.execute(
        """
        INSERT INTO users (shop_id, username, password_hash, role, is_active, created_at)
        VALUES (?, ?, ?, ?, 1, ?)
        """,
        (auth.shop_id, cleaned_user, pw_hash, role, now_str),
    )
    staff_id = int(cur.lastrowid)
    staff_out = {
        "id": staff_id,
        "username": cleaned_user,
        "role": role,
        "is_active": True,
        "created_at": now_str,
    }
    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="staff_created",
        module="staff",
        record_id=str(staff_id),
        new_value={"username": cleaned_user, "role": role},
        source="manual",
        auth_context=auth_ctx,
    )
    add_security_notification(
        conn,
        shop_id=auth.shop_id,
        category="staff_change",
        title_key="notif_staff_added",
        params={"username": cleaned_user, "role": role},
        actor_username=auth.username,
    )
    return staff_out


def update_staff_user(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    target_user_id: int,
    role: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    """Update a staff account's role or active status, revoking sessions on restriction."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="update_staff")
    target = conn.execute(
        """
        SELECT id, username, role, is_active, created_at
        FROM users
        WHERE id = ? AND shop_id = ?
        """,
        (target_user_id, auth.shop_id),
    ).fetchone()
    if target is None:
        raise AppError(status_code=404, code="staff_not_found", message="Account not found in your shop.")
    if int(target["id"]) == auth.user_id:
        raise AppError(
            status_code=400,
            code="cannot_modify_self",
            message="Owner account cannot change or disable itself here.",
        )

    old_role = str(target["role"])
    if is_owner_role(old_role):
        raise AppError(
            status_code=403,
            code="cannot_modify_owner",
            message="Cannot demote another owner account via staff endpoint.",
        )

    new_role = old_role
    if role is not None:
        if role not in {"staff", "readonly"}:
            raise AppError(status_code=400, code="invalid_role", message="Role must be 'staff' or 'readonly'.")
        new_role = role

    old_active = bool(int(target["is_active"]))
    new_active = old_active if is_active is None else bool(is_active)

    conn.execute(
        "UPDATE users SET role = ?, is_active = ? WHERE id = ? AND shop_id = ?",
        (new_role, 1 if new_active else 0, target_user_id, auth.shop_id),
    )

    if (not new_active) or (new_role != old_role):
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND shop_id = ?", (target_user_id, auth.shop_id))

    updated = {
        "id": int(target["id"]),
        "username": str(target["username"]),
        "role": new_role,
        "is_active": new_active,
        "created_at": str(target["created_at"]),
    }
    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="staff_updated",
        module="staff",
        record_id=str(target_user_id),
        previous_value={"username": str(target["username"]), "role": old_role, "is_active": old_active},
        new_value={"username": str(target["username"]), "role": new_role, "is_active": new_active},
        source="manual",
        auth_context=auth_ctx,
    )
    add_security_notification(
        conn,
        shop_id=auth.shop_id,
        category="staff_change",
        title_key="notif_staff_updated",
        params={"username": str(target["username"]), "role": new_role},
        actor_username=auth.username,
    )
    return updated


def count_pending_approvals(conn: sqlite3.Connection, shop_id: int) -> int:
    """Count staff drafts awaiting owner confirmation across all modules."""
    total = 0
    for table in ("entries", "commitments", "deliveries", "missed_demand_events"):
        cnt = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE shop_id = ? AND approval_status = 'pending_owner_approval'",
            (shop_id,),
        ).fetchone()[0]
        total += int(cnt)
    return total


def list_pending_approvals(conn: sqlite3.Connection, shop_id: int) -> list[dict[str, Any]]:
    """List pending staff-submitted records across Khata, Promises, Lost Sales, and Deliveries."""
    items: list[dict[str, Any]] = []

    khata_rows = conn.execute(
        """
        SELECT e.id, c.display_name AS customer_name, e.type, e.amount,
               e.item_note, e.source, e.voice_attribution, e.created_at,
               COALESCE(u.username, '') AS created_by_username
        FROM entries e
        JOIN customers c ON c.id = e.customer_id
        LEFT JOIN users u ON u.id = e.created_by_user_id
        WHERE e.shop_id = ? AND e.approval_status = 'pending_owner_approval'
        ORDER BY e.created_at DESC
        """,
        (shop_id,),
    ).fetchall()
    for r in khata_rows:
        items.append({
            "module": "khata",
            "record_id": int(r["id"]),
            "title": str(r["customer_name"]),
            "summary_value": f"{r['type']} Rs.{r['amount']}",
            "entry_type": str(r["type"]),
            "amount_rupees": int(r["amount"]),
            "note": r["item_note"],
            "source": str(r["source"]),
            "voice_attribution": str(r["voice_attribution"]),
            "created_by_username": str(r["created_by_username"]),
            "created_at": str(r["created_at"]),
        })

    promise_rows = conn.execute(
        """
        SELECT cm.id, cm.party_name, cm.commitment_type, cm.item_name, cm.description,
               cm.quantity, cm.unit, cm.amount, cm.source, cm.voice_attribution,
               cm.created_at, COALESCE(u.username, '') AS created_by_username
        FROM commitments cm
        LEFT JOIN users u ON u.id = cm.created_by_user_id
        WHERE cm.shop_id = ? AND cm.approval_status = 'pending_owner_approval'
        ORDER BY cm.created_at DESC
        """,
        (shop_id,),
    ).fetchall()
    for r in promise_rows:
        items.append({
            "module": "promises",
            "record_id": int(r["id"]),
            "title": str(r["party_name"]),
            "summary_value": str(r["item_name"] or r["description"] or r["commitment_type"]),
            "category": str(r["commitment_type"]),
            "expected_quantity": r["quantity"],
            "unit": r["unit"],
            "expected_amount_rupees": r["amount"],
            "source": str(r["source"]),
            "voice_attribution": str(r["voice_attribution"]),
            "created_by_username": str(r["created_by_username"]),
            "created_at": str(r["created_at"]),
        })

    lost_rows = conn.execute(
        """
        SELECT m.id, m.product_name, m.customer_count, m.requested_quantity, m.unit,
               m.reason, m.source, m.voice_attribution, m.created_at,
               COALESCE(u.username, '') AS created_by_username
        FROM missed_demand_events m
        LEFT JOIN users u ON u.id = m.created_by_user_id
        WHERE m.shop_id = ? AND m.approval_status = 'pending_owner_approval'
        ORDER BY m.created_at DESC
        """,
        (shop_id,),
    ).fetchall()
    for r in lost_rows:
        items.append({
            "module": "lost_sales",
            "record_id": int(r["id"]),
            "title": str(r["product_name"]),
            "summary_value": str(r["reason"]),
            "customer_count": r["customer_count"],
            "requested_quantity": r["requested_quantity"],
            "unit": r["unit"],
            "source": str(r["source"]),
            "voice_attribution": str(r["voice_attribution"]),
            "created_by_username": str(r["created_by_username"]),
            "created_at": str(r["created_at"]),
        })

    del_rows = conn.execute(
        """
        SELECT d.id, d.supplier_name, d.status, d.source, d.voice_attribution,
               d.created_at, COALESCE(u.username, '') AS created_by_username
        FROM deliveries d
        LEFT JOIN users u ON u.id = d.created_by_user_id
        WHERE d.shop_id = ? AND d.approval_status = 'pending_owner_approval'
        ORDER BY d.created_at DESC
        """,
        (shop_id,),
    ).fetchall()
    for r in del_rows:
        items.append({
            "module": "deliveries",
            "record_id": int(r["id"]),
            "title": str(r["supplier_name"]),
            "summary_value": str(r["status"]),
            "source": str(r["source"]),
            "voice_attribution": str(r["voice_attribution"]),
            "created_by_username": str(r["created_by_username"]),
            "created_at": str(r["created_at"]),
        })

    items.sort(key=lambda x: str(x["created_at"]), reverse=True)
    return items


def decide_pending_record(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    module: str,
    record_id: int,
    decision: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Owner approval or rejection of a staff-created draft record."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="decide_pending_record")
    table_map = {
        "khata": "entries",
        "promises": "commitments",
        "lost_sales": "missed_demand_events",
        "deliveries": "deliveries",
    }
    table = table_map.get(module)
    if not table:
        raise AppError(status_code=400, code="invalid_module", message="Unknown module.")
    if decision not in {"approve", "reject"}:
        raise AppError(status_code=400, code="invalid_decision", message="Decision must be approve or reject.")

    row = conn.execute(
        f"SELECT id, approval_status FROM {table} WHERE id = ? AND shop_id = ?",
        (record_id, auth.shop_id),
    ).fetchone()
    if row is None:
        raise AppError(status_code=404, code="record_not_found", message="Record not found.")

    new_status = "confirmed" if decision == "approve" else "rejected"
    now_str = utc_iso()
    conn.execute(
        f"""
        UPDATE {table}
        SET approval_status = ?, approved_by_user_id = ?, approved_at = ?
        WHERE id = ? AND shop_id = ?
        """,
        (new_status, auth.user_id, now_str, record_id, auth.shop_id),
    )

    if module == "khata" and decision == "reject":
        conn.execute(
            "UPDATE entries SET voided_at = ? WHERE id = ? AND shop_id = ?",
            (now_str, record_id, auth.shop_id),
        )

    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type=f"draft_{decision}d",
        module=module,
        record_id=str(record_id),
        previous_value={"approval_status": str(row["approval_status"])},
        new_value={"approval_status": new_status},
        reason=reason,
        source="manual",
        auth_context=auth_ctx,
    )
    return {
        "module": module,
        "record_id": record_id,
        "approval_status": new_status,
        "approved_by_user_id": auth.user_id,
        "approved_at": now_str,
    }
