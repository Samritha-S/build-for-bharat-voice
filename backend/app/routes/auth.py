"""Route handlers for authentication and session lifecycle (/api/auth)."""

import logging
from typing import Any

from app.config import get_secure_cookies, get_session_ttl_seconds
from app.db import get_db
from app.errors import AppError
from app.schemas import LoginRequest, RegisterRequest
from app.security import (
    AuthContext,
    extract_session_token,
    get_client_ip,
    get_session_cookie_name,
    login_rate_limiter,
    require_auth,
    require_csrf,
)
from app.services.auth import (
    authenticate_user,
    enter_demo_shop,
    register_shop_owner,
    revoke_session,
)
from app.services.owner_lock import get_security_summary
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger("voice-khata.auth")
router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_session_cookie(response: JSONResponse, raw_token: str) -> None:
    secure = get_secure_cookies()
    response.set_cookie(
        key=get_session_cookie_name(),
        value=raw_token,
        max_age=get_session_ttl_seconds(),
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: JSONResponse) -> None:
    secure = get_secure_cookies()
    response.delete_cookie(
        key=get_session_cookie_name(),
        path="/",
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    if get_session_cookie_name() != "vk_session":
        response.delete_cookie(key="vk_session", path="/")


@router.post("/register")
def post_register(request: Request, payload: RegisterRequest) -> JSONResponse:
    """Register a new shop and owner account, issuing a secure session cookie."""
    client_ip = get_client_ip(request)
    allowed, retry_after = login_rate_limiter.check_and_record(
        f"reg:ip:{client_ip}", limit=10, window_seconds=300
    )
    if not allowed:
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Too many attempts. Try again in {retry_after} seconds.",
        )

    with get_db() as conn:
        user_out, shop_out, raw_token, csrf_token = register_shop_owner(
            conn,
            shop_name=payload.shop_name,
            username=payload.username,
            password=payload.password,
        )

    logger.info("Shop registered: shop_id=%s user_id=%s", shop_out["id"], user_out["id"])
    resp = JSONResponse(
        status_code=201,
        content={"user": user_out, "shop": shop_out, "csrf_token": csrf_token},
    )
    _set_session_cookie(resp, raw_token)
    return resp


@router.post("/login")
def post_login(request: Request, payload: LoginRequest) -> JSONResponse:
    """Authenticate an existing user with rate limiting and session regeneration."""
    client_ip = get_client_ip(request)
    uname_key = payload.username.strip().lower()

    ip_ok, ip_retry = login_rate_limiter.check_and_record(
        f"login:ip:{client_ip}", limit=10, window_seconds=300
    )
    if not ip_ok:
        logger.warning("Login rate-limited by IP")
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Too many login attempts. Try again in {ip_retry} seconds.",
        )

    user_ok, user_retry = login_rate_limiter.check_and_record(
        f"login:user:{uname_key}", limit=5, window_seconds=300
    )
    if not user_ok:
        logger.warning("Login rate-limited for username=%s", uname_key)
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Too many login attempts. Try again in {user_retry} seconds.",
        )

    prev_token = extract_session_token(request)
    with get_db() as conn:
        try:
            user_out, shop_out, raw_token, csrf_token = authenticate_user(
                conn,
                username=payload.username,
                password=payload.password,
                previous_session_token=prev_token,
            )
        except AppError:
            logger.warning("Failed login attempt for username=%s", uname_key)
            raise

    logger.info("User logged in: shop_id=%s user_id=%s", shop_out["id"], user_out["id"])
    resp = JSONResponse(
        status_code=200,
        content={"user": user_out, "shop": shop_out, "csrf_token": csrf_token},
    )
    _set_session_cookie(resp, raw_token)
    return resp


@router.post("/demo")
def post_demo_login(request: Request) -> JSONResponse:
    """Sign into the pre-seeded Demo Shop with sample data across all 5 modules."""
    client_ip = get_client_ip(request)
    allowed, retry_after = login_rate_limiter.check_and_record(
        f"demo:ip:{client_ip}", limit=20, window_seconds=300
    )
    if not allowed:
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Too many attempts. Try again in {retry_after} seconds.",
        )

    with get_db() as conn:
        user_out, shop_out, raw_token, csrf_token = enter_demo_shop(conn)

    logger.info("Demo shop entered: shop_id=%s user_id=%s", shop_out["id"], user_out["id"])
    resp = JSONResponse(
        status_code=200,
        content={"user": user_out, "shop": shop_out, "csrf_token": csrf_token},
    )
    _set_session_cookie(resp, raw_token)
    return resp


@router.post("/logout")
def post_logout(
    request: Request,
    auth: AuthContext = Depends(require_csrf),
) -> JSONResponse:
    """Revoke current server-side session and clear session cookie."""
    raw_token = extract_session_token(request)
    with get_db() as conn:
        revoke_session(conn, raw_token)

    logger.info("User logged out: shop_id=%s user_id=%s", auth.shop_id, auth.user_id)
    resp = JSONResponse(status_code=200, content={"logged_out": True})
    _clear_session_cookie(resp)
    return resp


@router.get("/me")
def get_me(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """Return current authenticated user, shop, CSRF token, and security summary."""
    with get_db() as conn:
        security = get_security_summary(conn, auth)
    return {
        "user": {
            "id": auth.user_id,
            "username": auth.username,
            "role": auth.role,
        },
        "shop": {
            "id": auth.shop_id,
            "name": auth.shop_name,
        },
        "csrf_token": auth.csrf_token,
        "security": security,
    }
