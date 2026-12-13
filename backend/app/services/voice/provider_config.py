"""Voice provider configuration, allowed audio types, and privacy-safe shop keyterms."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.config import (
    get_elevenlabs_api_key,
    get_elevenlabs_model_id,
    get_elevenlabs_output_format,
    get_elevenlabs_stt_model,
    get_max_voice_audio_bytes,
    get_max_voice_duration_seconds,
    get_sarvam_api_key,
    get_sarvam_default_mode,
    get_sarvam_stt_model,
    get_sarvam_tts_codec,
    get_sarvam_tts_model,
    get_stt_fallback_enabled,
    get_tts_provider,
)
from app.languages import (
    SARVAM_STT_MODES,
    build_language_catalogue,
    get_elevenlabs_stt_supported_codes,
    get_stt_supported_codes,
    get_tts_supported_codes,
)

SARVAM_MODES = SARVAM_STT_MODES
SPEECH_CONTEXTS = ("confirmation", "answer", "prompt", "greeting", "alert")

SUPPORTED_STT_LANGUAGES = set(get_stt_supported_codes()) | {"unknown"}
INDIAN_LANGUAGE_REGISTRY: list[dict[str, Any]] = build_language_catalogue()

ALLOWED_AUDIO_MIME_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/opus",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/vnd.wave",
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
    "audio/m4a",
    "audio/aac",
    "audio/flac",
}

ALLOWED_AUDIO_EXTENSIONS = {
    ".webm",
    ".ogg",
    ".opus",
    ".wav",
    ".mp3",
    ".mp4",
    ".m4a",
    ".aac",
    ".flac",
}


def get_voice_provider_status() -> dict[str, Any]:
    """Return safe, secret-free voice provider configuration and capabilities."""
    sarvam_ready = bool(get_sarvam_api_key())
    eleven_ready = bool(get_elevenlabs_api_key())
    pref = get_tts_provider()
    eleven_langs = list(get_tts_supported_codes("elevenlabs")) if eleven_ready else []
    sarvam_tts_langs = list(get_tts_supported_codes("sarvam"))

    if pref == "elevenlabs" and eleven_ready:
        active_tts_provider = "elevenlabs"
        active_tts_model = get_elevenlabs_model_id()
    elif sarvam_ready:
        active_tts_provider = "sarvam"
        active_tts_model = get_sarvam_tts_model()
    elif eleven_ready:
        active_tts_provider = "elevenlabs"
        active_tts_model = get_elevenlabs_model_id()
    else:
        active_tts_provider = "browser"
        active_tts_model = ""

    return {
        "stt_provider": "sarvam",
        "stt_configured": sarvam_ready,
        "stt_model": get_sarvam_stt_model(),
        "stt_supported_languages": list(get_stt_supported_codes()),
        "stt_fallback_provider": "elevenlabs",
        "stt_fallback_configured": eleven_ready and get_stt_fallback_enabled(),
        "stt_fallback_model": get_elevenlabs_stt_model(),
        "stt_fallback_supported_languages": list(get_elevenlabs_stt_supported_codes()),
        "stt_providers": {
            "sarvam": {
                "configured": sarvam_ready,
                "primary": True,
                "model": get_sarvam_stt_model(),
                "supported_languages": list(get_stt_supported_codes()),
            },
            "elevenlabs": {
                "configured": eleven_ready and get_stt_fallback_enabled(),
                "primary": False,
                "fallback": True,
                "model": get_elevenlabs_stt_model(),
                "supported_languages": list(get_elevenlabs_stt_supported_codes()),
            },
        },
        "default_mode": get_sarvam_default_mode(),
        "supported_modes": list(SARVAM_MODES),
        "max_duration_seconds": get_max_voice_duration_seconds(),
        "max_audio_bytes": get_max_voice_audio_bytes(),
        "tts_provider": active_tts_provider,
        "tts_configured": sarvam_ready or eleven_ready,
        "tts_model": active_tts_model,
        "tts_output_format": (
            get_sarvam_tts_codec() if active_tts_provider == "sarvam" else get_elevenlabs_output_format()
        ),
        "tts_providers": {
            "sarvam": {
                "configured": sarvam_ready,
                "model": get_sarvam_tts_model(),
                "codec": get_sarvam_tts_codec(),
                "supported_languages": sarvam_tts_langs,
            },
            "elevenlabs": {
                "configured": eleven_ready,
                "model": get_elevenlabs_model_id(),
                "output_format": get_elevenlabs_output_format(),
                "configured_languages": eleven_langs,
            },
            "browser": {
                "configured": True,
                "fallback": True,
            },
        },
        "external_processing_disclosure": (
            "Online voice recognition uploads recorded audio to Sarvam AI, and cloud spoken "
            "responses send confirmation text to the configured speech synthesis provider "
            "(Sarvam Bulbul or ElevenLabs). Ledger balances and transaction histories are never sent."
        ),
    }


def list_shop_vocabulary(
    conn: sqlite3.Connection,
    shop_id: int,
) -> list[dict[str, Any]]:
    """Return shop-scoped vocabulary terms ordered alphabetically."""
    rows = conn.execute(
        """
        SELECT id, term, category, language, created_at
        FROM shop_vocabulary
        WHERE shop_id = ?
        ORDER BY LOWER(term) ASC, id ASC
        """,
        (shop_id,),
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "term": str(r["term"]),
            "category": str(r["category"]),
            "language": str(r["language"]),
            "created_at": str(r["created_at"]),
        }
        for r in rows
    ]


def add_shop_vocabulary_term(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    term: str,
    category: str = "product",
    language: str = "en-IN",
) -> tuple[dict[str, Any], bool]:
    """Add or return a custom vocabulary term for `shop_id`."""
    cleaned = " ".join(term.strip().split())
    if not cleaned or len(cleaned) > 80:
        raise ValueError("Vocabulary term must be between 1 and 80 characters.")

    existing = conn.execute(
        "SELECT id, term, category, language, created_at FROM shop_vocabulary WHERE shop_id = ? AND LOWER(term) = LOWER(?)",
        (shop_id, cleaned),
    ).fetchone()
    if existing is not None:
        return (
            {
                "id": int(existing["id"]),
                "term": str(existing["term"]),
                "category": str(existing["category"]),
                "language": str(existing["language"]),
                "created_at": str(existing["created_at"]),
            },
            False,
        )

    now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute(
        """
        INSERT INTO shop_vocabulary (shop_id, term, category, language, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (shop_id, cleaned, category, language, now_str),
    )
    return (
        {
            "id": int(cur.lastrowid),
            "term": cleaned,
            "category": category,
            "language": language,
            "created_at": now_str,
        },
        True,
    )


