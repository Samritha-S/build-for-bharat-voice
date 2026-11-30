"""Environment configuration for Voice Khata backend (no secrets required)."""

import os


def get_db_path() -> str:
    """Return SQLite database file path from DB_PATH (default: /data/khata.db)."""
    return os.getenv("DB_PATH", "/data/khata.db")


def get_allow_demo_reset() -> bool:
    """Return whether POST /api/demo/seed?reset=true is permitted (default: True)."""
    val = os.getenv("ALLOW_DEMO_RESET", "true").strip().lower()
    return val in {"1", "true", "yes", "on"}


def get_llm_api_key() -> str:
    """Return optional LLM_API_KEY (empty string when running in demo/rules mode)."""
    return os.getenv("LLM_API_KEY", "").strip()


def get_log_level() -> str:
    """Return logging level name (default: INFO)."""
    return os.getenv("LOG_LEVEL", "INFO").strip().upper()
