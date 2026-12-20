"""Environment configuration for Voice Khata backend (no secrets in source)."""

import hashlib
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
if _ROOT_ENV.is_file():
    load_dotenv(_ROOT_ENV, override=False)

_FALLBACK_PROD_AUDIT_BYTES = secrets.token_bytes(32)

_DEV_DEFAULT_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]
_DEV_DEFAULT_HOSTS = ["localhost", "127.0.0.1", "testserver"]


def _parse_bool(val: str | None, default: bool) -> bool:
    if val is None or not val.strip():
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(val: str | None) -> list[str]:
    if not val:
        return []
    return [item.strip() for item in val.split(",") if item.strip()]


def get_app_env() -> str:
    """Return runtime environment ('development' or 'production')."""
    raw = os.getenv("APP_ENV", "development").strip().lower()
    return "production" if raw in {"prod", "production"} else "development"


def is_production() -> bool:
    """Return True when running in production mode."""
    return get_app_env() == "production"


_DEFAULT_LOCAL_DB = str(Path(__file__).resolve().parents[2] / "data" / "khata.db")


def get_db_path() -> str:
    """Return SQLite database file path from DB_PATH (default: <repo>/data/khata.db)."""
    raw = os.getenv("DB_PATH", "").strip()
    return raw or _DEFAULT_LOCAL_DB


def get_allow_demo_reset() -> bool:
    """Return whether demo seed reset is permitted (default: False in prod, True in dev)."""
    raw = os.getenv("ALLOW_DEMO_RESET")
    return _parse_bool(raw, default=not is_production())


def _get_vercel_hosts() -> list[str]:
    """Return hostnames injected by Vercel runtime without ever permitting wildcards."""
    if not os.getenv("VERCEL"):
        return []
    hosts: list[str] = []
    for var in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL"):
        val = os.getenv(var, "").strip()
        if not val:
            continue
        host = val.removeprefix("https://").removeprefix("http://").split("/", 1)[0].strip()
        if host and host != "*" and host not in hosts:
            hosts.append(host)
    return hosts


def get_allowed_origins() -> list[str]:
    """Return explicit CORS origins; never permits wildcard '*' with credentials."""
    raw = os.getenv("ALLOWED_ORIGINS")
    if raw is not None and raw.strip():
        origins = [o for o in _parse_csv(raw) if o != "*"]
        if is_production():
            origins = [o for o in origins if o.startswith("https://")]
        return origins
    vercel_origins = [f"https://{h}" for h in _get_vercel_hosts()]
    if is_production():
        return vercel_origins
    return list(dict.fromkeys([*_DEV_DEFAULT_ORIGINS, *vercel_origins]))


def get_trusted_hosts() -> list[str]:
    """Return allowed Host header values for TrustedHostMiddleware."""
    raw = os.getenv("TRUSTED_HOSTS")
    if raw is not None and raw.strip():
        hosts = [h for h in _parse_csv(raw) if h != "*"]
        if hosts:
            return hosts
    base = ["localhost"] if is_production() else list(_DEV_DEFAULT_HOSTS)
    return list(dict.fromkeys([*base, *_get_vercel_hosts()]))


def get_secure_cookies() -> bool:
    """Return whether session cookies require Secure + __Host- prefix."""
    raw = os.getenv("SECURE_COOKIES")
    return _parse_bool(raw, default=is_production())


def get_session_ttl_seconds() -> int:
    """Return session lifetime in seconds (clamped between 300s and 30d)."""
    raw = os.getenv("SESSION_TTL_SECONDS", "86400").strip()
    try:
        ttl = int(raw)
    except ValueError:
        return 86400
    return max(300, min(ttl, 30 * 86400))


def get_max_request_body_bytes() -> int:
    """Return maximum allowed HTTP request body size in bytes (default 64 KiB)."""
    raw = os.getenv("MAX_REQUEST_BODY_BYTES", "65536").strip()
    try:
        limit = int(raw)
    except ValueError:
        return 65536
    return max(1024, min(limit, 1_048_576))


def get_trust_proxy_headers() -> bool:
    """Return whether X-Forwarded-* headers from reverse proxy are trusted."""
    raw = os.getenv("TRUST_PROXY_HEADERS")
    return _parse_bool(raw, default=is_production())


def get_llm_api_key() -> str:
    """Return optional LLM_API_KEY (empty string when running in demo/rules mode)."""
    return os.getenv("LLM_API_KEY", "").strip()


