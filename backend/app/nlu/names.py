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
                # Collapse geminate consonant stem (e.g. கார்த்திக்குக்கு -> கார்த்திக்க -> கார்த்திக்)
                if (
                    len(stem) >= 3
                    and stem[-2] == _TAMIL_PULLI
                    and stem[-3] == stem[-1]
                ):
                    return stem[:-1]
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


def strip_indic_case_suffix(token: str) -> str:
    """Strip common regional postposition/case suffixes while keeping proper stems intact."""
    if not token or len(token) < 3:
        return token
    if any("\u0B80" <= ch <= "\u0BFF" for ch in token):
        return strip_tamil_case_suffix(token)

    # Kannada, Telugu, Malayalam, Marathi, Gujarati, Bengali, Punjabi, Odia suffixes
    # Only strip when remaining stem has at least 2 characters so short names are preserved.
    indic_suffixes = (
        # Kannada
        ("ಗೆ", "\u0C80", "\u0CFF"), ("ಕ್ಕೆ", "\u0C80", "\u0CFF"), ("ನಿಗೆ", "\u0C80", "\u0CFF"),
        ("ರಿಂದ", "\u0C80", "\u0CFF"), ("ಯಿಂದ", "\u0C80", "\u0CFF"), ("ಗಳ", "\u0C80", "\u0CFF"),
        # Telugu
        ("కు", "\u0C00", "\u0C7F"), ("కి", "\u0C00", "\u0C7F"), ("నుండి", "\u0C00", "\u0C7F"),
        ("గారికి", "\u0C00", "\u0C7F"), ("గారు", "\u0C00", "\u0C7F"),
        # Malayalam
        ("യ്ക്ക്", "\u0D00", "\u0D7F"), ("ക്ക്", "\u0D00", "\u0D7F"), ("ന്", "\u0D00", "\u0D7F"),
        ("യിൽ", "\u0D00", "\u0D7F"), ("യുടെ", "\u0D00", "\u0D7F"), ("ന്റെ", "\u0D00", "\u0D7F"),
        # Marathi / Devanagari unambiguous multi-char postpositions (avoid stripping -ना/-ला from names like मीना, कमला)
        ("कडून", "\u0900", "\u097F"), ("कडे", "\u0900", "\u097F"), ("च्या", "\u0900", "\u097F"),
        ("पासून", "\u0900", "\u097F"), ("साठी", "\u0900", "\u097F"), ("ने", "\u0900", "\u097F"),
        # Gujarati
        ("ને", "\u0A80", "\u0AFF"), ("થી", "\u0A80", "\u0AFF"), ("નું", "\u0A80", "\u0AFF"),
        ("ના", "\u0A80", "\u0AFF"), ("ની", "\u0A80", "\u0AFF"),
        # Bengali (longest suffixes first: "ের" before "র")
        ("থেকে", "\u0980", "\u09FF"), ("ের", "\u0980", "\u09FF"), ("কে", "\u0980", "\u09FF"),
        ("র", "\u0980", "\u09FF"),
        # Odia (longest suffixes first: "ଙ୍କୁ" before "କୁ")
        ("ଠାରୁ", "\u0B00", "\u0B7F"), ("ଙ୍କୁ", "\u0B00", "\u0B7F"), ("କୁ", "\u0B00", "\u0B7F"),
        ("ର", "\u0B00", "\u0B7F"),
        # Punjabi (Gurmukhi)
        ("ਨੂੰ", "\u0A00", "\u0A7F"), ("ਨੇ", "\u0A00", "\u0A7F"), ("ਤੋਂ", "\u0A00", "\u0A7F"),
        ("ਦਾ", "\u0A00", "\u0A7F"), ("ਦੀ", "\u0A00", "\u0A7F"),
    )
    for suffix, lo, hi in indic_suffixes:
        if any(lo <= ch <= hi for ch in token) and token.endswith(suffix):
            stem = token[: -len(suffix)]
            min_stem = 3 if suffix == "ने" else 2
            if len(stem) >= min_stem:
                return stem
    return token


def _format_display_token(token: str) -> str:
    """Title-case Latin tokens while leaving Indic script tokens unchanged."""
    if token.isascii():
        return token.title()
    return token


