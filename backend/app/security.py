"""Authentication, Argon2id password hashing, session/CSRF checks, and rate limiting."""

import hashlib
import hmac
import math
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.config import get_secure_cookies, get_trust_proxy_headers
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

        if row is None or int(row["is_active"]) != 1:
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