def get_log_level() -> str:
    """Return logging level name (default: INFO)."""
    return os.getenv("LOG_LEVEL", "INFO").strip().upper()


def get_owner_step_up_ttl_seconds() -> int:
    """Return owner step-up approval window in seconds (default 300s, 60..3600)."""
    raw = os.getenv("OWNER_STEP_UP_TTL_SECONDS", "300").strip()
    try:
        ttl = int(raw)
    except ValueError:
        return 300
    return max(60, min(ttl, 3600))


def get_audit_signing_secret() -> bytes:
    """Return 32-byte HMAC signing key for tamper-evident audit checkpoints."""
    raw = os.getenv("AUDIT_SIGNING_SECRET", "").strip()
    if raw:
        return hashlib.sha256(raw.encode("utf-8")).digest()
    if is_production():
        return _FALLBACK_PROD_AUDIT_BYTES
    seed = f"voice-khata-dev-checkpoint::{get_db_path()}"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def get_voice_template_key() -> bytes:
    """Return 32-byte AES-256-GCM key for encrypting derived Voice ID templates."""
    raw = os.getenv("VOICE_TEMPLATE_KEY", "").strip()
    if raw:
        return hashlib.sha256(raw.encode("utf-8")).digest()
    return hashlib.sha256(get_audit_signing_secret() + b"::voice-id-v1").digest()


def is_serverless_stateless_sessions() -> bool:
    """Return True when signed cross-container sessions are enabled (e.g., Vercel)."""
    if os.getenv("VERCEL", "").strip():
        return True
    return _parse_bool(os.getenv("STATELESS_SESSIONS"), default=False)


def get_session_signing_secret() -> bytes:
    """Return a deterministic 32-byte HMAC key shared across serverless containers."""
    raw = os.getenv("SESSION_SIGNING_SECRET", "").strip()
    if raw:
        return hashlib.sha256(raw.encode("utf-8")).digest()
    audit_raw = os.getenv("AUDIT_SIGNING_SECRET", "").strip()
    if audit_raw:
        return hashlib.sha256(f"{audit_raw}::session-v1".encode("utf-8")).digest()
    if os.getenv("VERCEL", "").strip():
        parts = [
            os.getenv("SARVAM_API_KEY", "").strip(),
            os.getenv("BOOTSTRAP_SHOP_PASSWORD", ""),
            os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip(),
            os.getenv("VERCEL_PROJECT_ID", "").strip(),
        ]
        if any(parts):
            seed = "voice-khata-vercel-session-v1|" + "|".join(parts)
            return hashlib.sha256(seed.encode("utf-8")).digest()
    return hashlib.sha256(get_audit_signing_secret() + b"::session-v1").digest()


def get_sarvam_api_key() -> str:
    """Return Sarvam AI API subscription key strictly server-side."""
    return os.getenv("SARVAM_API_KEY", "").strip()


def get_sarvam_stt_url() -> str:
    """Return Sarvam AI REST speech-to-text endpoint URL."""
    return os.getenv("SARVAM_STT_URL", "https://api.sarvam.ai/speech-to-text").strip()


def get_sarvam_stt_model() -> str:
    """Return Sarvam STT model identifier (default saaras:v4)."""
    return os.getenv("SARVAM_STT_MODEL", "saaras:v4").strip() or "saaras:v4"


def get_sarvam_default_mode() -> str:
    """Return default Sarvam transcription mode (transcribe | codemix)."""
    mode = os.getenv("SARVAM_STT_MODE", "transcribe").strip().lower()
    if mode in {"transcribe", "codemix", "translate", "verbatim", "translit"}:
        return mode
    return "transcribe"


def get_sarvam_timeout_seconds() -> float:
    """Return Sarvam HTTP timeout in seconds (5..45)."""
    raw = os.getenv("SARVAM_TIMEOUT_SECONDS", "20").strip()
    try:
        val = float(raw)
    except ValueError:
        return 20.0
    return max(5.0, min(val, 45.0))


def get_max_voice_audio_bytes() -> int:
    """Return max audio upload size in bytes for /api/voice/transcribe (default 5 MiB)."""
    raw = os.getenv("MAX_VOICE_AUDIO_BYTES", str(5 * 1024 * 1024)).strip()
    try:
        val = int(raw)
    except ValueError:
        return 5 * 1024 * 1024
    return max(262_144, min(val, 10 * 1024 * 1024))


