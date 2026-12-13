"""Sarvam AI Speech-to-Text (Saaras v4) integration with validation and idempotency."""

from __future__ import annotations

import io
import json
import logging
import math
import re
import struct
import threading
import time
import wave
from pathlib import Path
from typing import Any

import httpx
from app.config import (
    get_elevenlabs_api_key,
    get_elevenlabs_stt_model,
    get_elevenlabs_stt_url,
    get_elevenlabs_timeout_seconds,
    get_max_voice_audio_bytes,
    get_max_voice_duration_seconds,
    get_sarvam_api_key,
    get_sarvam_default_mode,
    get_sarvam_stt_model,
    get_sarvam_stt_url,
    get_sarvam_timeout_seconds,
    get_stt_fallback_enabled,
)
from app.errors import AppError
from app.languages import (
    get_elevenlabs_stt_code,
    get_language_entry,
    map_iso639_3_to_bcp47,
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


_PURE_AUDIO_EVENT_TAG_RE = re.compile(r"^\s*(?:[\(\[][^\)\]]+[\)\]]\s*)+$")


def enhance_wav_for_stt(audio_bytes: bytes) -> tuple[bytes, dict[str, float]] | None:
    """Apply speech-preserving rumble filtering, silence trimming, and peak-safe RMS boost to PCM WAV.

    Returns `(enhanced_wav_bytes, safe_numeric_metrics)` or `None` for non-WAV/unusable input.
    """
    if len(audio_bytes) < 44 or audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            if sampwidth != 2 or nchannels < 1 or framerate <= 0 or nframes <= 0:
                return None
            raw = wf.readframes(nframes)
    except Exception:
        return None

    total_ints = len(raw) // 2
    if total_ints < nchannels:
        return None
    unpacked = struct.unpack(f"<{total_ints}h", raw[: total_ints * 2])
    if nchannels == 1:
        samples = [x / 32768.0 for x in unpacked]
    else:
        usable_frames = total_ints // nchannels
        samples = [
            sum(unpacked[i * nchannels + ch] for ch in range(nchannels)) / (32768.0 * nchannels)
            for i in range(usable_frames)
        ]

    if not samples:
        return None

    orig_dur = len(samples) / float(framerate)
    orig_rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    orig_silent = sum(1 for s in samples if abs(s) < 0.005) / float(len(samples))

    # 1. Gentle 1st-order 85 Hz high-pass filter to attenuate AC/fan hum & mic thump
    rc = 1.0 / (2.0 * math.pi * 85.0)
    dt = 1.0 / float(framerate)
    alpha = rc / (rc + dt)
    hp = [0.0] * len(samples)
    prev_x = samples[0]
    prev_y = 0.0
    for i, x in enumerate(samples):
        y = alpha * (prev_y + x - prev_x)
        hp[i] = y
        prev_x = x
        prev_y = y

    # 2. Trim long leading/trailing silence conservatively so transient clicks cannot chop speech
    trimmed = hp
    if orig_dur > 1.5:
        frame_len = max(1, int(framerate * 0.02))
        frame_rms: list[float] = []
        for start in range(0, len(hp), frame_len):
            seg = hp[start : start + frame_len]
            frame_rms.append(math.sqrt(sum(v * v for v in seg) / max(1, len(seg))))
        sorted_r = sorted(frame_rms)
        floor = sorted_r[min(len(sorted_r) - 1, int(len(sorted_r) * 0.15))] if sorted_r else 0.002
        if floor < 0.025 and len(frame_rms) >= 2:
            thresh = min(0.035, max(0.012, floor * 1.8))
            active_runs = [
                i
                for i in range(len(frame_rms) - 1)
                if frame_rms[i] >= thresh and frame_rms[i + 1] >= thresh
            ]
            if active_runs:
                pad_frames = 30  # 600 ms
                f_start = max(0, active_runs[0] - pad_frames)
                f_end = min(len(frame_rms), active_runs[-1] + 2 + pad_frames)
                cand = hp[f_start * frame_len : f_end * frame_len]
                min_keep = int(framerate * min(orig_dur, 1.5))
                full_energy = sum(v * v for v in hp)
                cand_energy = sum(v * v for v in cand)
                if len(cand) >= min_keep and (full_energy == 0.0 or cand_energy >= 0.60 * full_energy):
                    trimmed = cand

    # 3. Gentle peak-safe RMS gain normalization (target ~0.12 RMS, max 6x gain, peak <= 0.92)
    t_rms = math.sqrt(sum(v * v for v in trimmed) / max(1, len(trimmed)))
    gain = min(6.0, max(1.0, 0.12 / t_rms)) if t_rms > 0.002 else 1.0
    max_abs = max((abs(v) for v in trimmed), default=0.0)
    if max_abs * gain > 0.92 and max_abs > 0.0:
        gain = max(1.0, min(gain, 0.92 / max_abs))
    enhanced = [max(-0.98, min(0.98, v * gain)) for v in trimmed]

    enh_dur = len(enhanced) / float(framerate)
    enh_rms = math.sqrt(sum(v * v for v in enhanced) / max(1, len(enhanced)))
    enh_silent = sum(1 for v in enhanced if abs(v) < 0.005) / float(len(enhanced))

    ints = [max(-32768, min(32767, int(round(v * 32767.0)))) for v in enhanced]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(framerate)
        wf.writeframes(struct.pack(f"<{len(ints)}h", *ints))

    metrics = {
        "orig_dur": round(orig_dur, 2),
        "enh_dur": round(enh_dur, 2),
        "orig_rms": round(orig_rms, 5),
        "enh_rms": round(enh_rms, 5),
        "orig_silence": round(orig_silent, 3),
        "enh_silence": round(enh_silent, 3),
    }
    return buf.getvalue(), metrics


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
        "fallback_used": False,
        "fallback_reason": None,
    }
    _store_cached_result(shop_id, client_request_id, result)
    return result


