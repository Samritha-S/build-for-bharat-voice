"""Provider-independent Text-to-Speech interface (Sarvam Bulbul v4 Flash + optional ElevenLabs)."""

from __future__ import annotations

import base64
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from app.config import (
    get_elevenlabs_api_key,
    get_elevenlabs_model_id,
    get_elevenlabs_output_format,
    get_elevenlabs_timeout_seconds,
    get_elevenlabs_voice_id,
    get_sarvam_api_key,
    get_sarvam_timeout_seconds,
    get_sarvam_tts_codec,
    get_sarvam_tts_model,
    get_sarvam_tts_speaker,
    get_sarvam_tts_url,
    get_tts_provider,
)
from app.errors import AppError
from app.languages import (
    get_language_entry,
    resolve_provider_language_code,
    validate_tts_language,
)

logger = logging.getLogger("voice-khata.tts")

_CODEC_MEDIA_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "opus": "audio/opus",
}


def _validate_tts_text(text: str) -> str:
    cleaned = str(text or "").strip()
    if not cleaned or len(cleaned) > 400:
        raise AppError(
            status_code=400,
            code="invalid_tts_text",
            message="Spoken text must be between 1 and 400 characters.",
        )
    return cleaned


def resolve_tts_provider_for_language(
    language: str,
    requested_provider: str = "auto",
) -> tuple[str, dict[str, Any]]:
    """Resolve the active TTS provider and validate capability for `language`."""
    try:
        canonical = validate_tts_language(language)
    except ValueError as exc:
        raise AppError(
            status_code=400,
            code="tts_language_unsupported",
            message=str(exc),
        ) from exc

    sarvam_key = get_sarvam_api_key()
    eleven_key = get_elevenlabs_api_key()
    eleven_voice = get_elevenlabs_voice_id(canonical)
    pref = requested_provider if requested_provider in {"sarvam", "elevenlabs"} else get_tts_provider()

    if pref == "elevenlabs":
        if not eleven_key:
            raise AppError(
                status_code=503,
                code="tts_not_configured",
                message="ElevenLabs text-to-speech service is not configured on the server.",
            )
        if not eleven_voice:
            raise AppError(
                status_code=400,
                code="tts_language_unsupported",
                message=f"ElevenLabs voice is not configured for {canonical}.",
            )
        return "elevenlabs", {"language": canonical, "voice_id": eleven_voice}

    if pref == "sarvam":
        if not sarvam_key:
            raise AppError(
                status_code=503,
                code="tts_not_configured",
                message="Sarvam text-to-speech service is not configured on the server.",
            )
        return "sarvam", {"language": canonical}

    # Auto selection: prefer Sarvam Bulbul v4 Flash for Indian languages when configured,
    # otherwise fall back to ElevenLabs if configured for this language.
    if sarvam_key:
        return "sarvam", {"language": canonical}
    if eleven_key and eleven_voice:
        return "elevenlabs", {"language": canonical, "voice_id": eleven_voice}
    if eleven_key and not eleven_voice:
        raise AppError(
            status_code=400,
            code="tts_language_unsupported",
            message=f"Text-to-speech voice is not configured for {canonical}.",
        )
    raise AppError(
        status_code=503,
        code="tts_not_configured",
        message="Text-to-speech service is not configured on the server.",
    )


