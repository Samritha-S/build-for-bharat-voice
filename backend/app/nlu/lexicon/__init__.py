"""Lexicon loader for NLU keyword, business, and number tables."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.languages import LANGUAGE_REGISTRY, get_nlu_supported_codes, normalize_language_code

_LEXICON_DIR = Path(__file__).resolve().parent

SUPPORTED_LANGUAGES = get_nlu_supported_codes()

_LANG_FILE_MAP: dict[str, str] = {}
for _entry in LANGUAGE_REGISTRY:
    if _entry.lexicon_file:
        _LANG_FILE_MAP[_entry.code] = _entry.lexicon_file
        for _alias in _entry.aliases:
            _LANG_FILE_MAP[_alias] = _entry.lexicon_file


@lru_cache(maxsize=32)
def load_lexicon(language: str = "en-IN") -> dict[str, list[str]]:
    """Load the keyword lexicon for a given language tag (e.g. 'kn-IN')."""
    filename = _LANG_FILE_MAP.get(language)
    if filename is None:
        try:
            canonical = normalize_language_code(language)
            filename = _LANG_FILE_MAP.get(canonical, "en.json")
        except ValueError:
            filename = "en.json"
    path = _LEXICON_DIR / filename
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_numbers_data() -> dict[str, Any]:
    """Load multilingual number word tables."""
    path = _LEXICON_DIR / "numbers.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_business_lexicon() -> dict[str, Any]:
    """Load multilingual business-module cues (Promise, Lost Sale, Aaya Kya?)."""
    path = _LEXICON_DIR / "business.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)
