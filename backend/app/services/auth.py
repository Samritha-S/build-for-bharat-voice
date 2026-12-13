"""Authentication service: shop registration, Argon2id login, and opaque sessions."""

import sqlite3
from typing import Any

from app.config import get_owner_step_up_ttl_seconds, get_session_ttl_seconds
from app.errors import AppError
from app.security import (
    dummy_verify_password,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    is_owner_role,
    session_expires_iso,
    utc_iso,
    validate_password_strength,
    validate_username,
    verify_password,
)


def _create_session_row(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    shop_id: int,
    grant_step_up: bool = False,
) -> tuple[str, str]:
    raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token)
    csrf_token = generate_csrf_token()
    now_str = utc_iso()
    expires_str = session_expires_iso(get_session_ttl_seconds())
    step_up_at = now_str if grant_step_up else None
    step_up_method = "password" if grant_step_up else None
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
            token_hash,
            user_id,
            shop_id,
            csrf_token,
            step_up_at,
            step_up_method,
            now_str,
            expires_str,
            now_str,
        ),
    )
    return raw_token, csrf_token


def purge_expired_sessions(conn: sqlite3.Connection) -> int:
    """Delete expired sessions from SQLite."""
    cur = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (utc_iso(),))
    return int(cur.rowcount)


def register_shop_owner(
    conn: sqlite3.Connection,
    *,
    shop_name: str,
    username: str,
    password: str,
    role: str = "owner",
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    """Create a new shop, its owner account (Argon2id), and an active session."""
    cleaned_shop = shop_name.strip()
    if not cleaned_shop or len(cleaned_shop) > 80:
        raise AppError(
            status_code=400,
            code="invalid_shop_name",
            message="Shop name must be between 1 and 80 characters.",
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
    shop_cur = conn.execute(
        "INSERT INTO shops (name, created_at) VALUES (?, ?)",
        (cleaned_shop, now_str),
    )
    shop_id = int(shop_cur.lastrowid)

    pw_hash = hash_password(password)
    try:
        user_cur = conn.execute(
            """
            INSERT INTO users (shop_id, username, password_hash, role, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (shop_id, cleaned_user, pw_hash, role, now_str),
        )
    except sqlite3.IntegrityError as exc:
        raise AppError(
            status_code=409,
            code="username_taken",
            message="Username is already registered.",
        ) from exc
    user_id = int(user_cur.lastrowid)

    conn.execute(
        """
        INSERT OR IGNORE INTO shop_security_settings (
            shop_id, owner_lock_enabled, require_staff_approval,
            voice_id_enabled, step_up_ttl_seconds, updated_at
        )
        VALUES (?, 1, 0, 0, ?, ?)
        """,
        (shop_id, get_owner_step_up_ttl_seconds(), now_str),
    )

    raw_token, csrf_token = _create_session_row(
        conn,
        user_id=user_id,
        shop_id=shop_id,
        grant_step_up=is_owner_role(role),
    )
    user_out = {"id": user_id, "username": cleaned_user, "role": role}
    shop_out = {"id": shop_id, "name": cleaned_shop}
    return user_out, shop_out, raw_token, csrf_token


def authenticate_user(
    conn: sqlite3.Connection,
    *,
    username: str,
    password: str,
    previous_session_token: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    """Verify credentials, prevent session fixation, and issue a fresh session."""
    cleaned_user = username.strip()
    row = conn.execute(
        """
        SELECT u.id, u.shop_id, u.username, u.password_hash, u.role, u.is_active,
               s.name AS shop_name
        FROM users u
        JOIN shops s ON s.id = u.shop_id
        WHERE lower(u.username) = lower(?)
        LIMIT 1
        """,
        (cleaned_user,),
    ).fetchone()

    if row is None:
        dummy_verify_password(password)
        raise AppError(
            status_code=401,
            code="invalid_credentials",
            message="Invalid username or password.",
        )

    if int(row["is_active"]) != 1 or not verify_password(str(row["password_hash"]), password):
        raise AppError(
            status_code=401,
            code="invalid_credentials",
            message="Invalid username or password.",
        )

    if previous_session_token:
        conn.execute(
            "DELETE FROM sessions WHERE id_hash = ?",
            (hash_session_token(previous_session_token),),
        )
    purge_expired_sessions(conn)

    user_id = int(row["id"])
    shop_id = int(row["shop_id"])
    user_role = str(row["role"])
    raw_token, csrf_token = _create_session_row(
        conn,
        user_id=user_id,
        shop_id=shop_id,
        grant_step_up=is_owner_role(user_role),
    )
    user_out = {
        "id": user_id,
        "username": str(row["username"]),
        "role": str(row["role"]),
    }
    shop_out = {
        "id": shop_id,
        "name": str(row["shop_name"]),
    }
    return user_out, shop_out, raw_token, csrf_token


def revoke_session(conn: sqlite3.Connection, raw_session_token: str | None) -> None:
    """Invalidate a server-side session immediately."""
    if not raw_session_token:
        return
    conn.execute(
        "DELETE FROM sessions WHERE id_hash = ?",
        (hash_session_token(raw_session_token),),
    )