async def open_sarvam_tts_stream(
    *,
    text: str,
    language: str = "en-IN",
    context: str = "confirmation",
    shop_id: int,
    speaker: str | None = None,
) -> tuple[AsyncIterator[bytes], dict[str, Any]]:
    """Synthesize speech using Sarvam Bulbul v4 Flash without persisting audio on disk."""
    cleaned_text = _validate_tts_text(text)
    sarvam_key = get_sarvam_api_key()
    if not sarvam_key:
        raise AppError(
            status_code=503,
            code="tts_not_configured",
            message="Text-to-speech service is not configured on the server.",
        )

    try:
        canonical = validate_tts_language(language)
    except ValueError as exc:
        raise AppError(
            status_code=400,
            code="tts_language_unsupported",
            message=str(exc),
        ) from exc

    entry = get_language_entry(canonical)
    chosen_speaker = (speaker or "").strip() or get_sarvam_tts_speaker(canonical)
    if not chosen_speaker:
        raise AppError(
            status_code=400,
            code="tts_language_unsupported",
            message=f"No speaker configured for {canonical}.",
        )

    sarvam_lang = resolve_provider_language_code(canonical, provider="sarvam", endpoint="tts")
    model_id = (entry.tts_model if entry and entry.tts_model else None) or get_sarvam_tts_model()
    codec = get_sarvam_tts_codec()
    url = get_sarvam_tts_url()
    timeout_s = get_sarvam_timeout_seconds()

    payload = {
        "text": cleaned_text,
        "target_language_code": sarvam_lang,
        "speaker": chosen_speaker,
        "model": model_id,
        "output_audio_codec": codec,
        "enable_preprocessing": True,
    }
    headers = {
        "api-subscription-key": sarvam_key,
        "Content-Type": "application/json",
        "Accept": _CODEC_MEDIA_TYPES.get(codec, "audio/mpeg"),
    }

    client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s))
    stream_cm = client.stream("POST", url, headers=headers, json=payload)

    try:
        resp = await stream_cm.__aenter__()
    except httpx.TimeoutException as exc:
        await client.aclose()
        logger.warning("Sarvam TTS request timed out: shop_id=%s", shop_id)
        raise AppError(
            status_code=504,
            code="tts_timeout",
            message="Speech generation timed out.",
        ) from exc
    except httpx.HTTPError as exc:
        await client.aclose()
        logger.warning("Sarvam TTS network error: shop_id=%s err=%s", shop_id, type(exc).__name__)
        raise AppError(
            status_code=503,
            code="tts_unavailable",
            message="Speech synthesis service is temporarily unavailable.",
        ) from exc

    if resp.status_code >= 400:
        status_code = resp.status_code
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        if status_code in {401, 403}:
            logger.error("Sarvam TTS auth failure: status=%s", status_code)
            raise AppError(
                status_code=502,
                code="tts_auth_failed",
                message="Text-to-speech credentials were rejected by the provider.",
            )
        if status_code == 429:
            logger.warning("Sarvam TTS rate-limited: shop_id=%s", shop_id)
            raise AppError(
                status_code=429,
                code="tts_rate_limited",
                message="Text-to-speech provider is busy. Try again shortly.",
            )
        logger.warning("Sarvam TTS error status=%s shop_id=%s lang=%s", status_code, shop_id, sarvam_lang)
        raise AppError(
            status_code=503,
            code="tts_unavailable",
            message="Speech synthesis failed.",
        )

    resp_ct = str(resp.headers.get("content-type") or "").lower()
    if "application/json" in resp_ct:
        # Handle REST JSON response containing base64-encoded audio chunks.
        raw_json = await resp.aread()
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        try:
            import json

            parsed = json.loads(raw_json.decode("utf-8"))
            audios = parsed.get("audios") or []
            audio_b64 = audios[0] if audios else ""
            audio_bytes = base64.b64decode(audio_b64) if audio_b64 else b""
        except Exception as exc:
            raise AppError(
                status_code=502,
                code="tts_unavailable",
                message="Received an invalid audio payload from speech synthesis provider.",
            ) from exc

        if not audio_bytes:
            raise AppError(
                status_code=502,
                code="tts_unavailable",
                message="Speech synthesis returned empty audio.",
            )

        async def _single_chunk() -> AsyncIterator[bytes]:
            yield audio_bytes

        media_type = _CODEC_MEDIA_TYPES.get(codec, "audio/wav")
        meta = {
            "provider": "sarvam",
            "speaker": chosen_speaker,
            "voice_id": chosen_speaker,
            "model_id": model_id,
            "output_format": codec,
            "media_type": media_type,
        }
        return _single_chunk(), meta

    media_type = (
        resp_ct.split(";", 1)[0].strip()
        if resp_ct.startswith("audio/")
        else _CODEC_MEDIA_TYPES.get(codec, "audio/mpeg")
    )

    byte_iter = resp.aiter_bytes(chunk_size=4096)
    first_chunk = b""
    try:
        async for c in byte_iter:
            if c:
                first_chunk = c
                break
    except Exception as exc:
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        raise AppError(
            status_code=502,
            code="tts_unavailable",
            message="Speech synthesis stream failed before delivering audio.",
        ) from exc

    if not first_chunk:
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        raise AppError(
            status_code=502,
            code="tts_unavailable",
            message="Speech synthesis returned empty audio.",
        )

    logger.info(
        "Sarvam TTS stream opened: shop_id=%s lang=%s context=%s model=%s speaker=%s",
        shop_id,
        sarvam_lang,
        context,
        model_id,
        chosen_speaker,
    )

    async def _chunk_generator() -> AsyncIterator[bytes]:
        try:
            yield first_chunk
            async for chunk in byte_iter:
                if chunk:
                    yield chunk
        finally:
            await stream_cm.__aexit__(None, None, None)
            await client.aclose()

    meta = {
        "provider": "sarvam",
        "speaker": chosen_speaker,
        "voice_id": chosen_speaker,
        "model_id": model_id,
        "output_format": codec,
        "media_type": media_type,
    }
    return _chunk_generator(), meta


