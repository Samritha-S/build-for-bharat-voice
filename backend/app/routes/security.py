"""Route handlers for Owner Lock, Passkeys, Staff RBAC, Approvals, and KHATA Voice ID."""

from typing import Any

from app.config import get_secure_cookies, get_session_ttl_seconds
from app.db import get_db
from app.errors import AppError
from app.schemas import (
    CreateStaffRequest,
    DecideApprovalRequest,
    PasskeyChallengeRequest,
    RegisterPasskeyRequest,
    StepUpVerifyRequest,
    UpdateSecuritySettingsRequest,
    UpdateStaffRequest,
    VoiceIdEnrolRequest,
    VoiceIdMatchRequest,
)
from app.security import (
    AuthContext,
    get_session_cookie_name,
    require_auth,
    require_csrf,
    require_owner,
    require_owner_auth,
    stepup_rate_limiter,
)
from app.services.owner_lock import (
    create_staff_user,
    create_webauthn_challenge,
    decide_pending_record,
    delete_owner_passkey,
    get_security_summary,
    list_pending_approvals,
    list_staff_users,
    lock_owner_session,
    register_owner_passkey,
    update_security_settings,
    update_staff_user,
    verify_owner_step_up,
)
from app.services.voice_id import (
    delete_owner_voice,
    enrol_owner_voice,
    match_speaker_attribution,
)
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/security", tags=["security"])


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


def _request_origin_and_rp(request: Request) -> tuple[str | None, str | None]:
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    rp_id = host.split(":")[0] if host else None
    return origin, rp_id


@router.get("/status")
def get_security_status(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """Return safe Owner Lock and Voice ID status for the current session and shop."""
    with get_db() as conn:
        return {"security": get_security_summary(conn, auth)}


@router.post("/lock")
def post_lock_owner(auth: AuthContext = Depends(require_owner)) -> dict[str, Any]:
    """Immediately clear owner step-up state on the active session."""
    with get_db() as conn:
        lock_owner_session(conn, auth)
        refreshed = AuthContext(
            session_id_hash=auth.session_id_hash,
            user_id=auth.user_id,
            shop_id=auth.shop_id,
            username=auth.username,
            shop_name=auth.shop_name,
            role=auth.role,
            csrf_token=auth.csrf_token,
            step_up_verified_at=None,
            step_up_method=None,
        )
        return {"locked": True, "security": get_security_summary(conn, refreshed)}


@router.post("/step-up")
def post_step_up(
    request: Request,
    payload: StepUpVerifyRequest,
    auth: AuthContext = Depends(require_owner),
) -> JSONResponse:
    """Verify owner step-up via passkey, PIN, or password and rotate the session."""
    ok, retry_after = stepup_rate_limiter.check_and_record(
        f"stepup:user:{auth.user_id}", limit=6, window_seconds=300
    )
    if not ok:
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Too many verification attempts. Try again in {retry_after} seconds.",
        )

    origin, rp_id = _request_origin_and_rp(request)
    with get_db() as conn:
        raw_token, new_csrf, summary = verify_owner_step_up(
            conn,
            auth,
            method=payload.method,
            secret_value=payload.secret,
            credential_id=payload.credential_id,
            client_data_b64=payload.client_data_b64,
            authenticator_data_b64=payload.authenticator_data_b64,
            signature_b64=payload.signature_b64,
            expected_origin=origin,
            expected_rp_id=rp_id,
        )

    resp = JSONResponse(
        status_code=200,
        content={"verified": True, "csrf_token": new_csrf, "security": summary},
    )
    _set_session_cookie(resp, raw_token)
    return resp