def extract_leftover_tokens(
    tokens: list[str],
    excluded_indices: set[int],
    known_words: set[str],
    honorifics: set[str],
) -> list[str]:
    """Return all cleaned unknown tokens left after removing known words and honorifics."""
    leftovers: list[str] = []
    for idx, tok in enumerate(tokens):
        if idx in excluded_indices:
            continue
        if tok in known_words or tok in honorifics:
            continue
        cleaned = strip_indic_case_suffix(tok)
        if not cleaned or cleaned in known_words or cleaned in honorifics:
            continue
        leftovers.append(_format_display_token(cleaned))
    return leftovers


def extract_name(
    tokens: list[str],
    excluded_indices: set[int],
    known_words: set[str],
    honorifics: set[str],
) -> str | None:
    """Extract up to 3 remaining tokens as a customer name."""
    name_tokens = extract_leftover_tokens(
        tokens, excluded_indices, known_words, honorifics
    )[:3]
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


def anchor_known_customer(
    leftover_tokens: list[str],
    fallback_name: str | None,
    candidates: list[CustomerCandidate],
) -> tuple[NameMatchResult, str | None]:
    """Anchor on any leftover token or adjacent pair matching a known customer's phonetic key.

    - Checks adjacent pairs first (for 2-word known names), then single tokens.
    - If a span's phonetic key exactly matches one known customer, uses that span as the
      name and discards all other leftover unknown tokens.
    - If multiple known customers match across spans/aliases, returns `status='near'` with
      all matching candidates.
    - Only if nothing matches any known customer's phonetic key, falls back to joining
      up to 3 leftover tokens (`fallback_name`) and running `match_customer_name`.
    """
    tokens = list(leftover_tokens) if leftover_tokens else (
        fallback_name.split() if fallback_name and fallback_name.strip() else []
    )
    if not tokens:
        return NameMatchResult(status="none"), None

    # 1. Check adjacent pairs first so two-word known names ("Ramesh Kumar") win over "Ramesh"
    if len(tokens) >= 2:
        pair_spans = [f"{tokens[i]} {tokens[i + 1]}" for i in range(len(tokens) - 1)]
        pair_matches: list[tuple[str, dict[int, CustomerCandidate]]] = []
        pair_customers: dict[int, CustomerCandidate] = {}
        for span in pair_spans:
            pkey = phonetic_key(span)
            if not pkey:
                continue
            exact: dict[int, CustomerCandidate] = {}
            for cand in candidates:
                if cand.phonetic_key == pkey and cand.customer_id not in exact:
                    exact[cand.customer_id] = cand
                    pair_customers[cand.customer_id] = cand
            if exact:
                pair_matches.append((span, exact))

        if len(pair_customers) == 1:
            chosen_span = pair_matches[0][0]
            only = next(iter(pair_customers.values()))
            return (
                NameMatchResult(
                    status="existing",
                    customer_id=only.customer_id,
                    display_name=only.display_name,
                ),
                chosen_span,
            )
        if len(pair_customers) > 1:
            return (
                NameMatchResult(
                    status="near",
                    candidates=tuple(pair_customers.values()),
                ),
                pair_matches[0][0],
            )

    # 2. Check individual tokens across all leftovers; discard all other unknown tokens on match
    single_matches: list[tuple[str, dict[int, CustomerCandidate]]] = []
    single_customers: dict[int, CustomerCandidate] = {}
    for tok in tokens:
        pkey = phonetic_key(tok)
        if not pkey:
            continue
        exact_tok: dict[int, CustomerCandidate] = {}
        for cand in candidates:
            if cand.phonetic_key == pkey and cand.customer_id not in exact_tok:
                exact_tok[cand.customer_id] = cand
                single_customers[cand.customer_id] = cand
        if exact_tok:
            single_matches.append((tok, exact_tok))

    if len(single_customers) == 1:
        chosen_tok = single_matches[0][0]
        only = next(iter(single_customers.values()))
        return (
            NameMatchResult(
                status="existing",
                customer_id=only.customer_id,
                display_name=only.display_name,
            ),
            chosen_tok,
        )

    if len(single_customers) > 1:
        chosen_tok = (
            single_matches[0][0]
            if len(single_matches) == 1
            else (fallback_name or " ".join(tokens[:3]))
        )
        return (
            NameMatchResult(
                status="near",
                candidates=tuple(single_customers.values()),
            ),
            chosen_tok,
        )

    # 3. Nothing matched a known customer's exact phonetic key -> fallback to joined leftovers
    joined = fallback_name or " ".join(tokens[:3])
    return match_customer_name(joined, candidates), joined