async def open_elevenlabs_stream(
    *,
    text: str,
    language: str = "en-IN",
    context: str = "confirmation",
    shop_id: int,
) -> tuple[AsyncIterator[bytes], dict[str, Any]]:
    """Open an ElevenLabs streaming TTS response without persisting audio on disk."""
    cleaned_text = _validate_tts_text(text)

    eleven_key = get_elevenlabs_api_key()
    if not eleven_key:
        raise AppError(
            status_code=503,
            code="tts_not_configured",
            message="Text-to-speech service is not configured on the server.",
        )

    try:
        canonical = validate_tts_language(language, provider="elevenlabs")
    except ValueError as exc:
        raise AppError(
            status_code=400,
            code="tts_language_unsupported",
            message=str(exc),
        ) from exc

    voice_id = get_elevenlabs_voice_id(canonical)
    if not voice_id:
        raise AppError(
            status_code=400,
            code="tts_language_unsupported",
            message=f"ElevenLabs voice is not configured for {canonical}.",
        )

    model_id = get_elevenlabs_model_id()
    output_format = get_elevenlabs_output_format()
    timeout_s = get_elevenlabs_timeout_seconds()

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream"
    headers = {
        "xi-api-key": eleven_key,
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
    }
    payload = {
        "text": cleaned_text,
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
        },
    }

    client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s))
    stream_cm = client.stream(
        "POST",
        url,
        params={"output_format": output_format},
        headers=headers,
        json=payload,
    )

    try:
        resp = await stream_cm.__aenter__()
    except httpx.TimeoutException as exc:
        await client.aclose()
        logger.warning("ElevenLabs TTS request timed out: shop_id=%s", shop_id)
        raise AppError(
            status_code=504,
            code="tts_timeout",
            message="Speech generation timed out.",
        ) from exc
    except httpx.HTTPError as exc:
        await client.aclose()
        logger.warning("ElevenLabs TTS network error: shop_id=%s err=%s", shop_id, type(exc).__name__)
        raise AppError(
            status_code=503,
            code="tts_unavailable",
            message="Speech synthesis service is temporarily unavailable.",
        ) from exc

    if resp.status_code >= 400:
        status_code = resp.status_code
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        if status_code in {401, 403}:
            logger.error("ElevenLabs TTS auth failure: status=%s", status_code)
            raise AppError(
                status_code=502,
                code="tts_auth_failed",
                message="Text-to-speech credentials were rejected by the provider.",
            )
        if status_code == 429:
            logger.warning("ElevenLabs TTS rate-limited: shop_id=%s", shop_id)
            raise AppError(
                status_code=429,
                code="tts_rate_limited",
                message="Text-to-speech provider is busy. Try again shortly.",
            )
        logger.warning("ElevenLabs TTS error status=%s shop_id=%s", status_code, shop_id)
        raise AppError(
            status_code=503,
            code="tts_unavailable",
            message="Speech synthesis failed.",
        )

    byte_iter = resp.aiter_bytes(chunk_size=4096)
    first_chunk = b""
    try:
        async for c in byte_iter:
            if c:
                first_chunk = c
                break
    except Exception as exc:
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        raise AppError(
            status_code=502,
            code="tts_unavailable",
            message="Speech synthesis stream failed before delivering audio.",
        ) from exc

    if not first_chunk:
        await stream_cm.__aexit__(None, None, None)
        await client.aclose()
        raise AppError(
            status_code=502,
            code="tts_unavailable",
            message="Speech synthesis returned empty audio.",
        )

    logger.info(
        "ElevenLabs TTS stream opened: shop_id=%s lang=%s context=%s model=%s",
        shop_id,
        canonical,
        context,
        model_id,
    )

    async def _chunk_generator() -> AsyncIterator[bytes]:
        try:
            yield first_chunk
            async for chunk in byte_iter:
                if chunk:
                    yield chunk
        finally:
            await stream_cm.__aexit__(None, None, None)
            await client.aclose()

    meta = {
        "provider": "elevenlabs",
        "speaker": voice_id,
        "voice_id": voice_id,
        "model_id": model_id,
        "output_format": output_format,
        "media_type": "audio/mpeg",
    }
    return _chunk_generator(), meta


_RECOVERABLE_TTS_FALLBACK_CODES = {"tts_timeout", "tts_unavailable", "tts_rate_limited"}


async def open_tts_stream(
    *,
    text: str,
    language: str = "en-IN",
    context: str = "confirmation",
    shop_id: int,
    provider: str = "auto",
    speaker: str | None = None,
) -> tuple[AsyncIterator[bytes], dict[str, Any]]:
    """Provider-independent TTS dispatch across Sarvam Bulbul v4 Flash and ElevenLabs."""
    chosen_provider, resolved = resolve_tts_provider_for_language(language, provider)
    canonical = resolved["language"]
    if chosen_provider == "elevenlabs":
        return await open_elevenlabs_stream(
            text=text,
            language=canonical,
            context=context,
            shop_id=shop_id,
        )
    try:
        return await open_sarvam_tts_stream(
            text=text,
            language=canonical,
            context=context,
            shop_id=shop_id,
            speaker=speaker,
        )
    except AppError as exc:
        if (
            provider == "auto"
            and get_tts_provider() == "auto"
            and exc.code in _RECOVERABLE_TTS_FALLBACK_CODES
            and get_elevenlabs_api_key()
            and get_elevenlabs_voice_id(canonical)
        ):
            logger.warning(
                "TTS fallback routed: shop_id=%s from=sarvam to=elevenlabs lang=%s reason=%s",
                shop_id,
                canonical,
                exc.code,
            )
            return await open_elevenlabs_stream(
                text=text,
                language=canonical,
                context=context,
                shop_id=shop_id,
            )
        raise
