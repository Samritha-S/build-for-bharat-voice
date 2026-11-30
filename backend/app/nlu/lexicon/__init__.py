"""Lexicon loader for NLU keyword and number tables."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_LEXICON_DIR = Path(__file__).resolve().parent

SUPPORTED_LANGUAGES = ("en-IN", "hi-IN", "ta-IN")
_LANG_FILE_MAP = {
    "en-IN": "en.json",
    "en": "en.json",
    "hi-IN": "hi.json",
    "hi": "hi.json",
    "ta-IN": "ta.json",
    "ta": "ta.json",
}


@lru_cache(maxsize=8)
def load_lexicon(language: str = "en-IN") -> dict[str, list[str]]:
    """Load the keyword lexicon for a given language tag (e.g. 'en-IN')."""
    filename = _LANG_FILE_MAP.get(language, "en.json")
    path = _LEXICON_DIR / filename
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_numbers_data() -> dict[str, Any]:
    """Load multilingual number word tables."""
    path = _LEXICON_DIR / "numbers.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)