async def transcribe_audio_with_elevenlabs(
    *,
    audio_bytes: bytes,
    content_type: str | None,
    filename: str | None,
    language: str = "en-IN",
    mode: str | None = None,
    shop_id: int,
    reported_duration: float | None = None,
) -> dict[str, Any]:
    """Transcribe a short voice command via ElevenLabs Scribe STT (verified languages only)."""
    safe_name, clean_mime = validate_audio_payload(
        audio_bytes=audio_bytes,
        content_type=content_type,
        filename=filename,
        reported_duration=reported_duration,
    )

    eleven_key = get_elevenlabs_api_key()
    if not eleven_key:
        raise AppError(
            status_code=503,
            code="stt_not_configured",
            message="ElevenLabs speech-to-text service is not configured on the server.",
        )

    try:
        canonical_lang = validate_stt_language(language)
    except ValueError as exc:
        raise AppError(
            status_code=400,
            code="invalid_language",
            message=str(exc),
        ) from exc

    iso_code: str | None = None
    if canonical_lang != "unknown":
        iso_code = get_elevenlabs_stt_code(canonical_lang)
        if not iso_code:
            raise AppError(
                status_code=400,
                code="stt_language_unsupported",
                message=f"ElevenLabs Scribe is not verified for language {canonical_lang}.",
            )

    model_id = get_elevenlabs_stt_model()
    url = get_elevenlabs_stt_url()
    timeout_s = get_elevenlabs_timeout_seconds()
    form_data: dict[str, str] = {
        "model_id": model_id,
        "tag_audio_events": "false",
    }
    if iso_code:
        form_data["language_code"] = iso_code

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s)) as client:
            response = await client.post(
                url,
                headers={"xi-api-key": eleven_key},
                data=form_data,
                files={"file": (safe_name, audio_bytes, clean_mime)},
            )
    except httpx.TimeoutException as exc:
        logger.warning("ElevenLabs STT request timed out: shop_id=%s", shop_id)
        raise AppError(
            status_code=504,
            code="stt_timeout",
            message="Speech recognition timed out. Please try again or type your entry.",
        ) from exc
    except httpx.HTTPError as exc:
        logger.warning("ElevenLabs STT network failure: shop_id=%s err=%s", shop_id, type(exc).__name__)
        raise AppError(
            status_code=503,
            code="stt_unavailable",
            message="Speech recognition service is temporarily unreachable.",
        ) from exc

    latency_ms = int((time.perf_counter() - t0) * 1000)

    if response.status_code in {401, 403}:
        logger.error("ElevenLabs STT authentication error status=%s", response.status_code)
        raise AppError(
            status_code=502,
            code="stt_auth_failed",
            message="ElevenLabs speech recognition credentials were rejected.",
        )
    if response.status_code == 429:
        logger.warning("ElevenLabs STT rate-limited: shop_id=%s", shop_id)
        raise AppError(
            status_code=429,
            code="stt_rate_limited",
            message="Speech recognition is busy right now. Please wait a moment and retry.",
        )
    if response.status_code >= 400:
        logger.warning("ElevenLabs STT error: shop_id=%s status=%s", shop_id, response.status_code)
        raise AppError(
            status_code=503,
            code="stt_unavailable",
            message="Secondary speech recognition could not process that audio.",
        )

    try:
        body = response.json()
    except ValueError as exc:
        logger.warning("ElevenLabs STT non-JSON response: shop_id=%s status=%s", shop_id, response.status_code)
        raise AppError(
            status_code=502,
            code="stt_parse_error",
            message="Received an invalid response from secondary speech recognition.",
        ) from exc

    if not isinstance(body, dict) or ("text" not in body and "transcript" not in body):
        logger.warning("ElevenLabs STT unexpected JSON shape: shop_id=%s", shop_id)
        raise AppError(
            status_code=502,
            code="stt_parse_error",
            message="Received an unexpected response from secondary speech recognition.",
        )

    transcript = str(body.get("text") or body.get("transcript") or "").strip()
    if transcript and _PURE_AUDIO_EVENT_TAG_RE.match(transcript):
        transcript = ""
    raw_detected = str(body.get("language_code") or "").strip()
    mapped = map_iso639_3_to_bcp47(raw_detected) if raw_detected else None
    if mapped:
        detected_lang = mapped
    elif raw_detected:
        try:
            detected_lang = normalize_language_code(raw_detected, allow_unknown=True)
        except ValueError:
            detected_lang = canonical_lang if canonical_lang != "unknown" else "en-IN"
    else:
        detected_lang = canonical_lang if canonical_lang != "unknown" else "en-IN"

    raw_conf = body.get("language_probability", body.get("language_confidence"))
    conf = float(raw_conf) if isinstance(raw_conf, (int, float)) else None
    req_id = str(body.get("transcription_id") or body.get("request_id") or "")

    logger.info(
        "ElevenLabs STT ok: shop_id=%s model=%s lang=%s detected=%s bytes=%s mime=%s transcript_len=%s status=%s latency_ms=%s",
        shop_id,
        model_id,
        iso_code or "auto",
        detected_lang,
        len(audio_bytes),
        clean_mime,
        len(transcript),
        "ok" if transcript else "empty_transcript",
        latency_ms,
    )

    return {
        "transcript": transcript,
        "detected_language": detected_lang,
        "language_confidence": conf,
        "request_id": req_id,
        "provider_status": "ok" if transcript else "empty_transcript",
        "provider": "elevenlabs",
        "mode": (mode or "transcribe").strip().lower(),
        "model": model_id,
        "latency_ms": latency_ms,
        "deduplicated": False,
        "fallback_used": False,
        "fallback_reason": None,
    }


