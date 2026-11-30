"""Customer name extraction, Tamil suffix stripping, and phonetic matching."""

from dataclasses import dataclass

from app.nlu.translit import phonetic_key

_TAMIL_PULLI = "\u0bcd"
_TAMIL_CONSONANTS = set(
    "கஙசஜஞடணதநனபமயரறலளழவஷஸஹ"
)


@dataclass(frozen=True)
class CustomerCandidate:
    """An existing customer alias record passed into pure name-matching functions."""

    customer_id: int
    display_name: str
    phonetic_key: str


@dataclass(frozen=True)
class NameMatchResult:
    """Result of matching a spoken name against existing customer candidates."""

    status: str  # "existing" | "near" | "new" | "none"
    customer_id: int | None = None
    display_name: str | None = None
    candidates: tuple[CustomerCandidate, ...] = ()


def strip_tamil_case_suffix(token: str) -> str:
    """Strip common Tamil case suffixes and restore trailing pulli on consonant stems."""
    if len(token) < 3:
        return token

    for suffix in ("விடமிருந்து", "வுக்கு", "யுக்கு"):
        if token.endswith(suffix) and len(token) >= len(suffix) + 2:
            stem = token.removesuffix(suffix)
            if stem and stem[-1] in ("ா", "ீ", "ை", "ே", "ோ", "ூ"):
                return stem

    for suffix, restore_pulli in (
        ("ிடமிருந்து", True),
        ("ுக்கு", True),
        ("க்கு", False),
        ("ிடம்", True),
        ("இடம்", False),
        ("ால்", True),
        ("ஆல்", False),
        ("ஐ", False),
    ):
        if token.endswith(suffix) and len(token) > len(suffix):
            stem = token.removesuffix(suffix)
            if restore_pulli and stem and stem[-1] in _TAMIL_CONSONANTS:
                return stem + _TAMIL_PULLI
            return stem

    if token.endswith("ை") and len(token) >= 4 and token[-2] in _TAMIL_CONSONANTS:
        return token[:-1] + _TAMIL_PULLI

    return token


def strip_tamil_currency_suffix(token: str) -> str:
    """Strip Tamil plural, case, and clitic suffixes from currency words (e.g. ரூபாய்க்கு -> ரூபாய்)."""
    if len(token) < 3:
        return token

    for suffix, restore_pulli in (
        ("்களுக்கு", True),
        ("களுக்கு", False),
        ("்கள்", True),
        ("கள்", False),
        ("ுக்கு", True),
        ("க்கு", False),
        ("யில்", False),
        ("ில்", True),
        ("ால்", True),
        ("யா", False),
        ("ை", True),
        ("ஐ", False),
    ):
        if token.endswith(suffix) and len(token) > len(suffix):
            stem = token.removesuffix(suffix)
            if restore_pulli and stem and stem[-1] in _TAMIL_CONSONANTS:
                return stem + _TAMIL_PULLI
            return stem

    return strip_tamil_case_suffix(token)


def _format_display_token(token: str) -> str:
    """Title-case Latin tokens while leaving Indic script tokens unchanged."""
    if token.isascii():
        return token.title()
    return token


def extract_name(
    tokens: list[str],
    excluded_indices: set[int],
    known_words: set[str],
    honorifics: set[str],
) -> str | None:
    """Extract up to 3 remaining tokens as a customer name."""
    name_tokens: list[str] = []
    for idx, tok in enumerate(tokens):
        if idx in excluded_indices:
            continue
        if tok in known_words or tok in honorifics:
            continue
        cleaned = strip_tamil_case_suffix(tok)
        if not cleaned or cleaned in known_words or cleaned in honorifics:
            continue
        name_tokens.append(_format_display_token(cleaned))
        if len(name_tokens) == 3:
            break

    return " ".join(name_tokens) if name_tokens else None


def _levenshtein(a: str, b: str) -> int:
    """Compute Levenshtein edit distance between two short strings."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)

    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def match_customer_name(
    name: str | None,
    candidates: list[CustomerCandidate],
) -> NameMatchResult:
    """Match a spoken name against existing customer phonetic keys.

    Tiers (design.md 6.5):
    1. Exact phonetic key (1 customer) -> existing
    2. Exact phonetic key (multiple customers) -> near
    3. Edit distance 1 on keys of length >= 3 -> near
    4. Otherwise -> new (or none if no name)
    """
    if not name or not name.strip():
        return NameMatchResult(status="none")

    key = phonetic_key(name)
    if not key:
        return NameMatchResult(status="new")

    exact_by_id: dict[int, CustomerCandidate] = {}
    for cand in candidates:
        if cand.phonetic_key == key and cand.customer_id not in exact_by_id:
            exact_by_id[cand.customer_id] = cand

    if len(exact_by_id) == 1:
        only = next(iter(exact_by_id.values()))
        return NameMatchResult(
            status="existing",
            customer_id=only.customer_id,
            display_name=only.display_name,
        )

    if len(exact_by_id) > 1:
        return NameMatchResult(
            status="near",
            candidates=tuple(exact_by_id.values()),
        )

    if len(key) >= 3:
        near_by_id: dict[int, CustomerCandidate] = {}
        for cand in candidates:
            if (
                len(cand.phonetic_key) >= 3
                and _levenshtein(key, cand.phonetic_key) == 1
                and cand.customer_id not in near_by_id
            ):
                near_by_id[cand.customer_id] = cand

        if near_by_id:
            return NameMatchResult(
                status="near",
                candidates=tuple(near_by_id.values()),
            )

    return NameMatchResult(status="new")
