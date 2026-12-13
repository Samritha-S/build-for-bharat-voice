"""Sarvam AI Speech-to-Text (Saaras v4) integration with validation and idempotency."""

from __future__ import annotations

import io
import json
import logging
import math
import struct
import threading
import time
import wave
from pathlib import Path
from typing import Any

import httpx
from app.config import (
    get_max_voice_audio_bytes,
    get_max_voice_duration_seconds,
    get_sarvam_api_key,
    get_sarvam_default_mode,
    get_sarvam_stt_model,
    get_sarvam_stt_url,
    get_sarvam_timeout_seconds,
)
from app.errors import AppError
from app.languages import (
    get_language_entry,
    normalize_language_code,
    resolve_provider_language_code,
    validate_stt_language,
)
from app.services.voice.provider_config import (
    ALLOWED_AUDIO_EXTENSIONS,
    ALLOWED_AUDIO_MIME_TYPES,
    SARVAM_MODES,
)

logger = logging.getLogger("voice-khata.stt")

_IDEMPOTENCY_TTL_SECONDS = 120.0
_cache_lock = threading.Lock()
_transcribe_cache: dict[tuple[int, str], tuple[float, dict[str, Any]]] = {}


def clear_stt_idempotency_cache() -> None:
    """Reset the in-memory STT idempotency cache (used in tests)."""
    with _cache_lock:
        _transcribe_cache.clear()


def _get_cached_result(shop_id: int, client_request_id: str | None) -> dict[str, Any] | None:
    if not client_request_id:
        return None
    now = time.monotonic()
    with _cache_lock:
        expired = [k for k, (exp, _) in _transcribe_cache.items() if exp <= now]
        for k in expired:
            _transcribe_cache.pop(k, None)
        hit = _transcribe_cache.get((shop_id, client_request_id))
        if hit:
            return dict(hit[1])
    return None


def _store_cached_result(
    shop_id: int,
    client_request_id: str | None,
    payload: dict[str, Any],
) -> None:
    if not client_request_id:
        return
    with _cache_lock:
        _transcribe_cache[(shop_id, client_request_id)] = (
            time.monotonic() + _IDEMPOTENCY_TTL_SECONDS,
            dict(payload),
        )


