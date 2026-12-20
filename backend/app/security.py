"""Authentication, Argon2id password hashing, session/CSRF checks, and rate limiting."""

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import (
    get_owner_step_up_ttl_seconds,
    get_secure_cookies,
    get_session_signing_secret,
    get_trust_proxy_headers,
    is_serverless_stateless_sessions,
)
from app.db import get_db
from app.errors import AppError
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, Request

_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)
# Precomputed valid Argon2id hash used to equalize timing when a username does not exist
_DUMMY_HASH = _PASSWORD_HASHER.hash("VoiceKhata-Dummy-Timing-Guard-99")

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,60}$")


def utc_now_dt() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(UTC)


def utc_iso(dt: datetime | None = None) -> str:
    """Format a UTC datetime in canonical ISO-8601 form."""
    target = dt or utc_now_dt()
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(stored_hash: str, plain_password: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    if not stored_hash or not plain_password:
        return False
    try:
        return _PASSWORD_HASHER.verify(stored_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def dummy_verify_password(plain_password: str) -> None:
    """Run an Argon2id verify against a dummy hash when an account is missing."""
    try:
        _PASSWORD_HASHER.verify(_DUMMY_HASH, plain_password or "x")
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        pass


def validate_username(username: str) -> str:
    """Validate and normalize a login username."""
    cleaned = username.strip()
    if not _USERNAME_RE.match(cleaned):
        raise AppError(
            status_code=400,
            code="invalid_username",
            message="Username must be 3-60 characters (letters, numbers, ., _, -).",
        )
    return cleaned


def validate_password_strength(password: str) -> str:
    """Enforce reasonable password strength requirements."""
    if len(password) < 10 or len(password) > 128:
        raise AppError(
            status_code=400,
            code="weak_password",
            message="Password must be between 10 and 128 characters.",
        )
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise AppError(
            status_code=400,
            code="weak_password",
            message="Password must include at least one letter and one number.",
        )
    return password


def generate_session_token() -> str:
    """Generate a high-entropy opaque session identifier."""
    return secrets.token_urlsafe(32)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode((raw + padding).encode("ascii"))


def create_signed_session_token(
    *,
    user_id: int,
    shop_id: int,
    username: str,
    shop_name: str,
    role: str,
    csrf_token: str,
    expires_at_ts: int,
    step_up_verified_at: str | None = None,
    step_up_method: str | None = None,
) -> str:
    """Create an HMAC-SHA256 signed session token usable across serverless containers."""
    payload: dict[str, Any] = {
        "uid": int(user_id),
        "sid": int(shop_id),
        "un": str(username),
        "sn": str(shop_name),
        "r": str(role),
        "csrf": str(csrf_token),
        "exp": int(expires_at_ts),
        "su": step_up_verified_at,
        "sum": step_up_method,
    }
    encoded_payload = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"v1.{encoded_payload}".encode("ascii")
    sig = hmac.new(get_session_signing_secret(), signing_input, hashlib.sha256).digest()
    return f"v1.{encoded_payload}.{_b64url_encode(sig)}"


def verify_signed_session_token(raw_token: str) -> dict[str, Any] | None:
    """Verify and decode a signed v1 session token; return None on any invalid input."""
    if not raw_token or not raw_token.startswith("v1."):
        return None
    parts = raw_token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return None
    encoded_payload, encoded_sig = parts[1], parts[2]
    if not encoded_payload or not encoded_sig:
        return None
    signing_input = f"v1.{encoded_payload}".encode("ascii")
    expected_sig = _b64url_encode(
        hmac.new(get_session_signing_secret(), signing_input, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(encoded_sig, expected_sig):
        return None
    try:
        data = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    required_keys = ("uid", "sid", "un", "sn", "r", "csrf", "exp")
    if not all(k in data for k in required_keys):
        return None
    try:
        uid = int(data["uid"])
        sid = int(data["sid"])
        exp = int(data["exp"])
    except (TypeError, ValueError):
        return None
    if uid <= 0 or sid <= 0 or exp <= int(time.time()):
        return None
    if not all(isinstance(data[k], str) and data[k] for k in ("un", "sn", "r", "csrf")):
        return None
    return {
        "uid": uid,
        "sid": sid,
        "un": data["un"],
        "sn": data["sn"],
        "r": data["r"],
        "csrf": data["csrf"],
        "exp": exp,
        "su": data.get("su") if isinstance(data.get("su"), str) else None,
        "sum": data.get("sum") if isinstance(data.get("sum"), str) else None,
    }


def hash_session_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an opaque session token for server-side lookup."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    """Generate a high-entropy per-session CSRF token."""
    return secrets.token_urlsafe(32)


def get_session_cookie_name() -> str:
    """Return __Host- prefixed cookie name when Secure cookies are active."""
    return "__Host-vk_session" if get_secure_cookies() else "vk_session"


def get_client_ip(request: Request) -> str:
    """Resolve client IP, trusting X-Forwarded-For only behind trusted proxy."""
    if get_trust_proxy_headers():
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class RateLimiter:
    """In-memory sliding-window rate limiter protected by a threading lock."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check_and_record(
        self,
        key: str,
        *,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds) for `key`."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(bucket[0] + window_seconds - now))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all buckets (used in automated tests)."""
        with self._lock:
            self._buckets.clear()


login_rate_limiter = RateLimiter()
api_rate_limiter = RateLimiter()
stepup_rate_limiter = RateLimiter()

_PIN_RE = re.compile(r"^\d{6,12}$")


def validate_pin_format(pin: str) -> str:
    """Validate that an Owner PIN is 6 to 12 ASCII digits."""
    cleaned = str(pin or "").strip()
    if not _PIN_RE.match(cleaned):
        raise AppError(
            status_code=400,
            code="invalid_pin",
            message="Owner PIN must be 6 to 12 digits.",
        )
    return cleaned


def is_owner_role(role: str) -> bool:
    """Return True when role has shop-owner privileges."""
    return role in {"owner", "admin"}


@dataclass(frozen=True)
class AuthContext:
    """Authenticated user, shop, and CSRF context derived strictly server-side."""

    session_id_hash: str
    user_id: int
    shop_id: int
    username: str
    shop_name: str
    role: str
    csrf_token: str
    step_up_verified_at: str | None = None
    step_up_method: str | None = None


def extract_session_token(request: Request) -> str | None:
    """Read the session cookie (checking __Host- and dev cookie names)."""
    cookie_name = get_session_cookie_name()
    token = request.cookies.get(cookie_name)
    if not token and cookie_name != "vk_session":
        token = request.cookies.get("vk_session")
    return token


def require_auth(request: Request) -> AuthContext:
    """Authenticate the current request using the opaque server-side session cookie."""
    raw_token = extract_session_token(request)
    if not raw_token:
        raise AppError(status_code=401, code="unauthorized", message="Authentication required.")

    token_hash = hash_session_token(raw_token)
    now_str = utc_iso()

    with get_db() as conn:
        row = conn.execute(
            """
            SELECT
                s.id_hash,
                s.user_id,
                s.shop_id,
                s.csrf_token,
                s.step_up_verified_at,
                s.step_up_method,
                s.expires_at,
                u.username,
                u.role,
                u.is_active,
                sh.name AS shop_name
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            JOIN shops sh ON sh.id = s.shop_id
            WHERE s.id_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        if row is None:
            if not is_serverless_stateless_sessions():
                raise AppError(
                    status_code=401,
                    code="unauthorized",
                    message="Authentication required.",
                )
            claims = verify_signed_session_token(raw_token)
            if claims is None:
                raise AppError(
                    status_code=401,
                    code="unauthorized",
                    message="Authentication required.",
                )

            sid = claims["sid"]
            uid = claims["uid"]
            un = claims["un"]
            sn = claims["sn"]
            role = claims["r"]
            csrf = claims["csrf"]
            exp_str = utc_iso(datetime.fromtimestamp(claims["exp"], tz=UTC))
            su = claims["su"]
            su_method = claims["sum"]

            existing_user = conn.execute(
                "SELECT id, shop_id, is_active FROM users WHERE id = ? OR lower(username) = lower(?) LIMIT 1",
                (uid, un),
            ).fetchone()
            if existing_user is not None:
                if int(existing_user["is_active"]) != 1:
                    raise AppError(
                        status_code=401,
                        code="unauthorized",
                        message="Authentication required.",
                    )
                target_uid = int(existing_user["id"])
                target_sid = int(existing_user["shop_id"])
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO shops (id, name, created_at) VALUES (?, ?, ?)",
                    (sid, sn, now_str),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO shop_security_settings (
                        shop_id, owner_lock_enabled, require_staff_approval,
                        voice_id_enabled, step_up_ttl_seconds, updated_at
                    )
                    VALUES (?, 1, 0, 0, ?, ?)
                    """,
                    (sid, get_owner_step_up_ttl_seconds(), now_str),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users (
                        id, shop_id, username, password_hash, role, is_active, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (uid, sid, un, _DUMMY_HASH, role, now_str),
                )
                target_uid = uid
                target_sid = sid

            demo_username = os.getenv("BOOTSTRAP_SHOP_USERNAME", "demo_shop").strip() or "demo_shop"
            if un.lower() in {demo_username.lower(), "demo_shop"}:
                from app.services.seed import seed_demo_data

                seed_demo_data(conn, shop_id=target_sid, reset=False)

            conn.execute(
                """
                INSERT OR IGNORE INTO sessions (
                    id_hash, user_id, shop_id, csrf_token,
                    step_up_verified_at, step_up_method,
                    created_at, expires_at, last_seen_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token_hash,
                    target_uid,
                    target_sid,
                    csrf,
                    su,
                    su_method,
                    now_str,
                    exp_str,
                    now_str,
                ),
            )
            return AuthContext(
                session_id_hash=token_hash,
                user_id=target_uid,
                shop_id=target_sid,
                username=un,
                shop_name=sn,
                role=role,
                csrf_token=csrf,
                step_up_verified_at=su,
                step_up_method=su_method,
            )

        if int(row["is_active"]) != 1:
            raise AppError(status_code=401, code="unauthorized", message="Authentication required.")

        if str(row["expires_at"]) <= now_str:
            conn.execute("DELETE FROM sessions WHERE id_hash = ?", (token_hash,))
            raise AppError(status_code=401, code="session_expired", message="Session expired. Please sign in again.")

        conn.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE id_hash = ?",
            (now_str, token_hash),
        )

        return AuthContext(
            session_id_hash=str(row["id_hash"]),
            user_id=int(row["user_id"]),
            shop_id=int(row["shop_id"]),
            username=str(row["username"]),
            shop_name=str(row["shop_name"]),
            role=str(row["role"]),
            csrf_token=str(row["csrf_token"]),
            step_up_verified_at=row["step_up_verified_at"],
            step_up_method=row["step_up_method"],
        )


def require_csrf(
    request: Request,
    auth: AuthContext = Depends(require_auth),
) -> AuthContext:
    """Require both valid session auth and matching X-CSRF-Token header."""
    header_token = request.headers.get("x-csrf-token", "")
    if not header_token or not hmac.compare_digest(header_token, auth.csrf_token):
        raise AppError(
            status_code=403,
            code="invalid_csrf",
            message="Invalid or missing CSRF token.",
        )
    return auth


def require_write_access(
    auth: AuthContext = Depends(require_csrf),
) -> AuthContext:
    """Require authenticated write permission (blocks read-only staff)."""
    if auth.role == "readonly":
        raise AppError(
            status_code=403,
            code="insufficient_permissions",
            message="Read-only accounts cannot modify business records.",
        )
    return auth


def require_owner(
    auth: AuthContext = Depends(require_csrf),
) -> AuthContext:
    """Require owner/admin role and valid CSRF for sensitive operations."""
    if not is_owner_role(auth.role):
        raise AppError(
            status_code=403,
            code="owner_only",
            message="Only the shop owner can perform this action.",
        )
    return auth


def require_owner_auth(
    auth: AuthContext = Depends(require_auth),
) -> AuthContext:
    """Require owner/admin role on read-only security/audit endpoints."""
    if not is_owner_role(auth.role):
        raise AppError(
            status_code=403,
            code="owner_only",
            message="Only the shop owner can view this resource.",
        )
    return auth


def session_expires_iso(ttl_seconds: int) -> str:
    """Compute UTC expiration timestamp ISO string."""
    return utc_iso(utc_now_dt() + timedelta(seconds=ttl_seconds))
