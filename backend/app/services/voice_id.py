"""KHATA Voice ID: Privacy-first optional speaker attribution with AES-256-GCM templates.

Important security boundaries:
- Voice ID provides non-authoritative speaker *attribution* only
  (owner_voice_likely | different_speaker_detected | unable_to_determine | voice_id_unavailable).
- It NEVER authenticates a session or authorises sensitive actions on its own.
- No raw audio is stored. Only normalised 24-band acoustic feature centroids/variances
  extracted in-browser are encrypted at rest with AES-256-GCM.
- Requires explicit shop owner opt-in consent and provides one-click removal.
"""

from __future__ import annotations

import base64
import json
import math
import os
import sqlite3
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_voice_template_key
from app.errors import AppError
from app.security import AuthContext, utc_iso
from app.services.audit import add_security_notification, append_audit_event
from app.services.owner_lock import assert_owner_step_up, ensure_shop_security_settings

FEATURE_DIM = 24
MIN_ENROL_SAMPLES = 3
MAX_ENROL_SAMPLES = 5
CURRENT_CONSENT_VERSION = "khata-voice-id-v1"

VOICE_ATTRIBUTION_STATES = (
    "owner_voice_likely",
    "different_speaker_detected",
    "unable_to_determine",
    "voice_id_unavailable",
)


def _aes_key() -> bytes:
    return get_voice_template_key()


def _encrypt_template(payload: dict[str, Any]) -> tuple[str, str]:
    nonce = os.urandom(12)
    aes = AESGCM(_aes_key())
    plaintext = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ciphertext = aes.encrypt(nonce, plaintext, None)
    return (
        base64.b64encode(ciphertext).decode("ascii"),
        base64.b64encode(nonce).decode("ascii"),
    )


def _decrypt_template(ciphertext_b64: str, nonce_b64: str) -> dict[str, Any]:
    aes = AESGCM(_aes_key())
    ciphertext = base64.b64decode(ciphertext_b64)
    nonce = base64.b64decode(nonce_b64)
    plaintext = aes.decrypt(nonce, ciphertext, None)
    return json.loads(plaintext.decode("utf-8"))


def _validate_feature_vector(vec: list[float]) -> list[float]:
    if not isinstance(vec, list) or len(vec) != FEATURE_DIM:
        raise AppError(
            status_code=400,
            code="invalid_voice_features",
            message="Voice feature sample must contain 24 acoustic dimensions.",
        )
    cleaned: list[float] = []
    for v in vec:
        if not isinstance(v, (int, float)) or math.isnan(v) or math.isinf(v):
            raise AppError(
                status_code=400,
                code="invalid_voice_features",
                message="Voice feature sample contains invalid numbers.",
            )
        cleaned.append(float(max(-10.0, min(10.0, v))))
    norm = math.sqrt(sum(x * x for x in cleaned))
    if norm < 1e-6:
        raise AppError(
            status_code=400,
            code="silent_voice_sample",
            message="Captured sample did not contain usable vocal energy.",
        )
    return [x / norm for x in cleaned]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


def enrol_owner_voice(
    conn: sqlite3.Connection,
    auth: AuthContext,
    *,
    samples: list[list[float]],
    consent_accepted: bool,
    consent_version: str = CURRENT_CONSENT_VERSION,
) -> dict[str, Any]:
    """Enrol or update the shop owner's encrypted voice template after step-up and consent."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="enrol_voice_id")
    if not consent_accepted:
        raise AppError(
            status_code=400,
            code="consent_required",
            message="Explicit informed consent is required before enrolling Voice ID.",
        )
    if not (MIN_ENROL_SAMPLES <= len(samples) <= MAX_ENROL_SAMPLES):
        raise AppError(
            status_code=400,
            code="invalid_sample_count",
            message=f"Provide between {MIN_ENROL_SAMPLES} and {MAX_ENROL_SAMPLES} voice samples.",
        )

    normalized = [_validate_feature_vector(s) for s in samples]
    # Check intra-enrolment consistency so wildly noisy samples do not create a bad profile
    centroid = [
        sum(vec[i] for vec in normalized) / len(normalized)
        for i in range(FEATURE_DIM)
    ]
    c_norm = math.sqrt(sum(x * x for x in centroid)) or 1.0
    centroid = [x / c_norm for x in centroid]

    sims = [_cosine_similarity(vec, centroid) for vec in normalized]
    min_consistency = min(sims)
    if min_consistency < 0.72:
        raise AppError(
            status_code=400,
            code="inconsistent_voice_samples",
            message="Voice samples were too inconsistent or noisy. Please re-record in a quieter moment.",
        )

    stds = []
    for i in range(FEATURE_DIM):
        var = sum((vec[i] - centroid[i]) ** 2 for vec in normalized) / len(normalized)
        stds.append(max(0.02, math.sqrt(var)))

    template_payload = {
        "centroid": [round(x, 6) for x in centroid],
        "std": [round(x, 6) for x in stds],
        "intra_min_sim": round(min_consistency, 4),
    }
    ciphertext_b64, nonce_b64 = _encrypt_template(template_payload)
    now_str = utc_iso()

    existing = conn.execute(
        "SELECT id FROM voice_profiles WHERE shop_id = ?",
        (auth.shop_id,),
    ).fetchone()

    ensure_shop_security_settings(conn, auth.shop_id)
    if existing is None:
        conn.execute(
            """
            INSERT INTO voice_profiles (
                shop_id, user_id, encrypted_template, nonce, feature_dim,
                enrolled_sample_count, consent_version, consent_granted_at,
                enrolled_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                auth.shop_id,
                auth.user_id,
                ciphertext_b64,
                nonce_b64,
                FEATURE_DIM,
                len(normalized),
                consent_version[:40],
                now_str,
                now_str,
                now_str,
            ),
        )
    else:
        conn.execute(
            """
            UPDATE voice_profiles
            SET user_id = ?, encrypted_template = ?, nonce = ?,
                enrolled_sample_count = ?, consent_version = ?,
                consent_granted_at = ?, updated_at = ?
            WHERE shop_id = ?
            """,
            (
                auth.user_id,
                ciphertext_b64,
                nonce_b64,
                len(normalized),
                consent_version[:40],
                now_str,
                now_str,
                auth.shop_id,
            ),
        )

    conn.execute(
        "UPDATE shop_security_settings SET voice_id_enabled = 1, updated_at = ? WHERE shop_id = ?",
        (now_str, auth.shop_id),
    )

    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="voice_id_enrolled",
        module="voice_id",
        record_id=str(auth.shop_id),
        new_value={
            "sample_count": len(normalized),
            "consent_version": consent_version,
            "intra_consistency": round(min_consistency, 4),
        },
        source="voice",
        auth_context=auth_ctx,
    )
    add_security_notification(
        conn,
        shop_id=auth.shop_id,
        category="voice_id",
        title_key="notif_voice_id_enrolled",
        params={"samples": len(normalized)},
        actor_username=auth.username,
    )
    return {
        "enrolled": True,
        "voice_id_enabled": True,
        "sample_count": len(normalized),
        "consent_version": consent_version,
        "updated_at": now_str,
    }