def delete_shop_vocabulary_term(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    term_id: int,
) -> bool:
    """Delete a custom vocabulary term belonging to `shop_id`."""
    cur = conn.execute(
        "DELETE FROM shop_vocabulary WHERE id = ? AND shop_id = ?",
        (term_id, shop_id),
    )
    return cur.rowcount > 0


def collect_shop_keyterms(
    conn: sqlite3.Connection,
    shop_id: int,
    *,
    limit: int = 40,
) -> list[str]:
    """Collect custom vocabulary, customer, supplier, and product names for STT keyterm prompting.

    Strictly omits account balances, rupee amounts, transcripts, and payment histories.
    """
    candidates: list[str] = []

    vocab_rows = conn.execute(
        "SELECT term FROM shop_vocabulary WHERE shop_id = ? ORDER BY id DESC",
        (shop_id,),
    ).fetchall()
    for r in vocab_rows:
        term = str(r[0] or "").strip()
        if 2 <= len(term) <= 64:
            candidates.append(term)

    rows = conn.execute(
        """
        SELECT display_name FROM customers WHERE shop_id = ?
        UNION
        SELECT display_name FROM suppliers WHERE shop_id = ?
        UNION
        SELECT DISTINCT product_name FROM missed_demand_events WHERE shop_id = ?
        UNION
        SELECT DISTINCT item_name FROM commitments WHERE shop_id = ? AND item_name IS NOT NULL
        UNION
        SELECT DISTINCT product_name FROM inventory_items WHERE shop_id = ?
        UNION
        SELECT DISTINCT brand FROM inventory_items WHERE shop_id = ? AND brand IS NOT NULL
        """,
        (shop_id, shop_id, shop_id, shop_id, shop_id, shop_id),
    ).fetchall()

    for r in rows:
        term = str(r[0] or "").strip()
        if 2 <= len(term) <= 64:
            candidates.append(term)

    seen_lower: set[str] = set()
    unique_terms: list[str] = []
    for term in candidates:
        low = term.lower()
        if low in seen_lower:
            continue
        seen_lower.add(low)
        unique_terms.append(term)
        if len(unique_terms) >= limit:
            break

    return unique_terms