def _normalize_mime_type(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _inspect_wav_duration_seconds(audio_bytes: bytes) -> float | None:
    if len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return frames / float(rate)
    except Exception:
        return None
    return None


def _inspect_wav_quality(audio_bytes: bytes) -> dict[str, float] | None:
    """Compute safe numeric RMS, peak, and silence ratio for PCM WAV audio (no content logged)."""
    if len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            sampwidth = wf.getsampwidth()
            nframes = wf.getnframes()
            if sampwidth != 2 or nframes <= 0:
                return None
            raw = wf.readframes(nframes)
        count = len(raw) // 2
        if count <= 0:
            return None
        samples = struct.unpack(f"<{count}h", raw[: count * 2])
        peak = max(abs(x) for x in samples) / 32768.0
        rms = math.sqrt(sum(x * x for x in samples) / count) / 32768.0
        silent = sum(1 for x in samples if abs(x) < 164)  # < ~0.005 amplitude
        return {
            "wav_rms": round(rms, 5),
            "wav_peak": round(peak, 5),
            "wav_silence_ratio": round(silent / float(count), 3),
        }
    except Exception:
        return None


def validate_audio_payload(
    *,
    audio_bytes: bytes,
    content_type: str | None,
    filename: str | None,
    reported_duration: float | None = None,
) -> tuple[str, str]:
    """Validate audio size, MIME/extension, non-empty content, and <= 30s limit."""
    if not audio_bytes or len(audio_bytes) < 128:
        raise AppError(
            status_code=400,
            code="empty_audio",
            message="Recorded audio is empty or too short.",
        )

    max_bytes = get_max_voice_audio_bytes()
    if len(audio_bytes) > max_bytes:
        raise AppError(
            status_code=413,
            code="audio_too_large",
            message="Recorded audio exceeds the maximum allowed upload size.",
        )

    clean_mime = _normalize_mime_type(content_type)
    ext = Path(filename or "recording.webm").suffix.lower()
    if clean_mime and clean_mime not in ALLOWED_AUDIO_MIME_TYPES:
        raise AppError(
            status_code=400,
            code="invalid_audio_type",
            message="Unsupported audio format. Please record audio using a supported codec.",
        )
    if not clean_mime and ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise AppError(
            status_code=400,
            code="invalid_audio_type",
            message="Unsupported audio file extension.",
        )

    max_duration = get_max_voice_duration_seconds()
    if reported_duration is not None and reported_duration > max_duration + 0.5:
        raise AppError(
            status_code=400,
            code="audio_too_long",
            message=f"Recording exceeds the {int(max_duration)}-second limit.",
        )

    wav_duration = _inspect_wav_duration_seconds(audio_bytes)
    if wav_duration is not None and wav_duration > max_duration + 0.5:
        raise AppError(
            status_code=400,
            code="audio_too_long",
            message=f"Recording exceeds the {int(max_duration)}-second limit.",
        )

    safe_name = Path(filename or f"voice{ext or '.webm'}").name or "voice.webm"
    resolved_mime = clean_mime or "audio/webm"
    return safe_name, resolved_mime


async def transcribe_audio_with_sarvam(
    *,
    audio_bytes: bytes,
    content_type: str | None,
    filename: str | None,
    language: str = "en-IN",
    mode: str | None = None,
    keyterms: list[str] | None = None,
    shop_id: int,
    client_request_id: str | None = None,
    reported_duration: float | None = None,
    audio_diagnostics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Transcribe a short voice command via Sarvam AI Saaras v4 without retaining audio."""
    cached = _get_cached_result(shop_id, client_request_id)
    if cached is not None:
        return {**cached, "deduplicated": True}

    safe_name, clean_mime = validate_audio_payload(
        audio_bytes=audio_bytes,
        content_type=content_type,
        filename=filename,
        reported_duration=reported_duration,
    )

    subscription_key = get_sarvam_api_key()
    if not subscription_key:
        raise AppError(
            status_code=503,
            code="stt_not_configured",
            message="Speech-to-text service is not configured on the server.",
        )

    try:
        canonical_lang = validate_stt_language(language)
    except ValueError as exc:
        raise AppError(
            status_code=400,
            code="invalid_language",
            message=str(exc),
        ) from exc

    entry = get_language_entry(canonical_lang) if canonical_lang != "unknown" else None
    env_mode = get_sarvam_default_mode()
    default_mode = (
        env_mode
        if mode is None and env_mode != "transcribe"
        else (entry.stt_default_mode if entry and mode is None else env_mode)
    )
    chosen_mode = (mode or default_mode).strip().lower()
    if chosen_mode not in SARVAM_MODES:
        raise AppError(
            status_code=400,
            code="invalid_stt_mode",
            message="Unsupported transcription mode.",
        )

    lang_code = resolve_provider_language_code(
        canonical_lang, provider="sarvam", endpoint="rest"
    )
    model_id = get_sarvam_stt_model()
    url = get_sarvam_stt_url()
    timeout_s = get_sarvam_timeout_seconds()

    form_data: dict[str, str] = {
        "model": model_id,
        "language_code": lang_code,
        "mode": chosen_mode,
    }
    cleaned_terms = [t.strip()[:64] for t in (keyterms or []) if t and t.strip()][:50]
    if cleaned_terms:
        form_data["keyterms"] = json.dumps(cleaned_terms, ensure_ascii=False)

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s)) as client:
            response = await client.post(
                url,
                headers={"api-subscription-key": subscription_key},
                data=form_data,
                files={"file": (safe_name, audio_bytes, clean_mime)},
            )
    except httpx.TimeoutException as exc:
        logger.warning("Sarvam STT request timed out: shop_id=%s", shop_id)
        raise AppError(
            status_code=504,
            code="stt_timeout",
            message="Speech recognition timed out. Please try again or type your entry.",
        ) from exc
    except httpx.HTTPError as exc:
        logger.warning("Sarvam STT network failure: shop_id=%s err=%s", shop_id, type(exc).__name__)
        raise AppError(
            status_code=503,
            code="stt_unavailable",
            message="Speech recognition service is temporarily unreachable.",
        ) from exc

    latency_ms = int((time.perf_counter() - t0) * 1000)

    if response.status_code in {401, 403}:
        logger.error("Sarvam STT authentication error status=%s", response.status_code)
        raise AppError(
            status_code=502,
            code="stt_auth_failed",
            message="Speech recognition credentials were rejected by the provider.",
        )
    if response.status_code == 429:
        logger.warning("Sarvam STT rate-limited: shop_id=%s", shop_id)
        raise AppError(
            status_code=429,
            code="stt_rate_limited",
            message="Speech recognition is busy right now. Please wait a moment and retry.",
        )
    if response.status_code >= 400:
        logger.warning(
            "Sarvam STT error: shop_id=%s status=%s",
            shop_id,
            response.status_code,
        )
        raise AppError(
            status_code=503,
            code="stt_unavailable",
            message="Speech recognition could not process that audio. Try again or type.",
        )

    try:
        body = response.json()
    except ValueError as exc:
        logger.warning("Sarvam STT non-JSON response: shop_id=%s status=%s", shop_id, response.status_code)
        raise AppError(
            status_code=502,
            code="stt_parse_error",
            message="Received an invalid response from the speech recognition provider.",
        ) from exc

    if not isinstance(body, dict) or "transcript" not in body:
        logger.warning("Sarvam STT unexpected JSON shape: shop_id=%s", shop_id)
        raise AppError(
            status_code=502,
            code="stt_parse_error",
            message="Received an unexpected response from the speech recognition provider.",
        )

    transcript = str(body.get("transcript") or "").strip()
    raw_detected_lang = str(body.get("language_code") or lang_code).strip() or lang_code
    try:
        detected_lang = normalize_language_code(raw_detected_lang, allow_unknown=True)
    except ValueError:
        detected_lang = canonical_lang
    raw_conf = body.get("language_probability", body.get("language_confidence"))
    conf = float(raw_conf) if isinstance(raw_conf, (int, float)) else None
    req_id = str(body.get("request_id") or "")

    wav_q = _inspect_wav_quality(audio_bytes) or {}
    diag = audio_diagnostics or {}
    snr_log = diag.get("snrEstimateDb", "-")
    peak_log = wav_q.get("wav_peak", diag.get("peakAmplitude", "-"))
    sil_log = wav_q.get("wav_silence_ratio", diag.get("silenceRatio", "-"))

    logger.info(
        "Sarvam STT ok: shop_id=%s model=%s mode=%s lang=%s detected=%s bytes=%s mime=%s transcript_len=%s status=%s peak=%s silence=%s snr_db=%s latency_ms=%s",
        shop_id,
        model_id,
        chosen_mode,
        lang_code,
        detected_lang,
        len(audio_bytes),
        clean_mime,
        len(transcript),
        "ok" if transcript else "empty_transcript",
        peak_log,
        sil_log,
        snr_log,
        latency_ms,
    )

    result: dict[str, Any] = {
        "transcript": transcript,
        "detected_language": detected_lang,
        "language_confidence": conf,
        "request_id": req_id,
        "provider_status": "ok" if transcript else "empty_transcript",
        "provider": "sarvam",
        "mode": chosen_mode,
        "model": model_id,
        "latency_ms": latency_ms,
        "deduplicated": False,
    }
    _store_cached_result(shop_id, client_request_id, result)
    return result
