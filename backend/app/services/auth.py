"""Authentication service: shop registration, Argon2id login, and opaque sessions."""

import json
import logging
import os
import secrets
import sqlite3
from typing import Any

from datetime import timedelta

from app.config import (
    get_owner_step_up_ttl_seconds,
    get_session_ttl_seconds,
    is_serverless_stateless_sessions,
)
from app.errors import AppError
from app.security import (
    create_signed_session_token,
    dummy_verify_password,
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    is_owner_role,
    utc_iso,
    utc_now_dt,
    validate_password_strength,
    validate_username,
    verify_password,
)
from app.services.seed import seed_demo_data

logger = logging.getLogger("voice-khata.auth")


def _create_session_row(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    shop_id: int,
    grant_step_up: bool = False,
) -> tuple[str, str]:
    ttl_seconds = get_session_ttl_seconds()
    csrf_token = generate_csrf_token()
    now_dt = utc_now_dt()
    now_str = utc_iso(now_dt)
    expires_dt = now_dt + timedelta(seconds=ttl_seconds)
    expires_str = utc_iso(expires_dt)
    step_up_at = now_str if grant_step_up else None
    step_up_method = "password" if grant_step_up else None
    if is_serverless_stateless_sessions():
        acct = conn.execute(
            """
            SELECT u.username, u.role, s.name AS shop_name
            FROM users u
            JOIN shops s ON s.id = u.shop_id
            WHERE u.id = ? AND u.shop_id = ?
            LIMIT 1
            """,
            (user_id, shop_id),
        ).fetchone()
        if acct is not None:
            raw_token = create_signed_session_token(
                user_id=user_id,
                shop_id=shop_id,
                username=str(acct["username"]),
                shop_name=str(acct["shop_name"]),
                role=str(acct["role"]),
                csrf_token=csrf_token,
                expires_at_ts=int(expires_dt.timestamp()),
                step_up_verified_at=step_up_at,
                step_up_method=step_up_method,
            )
        else:
            raw_token = generate_session_token()
    else:
        raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token)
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


def _create_shop_owner_records(
    conn: sqlite3.Connection,
    *,
    shop_name: str,
    username: str,
    password: str,
    role: str = "owner",
    enforce_password_policy: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    cleaned_shop = shop_name.strip()
    if not cleaned_shop or len(cleaned_shop) > 80:
        raise AppError(
            status_code=400,
            code="invalid_shop_name",
            message="Shop name must be between 1 and 80 characters.",
        )

    cleaned_user = validate_username(username)
    if enforce_password_policy:
        validate_password_strength(password)
    elif not password or len(password) > 128:
        raise AppError(
            status_code=400,
            code="weak_password",
            message="Password must be between 1 and 128 characters.",
        )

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
    return {"id": user_id, "username": cleaned_user, "role": role}, {
        "id": shop_id,
        "name": cleaned_shop,
    }


def register_shop_owner(
    conn: sqlite3.Connection,
    *,
    shop_name: str,
    username: str,
    password: str,
    role: str = "owner",
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    """Create a new shop, its owner account (Argon2id), and an active session."""
    user_out, shop_out = _create_shop_owner_records(
        conn,
        shop_name=shop_name,
        username=username,
        password=password,
        role=role,
    )
    raw_token, csrf_token = _create_session_row(
        conn,
        user_id=user_out["id"],
        shop_id=shop_out["id"],
        grant_step_up=is_owner_role(role),
    )
    return user_out, shop_out, raw_token, csrf_token


def ensure_bootstrap_accounts(conn: sqlite3.Connection) -> int:
    """Create idempotent owner account(s) from env vars on cold start without dummy sessions."""
    specs: list[dict[str, Any]] = []

    single_user = os.getenv("BOOTSTRAP_SHOP_USERNAME", "").strip()
    single_pass = os.getenv("BOOTSTRAP_SHOP_PASSWORD", "")
    if single_user and single_pass:
        seed_flag = os.getenv("BOOTSTRAP_SEED_DEMO", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        specs.append(
            {
                "shop_name": os.getenv("BOOTSTRAP_SHOP_NAME", "Demo Kirana").strip() or "Demo Kirana",
                "username": single_user,
                "password": single_pass,
                "seed_demo": seed_flag,
            }
        )

    raw_json = os.getenv("BOOTSTRAP_ACCOUNTS_JSON", "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict):
                        specs.append(item)
            else:
                logger.warning("BOOTSTRAP_ACCOUNTS_JSON must be a JSON list; ignoring.")
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in BOOTSTRAP_ACCOUNTS_JSON; skipping multi-account bootstrap.")

    created = 0
    for spec in specs:
        uname = str(spec.get("username") or "").strip()
        pw = str(spec.get("password") or "")
        sname = str(spec.get("shop_name") or "Demo Kirana").strip() or "Demo Kirana"
        should_seed = bool(spec.get("seed_demo", False))
        if not uname or not pw:
            continue
        if conn.execute("SELECT id FROM users WHERE lower(username) = lower(?)", (uname,)).fetchone():
            continue
        try:
            _, shop_out = _create_shop_owner_records(
                conn,
                shop_name=sname,
                username=uname,
                password=pw,
                role="owner",
                enforce_password_policy=False,
            )
            if should_seed:
                seed_demo_data(conn, shop_id=shop_out["id"], reset=False)
            created += 1
        except AppError as exc:
            logger.warning("Skipped bootstrap account %s: %s", uname, exc.code)
    return created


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


def enter_demo_shop(
    conn: sqlite3.Connection,
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    """Ensure the demo shop exists with all 5 modules seeded, and issue a real session."""
    demo_username = os.getenv("BOOTSTRAP_SHOP_USERNAME", "demo_shop").strip() or "demo_shop"
    demo_shop_name = os.getenv("BOOTSTRAP_SHOP_NAME", "Demo Kirana").strip() or "Demo Kirana"

    row = conn.execute(
        """
        SELECT u.id, u.shop_id, u.username, u.role, s.name AS shop_name
        FROM users u
        JOIN shops s ON s.id = u.shop_id
        WHERE lower(u.username) = lower(?)
        LIMIT 1
        """,
        (demo_username,),
    ).fetchone()

    if row is None:
        demo_pw = os.getenv("BOOTSTRAP_SHOP_PASSWORD", "") or secrets.token_urlsafe(24)
        user_out, shop_out = _create_shop_owner_records(
            conn,
            shop_name=demo_shop_name,
            username=demo_username,
            password=demo_pw,
            role="owner",
            enforce_password_policy=False,
        )
        user_id = int(user_out["id"])
        shop_id = int(shop_out["id"])
        user_role = str(user_out["role"])
    else:
        user_id = int(row["id"])
        shop_id = int(row["shop_id"])
        user_role = str(row["role"])
        user_out = {"id": user_id, "username": str(row["username"]), "role": user_role}
        shop_out = {"id": shop_id, "name": str(row["shop_name"])}

    seed_demo_data(conn, shop_id=shop_id, reset=False)
    purge_expired_sessions(conn)
    raw_token, csrf_token = _create_session_row(
        conn,
        user_id=user_id,
        shop_id=shop_id,
        grant_step_up=is_owner_role(user_role),
    )
    return user_out, shop_out, raw_token, csrf_token