def delete_owner_voice(
    conn: sqlite3.Connection,
    auth: AuthContext,
) -> dict[str, Any]:
    """Delete enrolled voice template and disable Voice ID for the shop."""
    auth_ctx = assert_owner_step_up(conn, auth, action_label="delete_voice_id")
    now_str = utc_iso()
    conn.execute("DELETE FROM voice_profiles WHERE shop_id = ?", (auth.shop_id,))
    conn.execute(
        "UPDATE shop_security_settings SET voice_id_enabled = 0, updated_at = ? WHERE shop_id = ?",
        (now_str, auth.shop_id),
    )
    append_audit_event(
        conn,
        shop_id=auth.shop_id,
        actor_user_id=auth.user_id,
        actor_username=auth.username,
        actor_role=auth.role,
        action_type="voice_id_deleted",
        module="voice_id",
        record_id=str(auth.shop_id),
        source="manual",
        auth_context=auth_ctx,
    )
    add_security_notification(
        conn,
        shop_id=auth.shop_id,
        category="voice_id",
        title_key="notif_voice_id_deleted",
        params={},
        actor_username=auth.username,
    )
    return {"enrolled": False, "voice_id_enabled": False}


def match_speaker_attribution(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    sample: list[float] | None,
    duration_ms: int | None = None,
    snr_db: float | None = None,
) -> dict[str, Any]:
    """Score an utterance against the shop owner's enrolled template honestly.

    Never returns owner_voice_likely when audio is too short, noisy, or ambiguous.
    """
    settings = ensure_shop_security_settings(conn, shop_id)
    if not settings["voice_id_enabled"]:
        return {
            "attribution": "voice_id_unavailable",
            "confidence": None,
            "reason_code": "voice_id_disabled",
        }

    row = conn.execute(
        "SELECT encrypted_template, nonce FROM voice_profiles WHERE shop_id = ?",
        (shop_id,),
    ).fetchone()
    if row is None:
        return {
            "attribution": "voice_id_unavailable",
            "confidence": None,
            "reason_code": "not_enrolled",
        }

    if sample is None:
        return {
            "attribution": "unable_to_determine",
            "confidence": None,
            "reason_code": "no_acoustic_sample",
        }

    if duration_ms is not None and duration_ms < 600:
        return {
            "attribution": "unable_to_determine",
            "confidence": None,
            "reason_code": "utterance_too_short",
        }

    if snr_db is not None and snr_db < 6.0:
        return {
            "attribution": "unable_to_determine",
            "confidence": None,
            "reason_code": "noisy_environment",
        }

    try:
        probe = _validate_feature_vector(sample)
        template = _decrypt_template(str(row["encrypted_template"]), str(row["nonce"]))
        centroid = template["centroid"]
        stds = template["std"]
    except AppError:
        return {
            "attribution": "unable_to_determine",
            "confidence": None,
            "reason_code": "invalid_sample",
        }
    except Exception:
        return {
            "attribution": "voice_id_unavailable",
            "confidence": None,
            "reason_code": "template_decrypt_error",
        }

    sim = _cosine_similarity(probe, centroid)
    z_dist = math.sqrt(
        sum(((probe[i] - centroid[i]) / max(0.04, stds[i])) ** 2 for i in range(FEATURE_DIM))
        / FEATURE_DIM
    )

    if sim >= 0.88 and z_dist <= 2.4:
        attribution = "owner_voice_likely"
    elif sim <= 0.72 or z_dist >= 3.4:
        attribution = "different_speaker_detected"
    else:
        attribution = "unable_to_determine"

    return {
        "attribution": attribution,
        "similarity": round(sim, 4),
        "reason_code": attribution,
    }


def sanitize_attribution(value: str | None) -> str:
    """Clamp incoming attribution string to one of the four honest server states."""
    if value in VOICE_ATTRIBUTION_STATES:
        return value
    return "voice_id_unavailable"