_RECOVERABLE_STT_FALLBACK_CODES = {
    "stt_not_configured",
    "stt_timeout",
    "stt_unavailable",
    "stt_rate_limited",
}


def _is_elevenlabs_stt_eligible(canonical_lang: str) -> bool:
    if not get_stt_fallback_enabled() or not get_elevenlabs_api_key():
        return False
    if canonical_lang == "unknown":
        return True
    return get_elevenlabs_stt_code(canonical_lang) is not None


async def transcribe_audio(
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
    """Central STT router: Sarvam Saaras v4 primary, verified ElevenLabs Scribe fallback."""
    cached = _get_cached_result(shop_id, client_request_id)
    if cached is not None:
        return {**cached, "deduplicated": True}

    validate_audio_payload(
        audio_bytes=audio_bytes,
        content_type=content_type,
        filename=filename,
        reported_duration=reported_duration,
    )

    try:
        canonical_lang = validate_stt_language(language)
    except ValueError as exc:
        raise AppError(
            status_code=400,
            code="invalid_language",
            message=str(exc),
        ) from exc

    sarvam_res: dict[str, Any] | None = None
    sarvam_err: AppError | None = None
    fallback_reason: str | None = None
    fb_bytes = audio_bytes
    fb_content_type = content_type
    fb_filename = filename
    fb_duration = reported_duration

    if get_sarvam_api_key():
        try:
            sarvam_res = await transcribe_audio_with_sarvam(
                audio_bytes=audio_bytes,
                content_type=content_type,
                filename=filename,
                language=canonical_lang,
                mode=mode,
                keyterms=keyterms,
                shop_id=shop_id,
                client_request_id=None,  # central router owns idempotency cache across providers
                reported_duration=reported_duration,
                audio_diagnostics=audio_diagnostics,
            )
            if sarvam_res.get("transcript"):
                out = {**sarvam_res, "fallback_used": False, "fallback_reason": None}
                _store_cached_result(shop_id, client_request_id, out)
                return out

            # Original audio returned empty transcript: retry Sarvam once with codemix + auto-detect
            # (enhancing WAV first when amplitude is low or silence ratio is high)
            retry_lang = "unknown"
            retry_mode = "codemix"
            wav_q = _inspect_wav_quality(audio_bytes)
            if wav_q and (
                wav_q.get("wav_silence_ratio", 0.0) >= 0.70
                or wav_q.get("wav_rms", 1.0) < 0.045
                or wav_q.get("wav_peak", 1.0) < 0.25
            ):
                enhanced_pack = enhance_wav_for_stt(audio_bytes)
                if enhanced_pack is not None:
                    enh_bytes, enh_metrics = enhanced_pack
                    fb_bytes = enh_bytes
                    fb_content_type = "audio/wav"
                    fb_filename = "enhanced.wav"
                    fb_duration = enh_metrics.get("enh_dur")
                    try:
                        retry_res = await transcribe_audio_with_sarvam(
                            audio_bytes=enh_bytes,
                            content_type="audio/wav",
                            filename="enhanced.wav",
                            language=retry_lang,
                            mode=retry_mode,
                            keyterms=keyterms,
                            shop_id=shop_id,
                            client_request_id=None,
                            reported_duration=fb_duration,
                            audio_diagnostics=audio_diagnostics,
                        )
                        logger.info(
                            "Sarvam STT enhanced retry: shop_id=%s orig_dur=%.2f enh_dur=%.2f orig_rms=%.4f enh_rms=%.4f orig_sil=%.3f enh_sil=%.3f transcript_len=%s",
                            shop_id,
                            enh_metrics["orig_dur"],
                            enh_metrics["enh_dur"],
                            enh_metrics["orig_rms"],
                            enh_metrics["enh_rms"],
                            enh_metrics["orig_silence"],
                            enh_metrics["enh_silence"],
                            len(retry_res.get("transcript") or ""),
                        )
                        if retry_res.get("transcript"):
                            out = {
                                **retry_res,
                                "fallback_used": False,
                                "fallback_reason": "sarvam_enhanced_retry",
                            }
                            _store_cached_result(shop_id, client_request_id, out)
                            return out
                        sarvam_res = retry_res
                    except AppError:
                        pass
            elif canonical_lang != retry_lang or (mode or "").strip().lower() != retry_mode:
                try:
                    retry_res = await transcribe_audio_with_sarvam(
                        audio_bytes=audio_bytes,
                        content_type=content_type,
                        filename=filename,
                        language=retry_lang,
                        mode=retry_mode,
                        keyterms=keyterms,
                        shop_id=shop_id,
                        client_request_id=None,
                        reported_duration=reported_duration,
                        audio_diagnostics=audio_diagnostics,
                    )
                    logger.info(
                        "Sarvam STT codemix retry: shop_id=%s from_lang=%s transcript_len=%s",
                        shop_id,
                        canonical_lang,
                        len(retry_res.get("transcript") or ""),
                    )
                    if retry_res.get("transcript"):
                        out = {
                            **retry_res,
                            "fallback_used": False,
                            "fallback_reason": "sarvam_codemix_retry",
                        }
                        _store_cached_result(shop_id, client_request_id, out)
                        return out
                    sarvam_res = retry_res
                except AppError:
                    pass

            fallback_reason = "sarvam_empty_transcript"
        except AppError as exc:
            if exc.code not in _RECOVERABLE_STT_FALLBACK_CODES:
                raise
            sarvam_err = exc
            fallback_reason = exc.code
    else:
        fallback_reason = "sarvam_not_configured"
        sarvam_err = AppError(
            status_code=503,
            code="stt_not_configured",
            message="Speech-to-text service is not configured on the server.",
        )

    if fallback_reason and _is_elevenlabs_stt_eligible(canonical_lang):
        try:
            fb_res = await transcribe_audio_with_elevenlabs(
                audio_bytes=fb_bytes,
                content_type=fb_content_type,
                filename=fb_filename,
                language=canonical_lang,
                mode=mode,
                shop_id=shop_id,
                reported_duration=fb_duration,
            )
            logger.info(
                "STT fallback routed: shop_id=%s provider=%s model=%s lang=%s detected=%s transcript_len=%s reason=%s latency_ms=%s",
                shop_id,
                fb_res.get("provider"),
                fb_res.get("model"),
                canonical_lang,
                fb_res.get("detected_language"),
                len(fb_res.get("transcript") or ""),
                fallback_reason,
                fb_res.get("latency_ms"),
            )
            if fb_res.get("transcript"):
                out = {
                    **fb_res,
                    "fallback_used": True,
                    "fallback_reason": fallback_reason,
                }
                _store_cached_result(shop_id, client_request_id, out)
                return out
            if sarvam_res is not None:
                out = {
                    **sarvam_res,
                    "fallback_used": True,
                    "fallback_reason": fallback_reason,
                }
                _store_cached_result(shop_id, client_request_id, out)
                return out
            out = {
                **fb_res,
                "fallback_used": True,
                "fallback_reason": fallback_reason,
            }
            _store_cached_result(shop_id, client_request_id, out)
            return out
        except AppError as fb_exc:
            logger.warning(
                "STT fallback failed: shop_id=%s provider=elevenlabs reason=%s err=%s",
                shop_id,
                fallback_reason,
                fb_exc.code,
            )
            if sarvam_res is not None:
                out = {
                    **sarvam_res,
                    "fallback_used": False,
                    "fallback_reason": fallback_reason,
                }
                _store_cached_result(shop_id, client_request_id, out)
                return out
            raise sarvam_err or fb_exc

    if sarvam_res is not None:
        out = {**sarvam_res, "fallback_used": False, "fallback_reason": None}
        _store_cached_result(shop_id, client_request_id, out)
        return out
    raise sarvam_err or AppError(
        status_code=503,
        code="stt_not_configured",
        message="Speech-to-text service is not configured on the server.",
    )