@router.post("/passkeys/challenge")
def post_passkey_challenge(
    payload: PasskeyChallengeRequest,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Issue a one-time WebAuthn challenge for passkey registration or step-up."""
    with get_db() as conn:
        return create_webauthn_challenge(conn, auth, purpose=payload.purpose)


@router.post("/passkeys/register")
def post_register_passkey(
    request: Request,
    payload: RegisterPasskeyRequest,
    auth: AuthContext = Depends(require_owner),
) -> JSONResponse:
    """Register an owner passkey public key for step-up authentication."""
    origin, _ = _request_origin_and_rp(request)
    with get_db() as conn:
        pk = register_owner_passkey(
            conn,
            auth,
            credential_id=payload.credential_id,
            client_data_b64=payload.client_data_b64,
            public_key_spki_b64=payload.public_key_spki_b64,
            label=payload.label,
            expected_origin=origin,
        )
    return JSONResponse(status_code=201, content={"passkey": pk})


@router.delete("/passkeys/{passkey_id}")
def delete_passkey(
    passkey_id: int,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Remove an owner passkey."""
    with get_db() as conn:
        return delete_owner_passkey(conn, auth, passkey_id=passkey_id)


@router.patch("/settings")
def patch_security_settings(
    payload: UpdateSecuritySettingsRequest,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Update Owner Lock settings or Owner PIN (requires fresh owner step-up)."""
    with get_db() as conn:
        updated = update_security_settings(
            conn,
            auth,
            owner_lock_enabled=payload.owner_lock_enabled,
            require_staff_approval=payload.require_staff_approval,
            step_up_ttl_seconds=payload.step_up_ttl_seconds,
            owner_pin=payload.owner_pin,
            clear_owner_pin=payload.clear_owner_pin,
        )
        return {"settings": updated, "security": get_security_summary(conn, auth)}


@router.get("/staff")
def get_staff(auth: AuthContext = Depends(require_owner_auth)) -> dict[str, Any]:
    """List shop accounts for owner management."""
    with get_db() as conn:
        return {"accounts": list_staff_users(conn, auth.shop_id)}


@router.post("/staff")
def post_staff(
    payload: CreateStaffRequest,
    auth: AuthContext = Depends(require_owner),
) -> JSONResponse:
    """Create a staff or read-only account for the authenticated owner's shop."""
    with get_db() as conn:
        account = create_staff_user(
            conn,
            auth,
            username=payload.username,
            password=payload.password,
            role=payload.role,
        )
    return JSONResponse(status_code=201, content={"account": account})


@router.patch("/staff/{user_id}")
def patch_staff(
    user_id: int,
    payload: UpdateStaffRequest,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Update a staff account's role or active status (revokes sessions on downgrade)."""
    with get_db() as conn:
        account = update_staff_user(
            conn,
            auth,
            target_user_id=user_id,
            role=payload.role,
            is_active=payload.is_active,
        )
        return {"account": account}


@router.get("/approvals")
def get_approvals(auth: AuthContext = Depends(require_owner_auth)) -> dict[str, Any]:
    """List staff-created records awaiting owner approval."""
    with get_db() as conn:
        return {"approvals": list_pending_approvals(conn, auth.shop_id)}


@router.post("/approvals/{module}/{record_id}")
def post_decide_approval(
    module: str,
    record_id: int,
    payload: DecideApprovalRequest,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Approve or reject a staff-created draft record."""
    with get_db() as conn:
        return decide_pending_record(
            conn,
            auth,
            module=module,
            record_id=record_id,
            decision=payload.decision,
            reason=payload.reason,
        )


@router.post("/voice-id/enrol")
def post_voice_id_enrol(
    payload: VoiceIdEnrolRequest,
    auth: AuthContext = Depends(require_owner),
) -> dict[str, Any]:
    """Enrol the owner's encrypted voice template after explicit opt-in consent."""
    with get_db() as conn:
        res = enrol_owner_voice(
            conn,
            auth,
            samples=payload.samples,
            consent_accepted=payload.consent_accepted,
            consent_version=payload.consent_version,
        )
        return {"voice_id": res, "security": get_security_summary(conn, auth)}


@router.delete("/voice-id")
def delete_voice_id(auth: AuthContext = Depends(require_owner)) -> dict[str, Any]:
    """Delete the shop's Voice ID template and disable speaker attribution."""
    with get_db() as conn:
        res = delete_owner_voice(conn, auth)
        return {"voice_id": res, "security": get_security_summary(conn, auth)}


@router.post("/voice-id/match")
def post_voice_id_match(
    payload: VoiceIdMatchRequest,
    auth: AuthContext = Depends(require_csrf),
) -> dict[str, Any]:
    """Compute non-authoritative speaker attribution state for a voice utterance."""
    with get_db() as conn:
        return match_speaker_attribution(
            conn,
            shop_id=auth.shop_id,
            sample=payload.sample,
            duration_ms=payload.duration_ms,
            snr_db=payload.snr_db,
        )