def get_max_voice_duration_seconds() -> float:
    """Return max short-command audio duration in seconds (enforces <= 30s REST limit)."""
    raw = os.getenv("MAX_VOICE_DURATION_SECONDS", "30").strip()
    try:
        val = float(raw)
    except ValueError:
        return 30.0
    return max(1.0, min(val, 30.0))


def get_tts_provider() -> str:
    """Return configured primary TTS provider ('sarvam' | 'auto' | 'elevenlabs')."""
    raw = os.getenv("TTS_PROVIDER", "sarvam").strip().lower()
    if raw in {"auto", "sarvam", "elevenlabs"}:
        return raw
    return "sarvam"


def get_sarvam_tts_url() -> str:
    """Return Sarvam AI streaming Text-to-Speech endpoint URL."""
    return os.getenv("SARVAM_TTS_URL", "https://api.sarvam.ai/text-to-speech/stream").strip()


def get_sarvam_tts_rest_url() -> str:
    """Return Sarvam AI standard REST Text-to-Speech endpoint URL."""
    return os.getenv("SARVAM_TTS_REST_URL", "https://api.sarvam.ai/text-to-speech").strip()


def get_sarvam_tts_model() -> str:
    """Return Sarvam TTS model identifier (default bulbul:v4-flash)."""
    return os.getenv("SARVAM_TTS_MODEL", "bulbul:v4-flash").strip() or "bulbul:v4-flash"


def get_sarvam_tts_codec() -> str:
    """Return Sarvam TTS output audio codec (default mp3)."""
    return os.getenv("SARVAM_TTS_CODEC", "mp3").strip().lower() or "mp3"


def get_sarvam_tts_speaker(language: str) -> str:
    """Return configured Sarvam speaker/persona for `language` via central registry."""
    from app.languages import get_language_entry

    entry = get_language_entry(language)
    if entry is None:
        return ""
    if entry.tts_speaker_env:
        override = os.getenv(entry.tts_speaker_env, "").strip()
        if override:
            return override
    return entry.tts_default_speaker or ""


def get_elevenlabs_api_key() -> str:
    """Return ElevenLabs API key strictly server-side."""
    return os.getenv("ELEVENLABS_API_KEY", "").strip()


def get_elevenlabs_model_id() -> str:
    """Return ElevenLabs TTS model ID (default eleven_multilingual_v2)."""
    return os.getenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2").strip() or "eleven_multilingual_v2"


def get_elevenlabs_output_format() -> str:
    """Return ElevenLabs output audio format (default mp3_44100_128)."""
    return os.getenv("ELEVENLABS_OUTPUT_FORMAT", "mp3_44100_128").strip() or "mp3_44100_128"


def get_elevenlabs_stt_url() -> str:
    """Return ElevenLabs Speech-to-Text (Scribe) REST endpoint URL."""
    return os.getenv(
        "ELEVENLABS_STT_URL", "https://api.elevenlabs.io/v1/speech-to-text"
    ).strip()


def get_elevenlabs_stt_model() -> str:
    """Return ElevenLabs Speech-to-Text model identifier (default scribe_v2)."""
    return os.getenv("ELEVENLABS_STT_MODEL", "scribe_v2").strip() or "scribe_v2"


def get_stt_fallback_enabled() -> bool:
    """Return whether secondary ElevenLabs Scribe STT fallback is enabled (disabled by default during Sarvam stabilisation)."""
    return _parse_bool(os.getenv("STT_FALLBACK_ENABLED"), default=False)


def get_elevenlabs_timeout_seconds() -> float:
    """Return ElevenLabs HTTP streaming timeout in seconds (5..45)."""
    raw = os.getenv("ELEVENLABS_TIMEOUT_SECONDS", "20").strip()
    try:
        val = float(raw)
    except ValueError:
        return 20.0
    return max(5.0, min(val, 45.0))


def get_elevenlabs_voice_id(language: str) -> str | None:
    """Return configured ElevenLabs voice ID for `language` from central registry.

    Returns None for languages that do not have an explicitly configured voice ID
    (except en-IN which may fall back to ELEVENLABS_DEFAULT_VOICE_ID when set).
    """
    from app.languages import get_language_entry

    entry = get_language_entry(language)
    if entry is None:
        return None
    if entry.elevenlabs_voice_env:
        configured = os.getenv(entry.elevenlabs_voice_env, "").strip()
        if configured:
            return configured
    if entry.code == "en-IN":
        default_voice = os.getenv("ELEVENLABS_DEFAULT_VOICE_ID", "").strip()
        return default_voice or None
    return None
