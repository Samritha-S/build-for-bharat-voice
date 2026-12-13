"""Text normalization utilities for English and Indian scripts."""

import re
import unicodedata

# Map Indic script digits to ASCII 0-9:
# Devanagari (0966-096F), Bengali (09E6-09EF), Gurmukhi (0A66-0A6F),
# Gujarati (0AE6-0AEF), Odia (0B66-0B6F), Tamil (0BE6-0BEF),
# Telugu (0C66-0C6F), Kannada (0CE6-0CEF), Malayalam (0D66-0D6F),
# Arabic-Indic (0660-0669), Extended Arabic-Indic (06F0-06F9).
_NATIVE_DIGIT_MAP = str.maketrans(
    "०१२३४५६७८९"
    "০১২৩৪৫৬৭৮৯"
    "੦੧੨੩੪੫੬੭੮੯"
    "૦૧૨૩૪૫૬૭૮૯"
    "୦୧୨୩୪୫୬୭୮୯"
    "௦௧௨௩௪௫௬௭௮௯"
    "౦౧౨౩౪౫౬౭౮౯"
    "೦೧೨೩೪೫೬೭೮೯"
    "൦൧൨൩൪൫൬൭൮൯"
    "٠١٢٣٤٥٦٧٨٩"
    "۰۱۲۳۴۵۶۷۸۹",
    "0123456789" * 11,
)

# Remove thousands commas inside digit sequences, e.g. 1,500 or 1,00,000 -> 1500 / 100000.
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")

# Separate ₹ symbol from adjacent digits or words so it becomes its own token.
_RUPEE_RE = re.compile(r"₹")

# Separate leading/trailing digit runs from attached Latin/Indic letters if needed,
# e.g. "200rs" -> "200 rs", "200ரூபாய்" -> "200 ரூபாய்", "200ರೂ" -> "200 ರೂ".
_DIGIT_WORD_BOUNDARY_RE = re.compile(r"(\d)([a-zA-Z\u0900-\u0D7F])")
_WORD_DIGIT_BOUNDARY_RE = re.compile(r"([a-zA-Z\u0900-\u0D7F])(\d)")

# Separate Latin letters from adjacent Indic script letters ("rsரூபாய்" -> "rs ரூபாய்").
_LATIN_INDIC_BOUNDARY_RE = re.compile(r"([a-zA-Z])([\u0900-\u0D7F])")
_INDIC_LATIN_BOUNDARY_RE = re.compile(r"([\u0900-\u0D7F])([a-zA-Z])")

_SCRIPT_LANG_RANGES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("\u0980", "\u09FF", ("bn-IN",)),
    ("\u0A00", "\u0A7F", ("pa-IN",)),
    ("\u0A80", "\u0AFF", ("gu-IN",)),
    ("\u0B00", "\u0B7F", ("od-IN",)),
    ("\u0B80", "\u0BFF", ("ta-IN",)),
    ("\u0C00", "\u0C7F", ("te-IN",)),
    ("\u0C80", "\u0CFF", ("kn-IN",)),
    ("\u0D00", "\u0D7F", ("ml-IN",)),
    ("\u0900", "\u097F", ("hi-IN", "mr-IN")),
)


def detect_script_languages(text: str) -> list[str]:
    """Return candidate KHATA language codes matching Indic scripts present in `text`."""
    if not text:
        return []
    found: list[str] = []
    for ch in text:
        for lo, hi, langs in _SCRIPT_LANG_RANGES:
            if lo <= ch <= hi:
                for lg in langs:
                    if lg not in found:
                        found.append(lg)
                break
    return found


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
    """Normalize raw speech transcript text across English and Indic scripts.

    Steps:
    1. Unicode NFC normalization.
    2. Lowercase Latin characters.
    3. Convert native Indic script digits to ASCII 0-9.
    4. Remove thousands commas inside numbers.
    5. Pad ₹ and strip punctuation while preserving Indic combining marks.
    6. Separate digits/Latin from adjacent Indic scripts and collapse whitespace.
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
    s = _LATIN_INDIC_BOUNDARY_RE.sub(r"\1 \2", s)
    s = _INDIC_LATIN_BOUNDARY_RE.sub(r"\1 \2", s)
    return " ".join(s.split())


def tokenize(text: str) -> list[str]:
    """Normalize text and split into whitespace-delimited tokens."""
    norm = normalize_text(text)
    return norm.split() if norm else []
