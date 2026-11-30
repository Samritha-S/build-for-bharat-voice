"""Text normalization utilities for English, Hindi (Devanagari), and Tamil."""

import re
import unicodedata

# Map Devanagari (U+0966..U+096F) and Tamil (U+0BE6..U+0BEF) digits to ASCII.
_NATIVE_DIGIT_MAP = str.maketrans(
    "०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯",
    "01234567890123456789",
)

# Remove thousands commas inside digit sequences, e.g. 1,500 or 1,00,000 -> 1500 / 100000.
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")

# Separate ₹ symbol from adjacent digits or words so it becomes its own token.
_RUPEE_RE = re.compile(r"₹")

# Separate leading/trailing digit runs from attached Latin/Indic letters if needed,
# e.g. "200rs" -> "200 rs", "200ரூபாய்" -> "200 ரூபாய்".
_DIGIT_WORD_BOUNDARY_RE = re.compile(r"(\d)([a-zA-Z\u0900-\u097F\u0B80-\u0BFF])")
_WORD_DIGIT_BOUNDARY_RE = re.compile(r"([a-zA-Z\u0900-\u097F\u0B80-\u0BFF])(\d)")

# Separate Latin letters from adjacent Tamil letters ("rsரூபாய்" -> "rs ரூபாய்").
_LATIN_TAMIL_BOUNDARY_RE = re.compile(r"([a-zA-Z])([\u0B80-\u0BFF])")
_TAMIL_LATIN_BOUNDARY_RE = re.compile(r"([\u0B80-\u0BFF])([a-zA-Z])")


def fold_tamil_variants(token: str) -> str:
    """Fold common Tamil spoken/orthographic spelling variants before dictionary lookup.

    Folds:
    - ஐந் -> ஐ (e.g., ஐந்நூறு <-> ஐநூறு)
    - ந்/ன் nasal variants (e.g., முந்நூறு <-> முன்னூறு)
    - ண்ண -> ன்ன (e.g., தொண்ணூறு <-> தொன்னூறு)
    - ற்/ர் doubling and ற்/ர் interchange (e.g., நூற்று <-> நூறு, நாற்பது)
    Does NOT mutate extracted display names.
    """
    if not token or not any("\u0B80" <= ch <= "\u0BFF" for ch in token):
        return token

    s = unicodedata.normalize("NFC", token)
    s = s.replace("ஐந்", "ஐ")
    s = s.replace("ந்ந", "ன்ன").replace("ன்ந", "ன்ன").replace("ந்", "ன்")
    s = s.replace("ண்ண", "ன்ன")
    s = s.replace("ற்ற", "ற").replace("ர்ர", "ர").replace("ற்", "ர்")
    return s


def normalize_text(text: str) -> str:
    """Normalize raw speech transcript text.

    Steps:
    1. Unicode NFC normalization.
    2. Lowercase Latin characters.
    3. Convert Devanagari and Tamil digits to ASCII 0-9.
    4. Remove thousands commas inside numbers.
    5. Pad ₹ and strip punctuation while preserving Indic combining marks.
    6. Collapse extra whitespace.
    """
    if not text:
        return ""

    s = unicodedata.normalize("NFC", text)
    s = s.lower()
    s = s.translate(_NATIVE_DIGIT_MAP)
    s = _THOUSANDS_COMMA_RE.sub("", s)
    s = _RUPEE_RE.sub(" ₹ ", s)

    # Strip punctuation and non-₹ symbols while keeping letters, digits, spaces,
    # and Indic combining marks (categories M* like Mn, Mc).
    cleaned_chars: list[str] = []
    for ch in s:
        if ch == "₹":
            cleaned_chars.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat.startswith(("P", "S")):
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(ch)

    s = "".join(cleaned_chars)
    s = _DIGIT_WORD_BOUNDARY_RE.sub(r"\1 \2", s)
    s = _WORD_DIGIT_BOUNDARY_RE.sub(r"\1 \2", s)
    s = _LATIN_TAMIL_BOUNDARY_RE.sub(r"\1 \2", s)
    s = _TAMIL_LATIN_BOUNDARY_RE.sub(r"\1 \2", s)
    return " ".join(s.split())


def tokenize(text: str) -> list[str]:
    """Normalize text and split into whitespace-delimited tokens."""
    norm = normalize_text(text)
    return norm.split() if norm else []
