"""Rule-based intent and slot parser for Voice Khata."""

import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from app.languages import LANGUAGE_REGISTRY, get_nlu_supported_codes
from app.nlu.lexicon import load_lexicon, load_numbers_data
from app.nlu.names import (
    _levenshtein,
    extract_leftover_tokens,
    extract_name,
    strip_tamil_case_suffix,
    strip_tamil_currency_suffix,
)
from app.nlu.normalize import (
    detect_script_languages,
    fold_tamil_variants,
    normalize_text,
    tokenize,
)
from app.nlu.numbers import select_amount
from app.nlu.translit import phonetic_key

_BASE_SELF_PRONOUNS = {"i", "me", "my", "main", "मैं", "நான்"}
_AMBIGUOUS_UDHAR_TOKEN = "उधर"
_BASE_AMOUNT_REQUIRED_PAYMENT_WORDS = {
    "வந்தது", "வந்துச்சு", "வந்ததுங்க", "வந்திருக்கு",
    "vandhuchu", "vandhadhu", "vanthuchu", "vanthathu",
}
_WAKE_PHONETIC_KEYS = {"KT", "KNK"}
_BASE_WAKE_EXACT_TOKENS = {
    "खाता", "खाते", "बही", "बहीखाता", "कथा", "काटा",
    "கணக்கு", "கதா", "காதா", "காட்டா",
    "khata", "khate", "bahi", "bahikhata", "katha", "kaata",
    "kanakku", "kanaku", "kaatha", "kaatta",
}
_BASE_WAKE_GREETING_PREFIXES = {
    "hey", "hi", "ok", "okay", "hello",
    "ஏய்", "ஹே", "ஹலோ", "வணக்கம்",
    "हे", "हाय", "ओके", "हेलो", "हलो", "नमस्ते",
}
_BASE_TRAILING_LARGE_CONFIRM_WORDS = {
    "confirm", "confirmed", "कन्फर्म", "कन्फ़र्म", "கன்ஃபர்ம்",
    "pakka", "पक्का", "உறுதி", "urudhi",
}
_BASE_TRAILING_CONFIRM_WORDS = {
    "yes", "यस", "எஸ்",
    "save", "सेव", "சேவ்",
    "haan", "हाँ", "हां",
    "ஆம்", "aam", "சரி", "sari", "seri",
} | _BASE_TRAILING_LARGE_CONFIRM_WORDS
_WEAK_OWE_MISHEARINGS = {"iwe", "oh", "ow", "o", "oe", "owl"}
_BASE_STRUCTURAL_QUESTION_WORDS = {
    "what", "kitna", "कितना", "kitni", "कितनी",
    "எவ்வளவு", "எவ்ளோ", "எத்தனை",
    "evvalavu", "evlo", "evalo", "ethana",
}
ALL_SUPPORTED_LANGUAGES: tuple[str, ...] = get_nlu_supported_codes()

_BASE_LANG_TOKEN_MAP: dict[str, str] = {
    "english": "en-IN",
    "इंग्लिश": "en-IN",
    "अंग्रेजी": "en-IN",
    "अंग्रेज़ी": "en-IN",
    "ஆங்கிலம்": "en-IN",
    "இங்கிலீஷ்": "en-IN",
    "hindi": "hi-IN",
    "हिन्दी": "hi-IN",
    "हिंदी": "hi-IN",
    "ஹிந்தி": "hi-IN",
    "இந்தி": "hi-IN",
    "tamil": "ta-IN",
    "தமிழ்": "ta-IN",
    "तमिल": "ta-IN",
}

_BASE_ORDINAL_1 = {
    "1", "one", "first", "ek", "pehla", "pehli",
    "एक", "पहला", "पहली",
    "ஒன்று", "ஒரு", "ஒண்ணு", "முதல்", "முதலாவது",
}
_BASE_ORDINAL_2 = {
    "2", "two", "second", "do", "doosra", "doosri", "dusra",
    "दो", "दूसरा", "दूसरी",
    "இரண்டு", "ரெண்டு", "இரண்டாவது",
}
_BASE_ORDINAL_3 = {
    "3", "three", "third", "teen", "teesra", "teesri",
    "तीन", "तीसरा", "तीसरी",
    "மூன்று", "மூணு", "மூன்றாவது",
}


@lru_cache(maxsize=1)
def _aggregate_lexicon_sets() -> dict[str, object]:
    """Build combined multilingual token sets dynamically from all active NLU lexicons."""
    self_pronouns = set(_BASE_SELF_PRONOUNS)
    amount_req_payment = set(_BASE_AMOUNT_REQUIRED_PAYMENT_WORDS)
    wake_tokens = set(_BASE_WAKE_EXACT_TOKENS)
    wake_greetings = set(_BASE_WAKE_GREETING_PREFIXES)
    trailing_large = set(_BASE_TRAILING_LARGE_CONFIRM_WORDS)
    trailing_confirm = set(_BASE_TRAILING_CONFIRM_WORDS)
    question_words = set(_BASE_STRUCTURAL_QUESTION_WORDS)
    ord_1 = set(_BASE_ORDINAL_1)
    ord_2 = set(_BASE_ORDINAL_2)
    ord_3 = set(_BASE_ORDINAL_3)
    lang_map = dict(_BASE_LANG_TOKEN_MAP)

    for entry in LANGUAGE_REGISTRY:
        if entry.phase != 1:
            continue
        lang_map[entry.english_name.lower().split()[0]] = entry.code
        lang_map[entry.native_name.lower()] = entry.code
        for alias in entry.aliases:
            if len(alias) > 2:
                lang_map[alias.lower()] = entry.code
        if entry.lexicon_file:
            lex = load_lexicon(entry.code)
            self_pronouns.update(lex.get("self_pronouns", []))
            amount_req_payment.update(lex.get("amount_required_payment_words", []))
            wake_tokens.update(lex.get("wake_words", []))
            wake_greetings.update(lex.get("wake_greetings", []))
            trailing_large.update(lex.get("large_confirm_words", []))
            trailing_confirm.update(lex.get("trailing_confirm_words", []))
            question_words.update(lex.get("question_words", []))
            ord_1.update(lex.get("ordinal_1", []))
            ord_2.update(lex.get("ordinal_2", []))
            ord_3.update(lex.get("ordinal_3", []))

    lang_map["bangla"] = "bn-IN"
    lang_map["oriya"] = "od-IN"
    lang_map["odia"] = "od-IN"
    return {
        "self_pronouns": self_pronouns,
        "amount_req_payment": amount_req_payment,
        "wake_tokens": wake_tokens,
        "wake_greetings": wake_greetings,
        "trailing_large": trailing_large,
        "trailing_confirm": trailing_confirm | trailing_large,
        "question_words": question_words,
        "ord_1": ord_1,
        "ord_2": ord_2,
        "ord_3": ord_3,
        "lang_map": lang_map,
    }


_AGG = _aggregate_lexicon_sets()
_SELF_PRONOUNS: set[str] = _AGG["self_pronouns"]  # type: ignore[assignment]
_AMOUNT_REQUIRED_PAYMENT_WORDS: set[str] = _AGG["amount_req_payment"]  # type: ignore[assignment]
_WAKE_EXACT_TOKENS: set[str] = _AGG["wake_tokens"]  # type: ignore[assignment]
_WAKE_GREETING_PREFIXES: set[str] = _AGG["wake_greetings"]  # type: ignore[assignment]
_TRAILING_LARGE_CONFIRM_WORDS: set[str] = _AGG["trailing_large"]  # type: ignore[assignment]
_TRAILING_CONFIRM_WORDS: set[str] = _AGG["trailing_confirm"]  # type: ignore[assignment]
_STRUCTURAL_QUESTION_WORDS: set[str] = _AGG["question_words"]  # type: ignore[assignment]
_LANG_TOKEN_MAP: dict[str, str] = _AGG["lang_map"]  # type: ignore[assignment]
_ORDINAL_1: set[str] = _AGG["ord_1"]  # type: ignore[assignment]
_ORDINAL_2: set[str] = _AGG["ord_2"]  # type: ignore[assignment]
_ORDINAL_3: set[str] = _AGG["ord_3"]  # type: ignore[assignment]


@dataclass(frozen=True)
class ParsedUtterance:
    """Structured result of parsing one utterance (or best alternative)."""

    intent: str
    slots: dict[str, str | int | None] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    confidence: float = 0.0
    normalized_text: str = ""
    candidate_name: str | None = None
    trailing_confirm: bool = False
    trailing_large_confirm: bool = False
    leftover_tokens: tuple[str, ...] = ()


def _build_keyword_sets(language: str) -> dict[str, set[str]]:
    lex = load_lexicon(language)
    out: dict[str, set[str]] = {}
    for key, values in lex.items():
        expanded = set(values)
        for item in values:
            if " " not in item:
                expanded.add(fold_tamil_variants(item))
        out[key] = expanded
    return out


def _get_all_number_words() -> set[str]:
    data = load_numbers_data()
    base = (
        set(data["values"])
        | set(data["compound_hundreds"])
        | set(data.get("compound_thousands", {}))
        | set(data["multipliers"])
        | set(data["standalone_fractionals"])
        | set(data["prefix_fractionals"])
    )
    return base | {fold_tamil_variants(w) for w in base}


def _is_currency_word(token: str, currency_words: set[str]) -> bool:
    """Return True if `token` is a currency word or a Tamil case-suffixed currency word."""
    if token in currency_words:
        return True
    folded = fold_tamil_variants(token)
    if folded in currency_words:
        return True
    stripped = strip_tamil_currency_suffix(token)
    return stripped != token and (
        stripped in currency_words or fold_tamil_variants(stripped) in currency_words
    )


def _is_fuzzy_post_amount_currency(
    token: str,
    known_customer_keys: set[str] | None = None,
) -> bool:
    """Match a post-amount currency word whose phonetic key starts with RP/RB (<= 3 consonants).

    Examples: rupee, rupai, rupaya, rubay, rubaya, ruba, rupa, ரூபாய், ரூபா, ருபாய்.
    Never matches a token whose phonetic key matches a known customer (e.g. 'Rupesh').
    """
    raw_key = phonetic_key(token)
    if known_customer_keys and raw_key and raw_key in known_customer_keys:
        return False

    cleaned = strip_tamil_currency_suffix(token)
    key = phonetic_key(cleaned)
    if known_customer_keys and key and key in known_customer_keys:
        return False

    return bool(key) and key.startswith(("RP", "RB")) and 2 <= len(key) <= 3


def _starts_with_combining_mark(text: str) -> bool:
    return bool(text) and unicodedata.category(text[0]).startswith("M")


def split_glued_tokens(tokens: list[str], language: str = "en-IN") -> list[str]:
    """Split glued number/currency/type compounds without ever splitting proper names.

    Examples:
    - 'सौजमा' -> ['सौ', 'जमा']
    - 'पाँचसौ' -> ['पाँच', 'सौ']
    - 'இருநூறுரூபாய்' -> ['இருநூறு', 'ரூபாய்']
    - 'ஆறுமுகம்' (proper name starting with 'ஆறு') -> ['ஆறுமுகம்'] (never split)
    """
    kw = _build_keyword_sets(language)
    number_words = _get_all_number_words()
    strict_credit = kw["credit_words"] - {_AMBIGUOUS_UDHAR_TOKEN}
    type_words = strict_credit | kw["payment_words"] | _AMOUNT_REQUIRED_PAYMENT_WORDS
    currency_words = kw["currency_words"]

    recognised = (
        type_words
        | number_words
        | currency_words
        | kw["balance_words"]
        | kw["today_words"]
        | kw["total_words"]
        | kw["undo_words"]
        | kw["yes_words"]
        | kw["no_words"]
        | kw["stop_words"]
        | kw["honorifics"]
        | kw["particles_giver_is_customer"]
        | kw["particles_giver_is_shop"]
        | {"gave", _AMBIGUOUS_UDHAR_TOKEN}
    )

    glue_vocab = {w for w in (type_words | number_words | currency_words) if " " not in w}

    def is_valid_glue_part(part: str) -> bool:
        if part in glue_vocab or fold_tamil_variants(part) in glue_vocab:
            return True
        return _is_currency_word(part, currency_words)

    anchors = sorted(
        {w for w in glue_vocab if len(w) >= 3},
        key=len,
        reverse=True,
    )

    out: list[str] = []
    for tok in tokens:
        if (
            len(tok) < 4
            or tok.isdigit()
            or tok in recognised
            or fold_tamil_variants(tok) in recognised
            or _is_currency_word(tok, currency_words)
        ):
            out.append(tok)
            continue

        split_pair: tuple[str, str] | None = None
        for anchor in anchors:
            if len(anchor) >= len(tok):
                continue

            if tok.startswith(anchor):
                rem = tok[len(anchor) :]
                if (
                    len(rem) >= 2
                    and not _starts_with_combining_mark(rem)
                    and is_valid_glue_part(rem)
                ):
                    split_pair = (anchor, rem)
                    break

            if tok.endswith(anchor):
                rem = tok[: len(tok) - len(anchor)]
                if (
                    len(rem) >= 2
                    and not _starts_with_combining_mark(anchor)
                    and is_valid_glue_part(rem)
                ):
                    split_pair = (rem, anchor)
                    break

            folded_tok = fold_tamil_variants(tok)
            folded_anchor = fold_tamil_variants(anchor)
            if folded_tok != tok and len(folded_anchor) >= 3:
                for cut in range(2, len(tok) - 1):
                    left, right = tok[:cut], tok[cut:]
                    if (
                        not _starts_with_combining_mark(right)
                        and max(len(left), len(right)) >= 3
                        and is_valid_glue_part(left)
                        and is_valid_glue_part(right)
                    ):
                        split_pair = (left, right)
                        break
                if split_pair is not None:
                    break

        if split_pair is not None:
            out.extend(split_pair)
        else:
            out.append(tok)

    return out


def _is_adjacent_to(start: int, end: int, tokens: list[str], words: set[str]) -> bool:
    left = tokens[start - 1] if start > 0 else ""
    right = tokens[end] if end < len(tokens) else ""
    return left in words or right in words


def _resolve_gave_intent(tokens: list[str], known_non_names: set[str]) -> str:
    """Disambiguate English 'gave': 'Ramesh gave 100' -> payment, 'I gave Ramesh 100' -> credit."""
    gave_idx = tokens.index("gave")
    before = tokens[:gave_idx]
    for tok in before:
        if tok in _SELF_PRONOUNS:
            return "ADD_CREDIT"
    for tok in before:
        if tok not in known_non_names and not tok.isdigit():
            return "ADD_PAYMENT"
    return "ADD_CREDIT"


def _find_fuzzy_type_matches(
    tokens: list[str],
    excluded_indices: set[int],
    known_words: set[str],
    credit_words: set[str],
    payment_words: set[str],
) -> tuple[bool, bool, set[int]]:
    """Match Latin tokens of length >= 5 within edit distance 1 of a lexicon type word.

    Only called when an amount is present in the sentence.
    Returns `(fuzzy_credit, fuzzy_payment, matched_token_indices)`.
    """
    latin_credit = {w for w in credit_words if w.isascii() and w.isalpha() and len(w) >= 4}
    latin_payment = {w for w in payment_words if w.isascii() and w.isalpha() and len(w) >= 4}

    fuzzy_credit = False
    fuzzy_payment = False
    matched_indices: set[int] = set()

    for idx, tok in enumerate(tokens):
        if idx in excluded_indices or tok in known_words:
            continue
        if not (tok.isascii() and tok.isalpha() and len(tok) >= 5):
            continue

        if any(_levenshtein(tok, target) == 1 for target in latin_credit):
            fuzzy_credit = True
            matched_indices.add(idx)
        elif any(_levenshtein(tok, target) == 1 for target in latin_payment):
            fuzzy_payment = True
            matched_indices.add(idx)

    return fuzzy_credit, fuzzy_payment, matched_indices


def _detect_ordinal_index(token_set: set[str]) -> int | None:
    if token_set & _ORDINAL_1:
        return 1
    if token_set & _ORDINAL_2:
        return 2
    if token_set & _ORDINAL_3:
        return 3
    return None


def _resolve_last_type_token(
    tokens: list[str],
    strict_credit_words: set[str],
    payment_words: set[str],
) -> str | None:
    """Return the last type keyword mentioned in `tokens` (for 'credit nahi, payment')."""
    last_type: str | None = None
    for tok in tokens:
        if tok in payment_words:
            last_type = "payment"
        elif tok in strict_credit_words:
            last_type = "credit"
    return last_type


def _match_lexicon_entries(
    token_set: set[str],
    norm: str,
    entries: set[str],
) -> tuple[bool, set[str]]:
    """Match single-token and multi-token entries (such as 'how much' or 'i owe').

    Returns `(matched_any, matched_phrase_component_tokens)`.
    """
    matched = False
    phrase_tokens: set[str] = set()
    padded = f" {norm} "
    for entry in entries:
        if " " in entry:
            if f" {entry} " in padded:
                matched = True
                phrase_tokens.update(entry.split())
        elif entry in token_set:
            matched = True
    return matched, phrase_tokens


def _has_balance_question_phrase(token_set: set[str], norm: str) -> bool:
    """Return True if text contains a balance question word/phrase across en, hi, or ta."""
    if " how much " in f" {norm} ":
        return True
    return bool(token_set & _STRUCTURAL_QUESTION_WORDS)


def _parse_single(
    text: str,
    language: str,
    expecting: str,
    pending: dict | None,
    known_customer_keys: set[str] | None = None,
) -> ParsedUtterance:
    norm = normalize_text(text)
    raw_tokens = tokenize(text)
    if not raw_tokens:
        return ParsedUtterance(
            intent="UNKNOWN",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.0,
            normalized_text=norm,
        )

    tokens = split_glued_tokens(raw_tokens, language)
    if tokens != raw_tokens:
        norm = " ".join(tokens)

    kw = _build_keyword_sets(language)
    folded_tokens = [fold_tamil_variants(t) for t in tokens]
    token_set = set(tokens) | set(folded_tokens)

    matched_currency_tokens = {
        t for t in tokens if _is_currency_word(t, kw["currency_words"])
    }
    effective_currency_words = kw["currency_words"] | matched_currency_tokens

    stop_session_words = kw.get("stop_words_session", set())
    choose_words = kw.get("choose_words", set())
    ordinal_words = kw.get("ordinal_words", set())
    large_confirm_words = kw.get("large_confirm_words", set())
    language_names = kw.get("language_names", set())
    show_words = kw.get("show_words", set())
    top_owed_words = kw.get("top_owed_words", set())
    total_owed_words = kw.get("total_owed_words", kw["total_words"])
    back_words = kw.get("back_words", set())
    correction_words = kw.get("correction_words", set())

    # 0A. Language switch by voice (R22.1: works at any time in any expecting mode)
    matched_lang_tokens = set(tokens) & set(_LANG_TOKEN_MAP)
    if matched_lang_tokens and len(tokens) <= 3:
        lang_tok = next(t for t in tokens if t in _LANG_TOKEN_MAP)
        return ParsedUtterance(
            intent="SWITCH_LANGUAGE",
            slots={
                "type": None,
                "amount": None,
                "name": None,
                "language": _LANG_TOKEN_MAP[lang_tok],
            },
            missing=[],
            confidence=0.95,
            normalized_text=norm,
        )

    # 0B. Session stop words (R16.3: bas, band karo, done, stop, போதும், நிறுத்து)
    if (token_set & stop_session_words) and len(tokens) <= 3:
        non_stop = token_set - stop_session_words - kw["stop_words"]
        if not non_stop:
            return ParsedUtterance(
                intent="STOP",
                slots={"type": None, "amount": None, "name": None},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )

    # Extract amount early for context-aware checks
    context_words = (
        effective_currency_words
        | kw["credit_words"]
        | kw["payment_words"]
        | _AMOUNT_REQUIRED_PAYMENT_WORDS
        | kw["particles_giver_is_customer"]
        | kw["particles_giver_is_shop"]
        | correction_words
    )
    amount_match, multiple_numbers = select_amount(tokens, context_words)
    amount = amount_match.value if amount_match else None

    excluded_indices: set[int] = set()
    if amount_match is not None:
        excluded_indices.update(range(amount_match.start, amount_match.end))
        # STEP 3: Fuzzy post-amount currency (strictly the token directly after the amount,
        # never before the amount, and never if it matches a known customer)
        post_amt_idx = amount_match.end
        if post_amt_idx < len(tokens):
            post_tok = tokens[post_amt_idx]
            if _is_fuzzy_post_amount_currency(post_tok, known_customer_keys):
                excluded_indices.add(post_amt_idx)
                effective_currency_words = effective_currency_words | {post_tok}

    # H2: Detect trailing confirm word at the end of a command ("Ramesh 200 credit yes/save/confirm")
    has_trailing_confirm = False
    has_trailing_large_confirm = False
    if expecting == "command" and len(tokens) >= 3:
        last_tok = tokens[-1]
        last_folded = fold_tamil_variants(last_tok)
        if (
            last_tok in _TRAILING_CONFIRM_WORDS
            or last_folded in _TRAILING_CONFIRM_WORDS
        ) and (len(tokens) - 1) not in excluded_indices:
            has_trailing_confirm = True
            has_trailing_large_confirm = (
                last_tok in _TRAILING_LARGE_CONFIRM_WORDS
                or last_folded in _TRAILING_LARGE_CONFIRM_WORDS
            )
            excluded_indices.add(len(tokens) - 1)

    strict_credit_words = kw["credit_words"] - {_AMBIGUOUS_UDHAR_TOKEN}

    all_known = (
        kw["credit_words"]
        | kw["payment_words"]
        | _AMOUNT_REQUIRED_PAYMENT_WORDS
        | kw["balance_words"]
        | kw["today_words"]
        | kw["total_words"]
        | kw["undo_words"]
        | effective_currency_words
        | kw["stop_words"]
        | kw["particles_giver_is_customer"]
        | kw["particles_giver_is_shop"]
        | stop_session_words
        | choose_words
        | large_confirm_words
        | language_names
        | show_words
        | top_owed_words
        | total_owed_words
        | back_words
        | correction_words
        | {"gave", _AMBIGUOUS_UDHAR_TOKEN}
    )

    # 1A. Choosing between customer candidates (expecting == "choose", R19)
    if expecting == "choose":
        ord_idx = _detect_ordinal_index(token_set)
        if ord_idx is not None:
            return ParsedUtterance(
                intent="CHOOSE",
                slots={"type": None, "amount": amount, "name": None, "index": ord_idx},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )
        if amount is not None:
            return ParsedUtterance(
                intent="CHOOSE",
                slots={
                    "type": None,
                    "amount": amount,
                    "name": None,
                    "index": amount if amount in (1, 2, 3) else None,
                },
                missing=[],
                confidence=0.90,
                normalized_text=norm,
            )
        if token_set & kw["yes_words"]:
            return ParsedUtterance(
                intent="YES",
                slots={"type": None, "amount": None, "name": None},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )
        if token_set & kw["no_words"]:
            return ParsedUtterance(
                intent="NO",
                slots={"type": None, "amount": None, "name": None},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )

    # 1B. Confirmation & Large-Amount Confirmation modes (R18, R20, section 3.2)
    # Priority when expecting in ("confirm", "large_confirm"):
    # STOP and language names first (handled above), then CORRECT, then CONFIRM_LARGE / YES / NO.
    if expecting in ("confirm", "large_confirm"):
        has_no = bool(token_set & kw["no_words"])
        has_corr_word = bool(token_set & correction_words)
        corr_type = _resolve_last_type_token(tokens, strict_credit_words, kw["payment_words"])
        corr_known = all_known | kw["yes_words"] | kw["no_words"] | ordinal_words
        corr_name = extract_name(tokens, excluded_indices, corr_known, kw["honorifics"])

        if (has_no or has_corr_word) and any(
            v is not None for v in (amount, corr_type, corr_name)
        ):
            return ParsedUtterance(
                intent="CORRECT",
                slots={"type": corr_type, "amount": amount, "name": corr_name},
                missing=[],
                confidence=0.90,
                normalized_text=norm,
            )

        if token_set & large_confirm_words:
            return ParsedUtterance(
                intent="CONFIRM_LARGE",
                slots={"type": None, "amount": None, "name": None},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )

        if token_set & kw["yes_words"]:
            return ParsedUtterance(
                intent="YES",
                slots={"type": None, "amount": None, "name": None},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )

        if has_no:
            return ParsedUtterance(
                intent="NO",
                slots={"type": None, "amount": None, "name": None},
                missing=[],
                confidence=0.95,
                normalized_text=norm,
            )

    # 2. Undo intent
    if token_set & kw["undo_words"]:
        return ParsedUtterance(
            intent="UNDO",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.85,
            normalized_text=norm,
        )

    # 3A. Back navigation (R21.4: "back", "wapas", "பின்னால்")
    if (token_set & back_words) and amount is None:
        return ParsedUtterance(
            intent="BACK",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.90,
            normalized_text=norm,
        )

    # 3B. Today's total (today + total, no name needed)
    if (token_set & kw["today_words"]) and (token_set & kw["total_words"]):
        return ParsedUtterance(
            intent="QUERY_TODAY",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.90,
            normalized_text=norm,
        )

    # 3C. Who owes the most / top owed (R21.2)
    has_top_word = bool(token_set & top_owed_words)
    has_balance_word, balance_phrase_tokens = _match_lexicon_entries(
        token_set, norm, kw["balance_words"]
    )
    has_strong_balance_word, _ = _match_lexicon_entries(
        token_set, norm, kw["balance_words"] - _WEAK_OWE_MISHEARINGS
    )
    has_question_phrase = _has_balance_question_phrase(token_set, norm)

    if (
        has_top_word
        and (has_balance_word or len(token_set & top_owed_words) >= 2)
        and amount is None
    ):
        return ParsedUtterance(
            intent="QUERY_TOP_OWED",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.90,
            normalized_text=norm,
        )

    # 3D. Total baaki / total owed across all customers (R21.3)
    if (
        (token_set & total_owed_words)
        and has_strong_balance_word
        and not (token_set & kw["today_words"])
        and amount is None
    ):
        return ParsedUtterance(
            intent="QUERY_TOTAL_OWED",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.90,
            normalized_text=norm,
        )

    # Fuzzy type matching for Latin tokens of length >= 5, ONLY when sentence has an amount
    fuzzy_credit = False
    fuzzy_payment = False
    if amount is not None:
        fuzzy_credit, fuzzy_payment, fuzzy_indices = _find_fuzzy_type_matches(
            tokens,
            excluded_indices,
            all_known | kw["honorifics"],
            strict_credit_words,
            kw["payment_words"],
        )
        excluded_indices.update(fuzzy_indices)

    name_known = all_known | balance_phrase_tokens | _STRUCTURAL_QUESTION_WORDS | {"how", "much"}
    if expecting in ("slot_type", "choose"):
        name_known = name_known | ordinal_words
    leftovers = tuple(
        extract_leftover_tokens(tokens, excluded_indices, name_known, kw["honorifics"])
    )
    name = " ".join(leftovers[:3]) if leftovers else None

    # 4. Show customer's khata (R21.1: "Show Ramesh's khata", "Ramesh ka khata dikhao", "ரமேஷ் கணக்கு காட்டு")
    if (token_set & show_words) and name and amount is None:
        return ParsedUtterance(
            intent="SHOW_CUSTOMER",
            slots={"type": None, "amount": None, "name": name},
            missing=[],
            confidence=0.90,
            normalized_text=norm,
            leftover_tokens=leftovers,
        )

    # 5A. Balance query (keyword): balance word/phrase AND a name AND no amount
    if has_balance_word and name and amount is None:
        conf = 0.5 + 0.2 + 0.15
        return ParsedUtterance(
            intent="QUERY_BALANCE",
            slots={"type": None, "amount": None, "name": name},
            missing=[],
            confidence=round(conf, 2),
            normalized_text=norm,
            leftover_tokens=leftovers,
        )

    # 5B. Structural balance query: question phrase ("how much", "what", "kitna", "कितना",
    # "kitni", "எவ்வளவு", "evvalavu") + customer name + NO amount + NO credit or payment word
    has_explicit_credit_or_payment = bool(
        token_set & (strict_credit_words | kw["payment_words"])
    ) or ("gave" in token_set)
    if (
        has_question_phrase
        and name
        and amount is None
        and not has_explicit_credit_or_payment
    ):
        return ParsedUtterance(
            intent="QUERY_BALANCE",
            slots={"type": None, "amount": None, "name": name},
            missing=[],
            confidence=0.80,
            normalized_text=norm,
            leftover_tokens=leftovers,
        )

    # 6. Determine entry type (credit vs payment)
    effective_amount = amount if amount is not None else (pending or {}).get("amount")
    effective_name = name if name is not None else (pending or {}).get("name")
    has_amount_payment = bool(
        token_set & _AMOUNT_REQUIRED_PAYMENT_WORDS
    ) and (effective_amount is not None)

    has_giver_customer = bool(token_set & kw["particles_giver_is_customer"])
    has_giver_shop = bool(token_set & kw["particles_giver_is_shop"])
    has_payment = (
        bool(token_set & kw["payment_words"])
        or has_amount_payment
        or fuzzy_payment
    )
    has_strict_credit = bool(token_set & strict_credit_words) or fuzzy_credit
    has_udhar_mishearing = (
        (_AMBIGUOUS_UDHAR_TOKEN in token_set)
        and (effective_amount is not None)
        and (effective_name is not None)
    )
    has_credit = has_strict_credit or has_udhar_mishearing
    used_only_udhar_mishearing = has_udhar_mishearing and not has_strict_credit
    has_gave = "gave" in token_set

    entry_type: str | None = None
    unambiguous_type = False

    if has_gave:
        entry_type = (
            "payment"
            if _resolve_gave_intent(tokens, all_known) == "ADD_PAYMENT"
            else "credit"
        )
        unambiguous_type = True
    elif has_giver_customer:
        entry_type = "payment"
        unambiguous_type = True
    elif has_giver_shop and not has_credit and has_payment:
        entry_type = "credit"
        unambiguous_type = True
    elif has_payment and not has_credit:
        entry_type = "payment"
        unambiguous_type = (
            not fuzzy_payment
            or bool(token_set & kw["payment_words"])
            or has_amount_payment
        )
    elif (has_credit and not has_payment) or (has_giver_shop and has_credit):
        entry_type = "credit"
        unambiguous_type = not used_only_udhar_mishearing

    # 7. Slot-filling modes: slot, slot_type, slot_amount, slot_name (R17)
    if expecting in ("slot", "slot_type", "slot_amount", "slot_name"):
        filled_type = entry_type
        filled_amount = amount
        filled_name = name

        # R17.2: Number shortcuts for missing type ("one"/ek/ஒன்று/pehla/first -> credit,
        # "two"/do/இரண்டு/doosra/second -> payment)
        wants_type = expecting == "slot_type" or (
            expecting == "slot" and not (pending or {}).get("type")
        )
        if wants_type and filled_type is None:
            ord_idx = _detect_ordinal_index(token_set)
            if ord_idx == 1:
                filled_type = "credit"
                if expecting == "slot_type" or filled_amount == 1:
                    filled_amount = None
            elif ord_idx == 2:
                filled_type = "payment"
                if expecting == "slot_type" or filled_amount == 2:
                    filled_amount = None

        if expecting == "slot_type":
            filled_amount = None
            filled_name = None
        elif expecting == "slot_amount":
            filled_name = None

        if any(v is not None for v in (filled_type, filled_amount, filled_name)):
            merged = dict(pending or {})
            if filled_type is not None:
                merged["type"] = filled_type
            if filled_amount is not None:
                merged["amount"] = filled_amount
            if filled_name is not None:
                merged["name"] = filled_name
            missing_after: list[str] = []
            if not merged.get("name"):
                missing_after.append("name")
            if not merged.get("type"):
                missing_after.append("type")
            if not merged.get("amount"):
                missing_after.append("amount")
            return ParsedUtterance(
                intent="FILL_SLOT",
                slots={
                    "type": merged.get("type"),
                    "amount": merged.get("amount"),
                    "name": merged.get("name"),
                },
                missing=missing_after,
                confidence=0.85,
                normalized_text=norm,
            )

    # 7B. Correction words used in command mode ("change amount to 300", "naam Rakesh")
    # Avoid hijacking full transaction sentences ("Ramesh ke naam 250 udhaar likho") unless an edit verb appears.
    _explicit_corr_verbs = {
        "change", "correct", "badlo", "badal", "badla", "badlao",
        "बदलो", "बदल", "बदला", "बदलाओ", "மாற்று",
        "বদলাও", "ঠিক", "બદલો", "બદલાવો", "સુધારો",
        "ಬದಲಾಯಿಸಿ", "ಸರಿಪಡಿಸಿ", "മാറ്റൂ", "തിരുത്തൂ",
        "दुरुस्त", "ବଦଳାଅ", "ਬਦਲੋ", "మార్చండి", "సరిచేయండి",
    }
    if (token_set & correction_words) and any(
        v is not None for v in (amount, entry_type, name)
    ) and (entry_type is None or amount is None or bool(token_set & _explicit_corr_verbs)):
        return ParsedUtterance(
            intent="CORRECT",
            slots={"type": entry_type, "amount": amount, "name": name},
            missing=[],
            confidence=0.85,
            normalized_text=norm,
        )

    # 7C. Direct CONFIRM_LARGE word ("confirm", "pakka", "உறுதி")
    if (token_set & large_confirm_words) and amount is None and name is None:
        return ParsedUtterance(
            intent="CONFIRM_LARGE",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.95,
            normalized_text=norm,
        )

    # 7D. Direct CHOOSE ordinal in command/choose fallback when single ordinal word is spoken
    if (token_set <= (ordinal_words | choose_words)) and _detect_ordinal_index(token_set) is not None:
        return ParsedUtterance(
            intent="CHOOSE",
            slots={
                "type": None,
                "amount": None,
                "name": None,
                "index": _detect_ordinal_index(token_set),
            },
            missing=[],
            confidence=0.90,
            normalized_text=norm,
        )

    # 8. Add credit / payment (or missing type)
    if entry_type is not None or (amount is not None and name is not None):
        missing: list[str] = []
        if entry_type is None:
            missing.append("type")
        if amount is None:
            missing.append("amount")
        if name is None:
            missing.append("name")

        intent = "ADD_PAYMENT" if entry_type == "payment" else "ADD_CREDIT"

        conf = 0.5
        if unambiguous_type:
            conf += 0.2
        elif used_only_udhar_mishearing:
            conf -= 0.1
        elif fuzzy_credit or fuzzy_payment:
            conf += 0.1

        if amount_match is not None and _is_adjacent_to(
            amount_match.start, amount_match.end, tokens, effective_currency_words
        ):
            conf += 0.15
        if name is not None:
            conf += 0.15
        if multiple_numbers:
            conf -= 0.1

        if name and any(strip_tamil_case_suffix(t) != t for t in tokens):
            conf = min(conf, 1.0)

        is_complete = not missing
        return ParsedUtterance(
            intent=intent,
            slots={"type": entry_type, "amount": amount, "name": name},
            missing=missing,
            confidence=round(max(0.0, min(1.0, conf)), 2),
            normalized_text=norm,
            trailing_confirm=bool(is_complete and has_trailing_confirm),
            trailing_large_confirm=bool(is_complete and has_trailing_large_confirm),
            leftover_tokens=leftovers,
        )

    # 9. Balance query even without a name (missing=["name"]) — strong balance words only
    if has_strong_balance_word and amount is None:
        return ParsedUtterance(
            intent="QUERY_BALANCE",
            slots={"type": None, "amount": None, "name": None},
            missing=["name"],
            confidence=0.60,
            normalized_text=norm,
        )

    return ParsedUtterance(
        intent="UNKNOWN",
        slots={"type": None, "amount": None, "name": None},
        missing=[],
        confidence=0.0,
        normalized_text=norm,
        candidate_name=(
            name
            if not (token_set & (kw["today_words"] | kw["total_words"] | top_owed_words))
            else None
        ),
        leftover_tokens=leftovers,
    )


def _is_wake_token(token: str) -> bool:
    if token in _WAKE_EXACT_TOKENS:
        return True
    stripped = strip_tamil_case_suffix(token)
    if stripped in _WAKE_EXACT_TOKENS:
        return True
    return phonetic_key(token) in _WAKE_PHONETIC_KEYS


def extract_wake_word(text: str) -> tuple[bool, str]:
    """Detect wake words in the leading tokens (H3).

    Supports:
    - Exact & phonetic wake words:
        Hindi: खाता, खाते, बही, कथा, काटा
        Tamil: கணக்கு, கதா, காதா, காட்டா
        English/Roman: khata, khate, bahi, kanakku, kata, katha, kaata
    - Optional greeting prefix: hey, hi, ok, okay, hello, हे, हेलो, हलो, ஏய், ஹே, ஹலோ
    - Two-word compound wake phrase: "बही खाता" / "bahi khata"
    Returns `(wake_matched, remaining_normalized_text)`.
    """
    raw_tokens = tokenize(text)
    if not raw_tokens:
        return False, ""

    idx = 0
    if raw_tokens[0] in _WAKE_GREETING_PREFIXES:
        idx = 1

    if idx >= len(raw_tokens) or not _is_wake_token(raw_tokens[idx]):
        return False, ""

    next_idx = idx + 1
    # Strip optional second wake word in compounds like "बही खाता" or "bahi khata"
    if next_idx < len(raw_tokens) and _is_wake_token(raw_tokens[next_idx]):
        next_idx += 1

    return True, " ".join(raw_tokens[next_idx:])


def has_recognised_vocabulary(text: str, language: str = "en-IN") -> bool:
    """Return True if `text` contains at least one recognised type, number, yes/no, or ordinal word."""
    raw_tokens = tokenize(text)
    if not raw_tokens:
        return False
    tokens = split_glued_tokens(raw_tokens, language)
    token_set = set(tokens)
    kw = _build_keyword_sets(language)

    strict_credit = kw["credit_words"] - {_AMBIGUOUS_UDHAR_TOKEN}
    vocab = (
        strict_credit
        | kw["payment_words"]
        | kw["yes_words"]
        | kw["no_words"]
        | kw.get("ordinal_words", set())
        | kw.get("large_confirm_words", set())
        | kw.get("correction_words", set())
    )
    if token_set & vocab:
        return True

    amount_match, _ = select_amount(tokens, kw["currency_words"] | strict_credit | kw["payment_words"])
    return amount_match is not None


def parse_utterance(
    text: str,
    language: str = "en-IN",
    expecting: str = "command",
    alternatives: list[str] | None = None,
    pending: dict | None = None,
    known_customer_keys: set[str] | None = None,
) -> ParsedUtterance:
    """Parse primary text and optional browser alternatives, keeping the highest confidence."""
    candidates = [text]
    if alternatives:
        candidates.extend(alt for alt in alternatives if alt and alt != text)

    best = _parse_single(
        candidates[0], language, expecting, pending, known_customer_keys
    )
    for alt in candidates[1:]:
        parsed = _parse_single(
            alt, language, expecting, pending, known_customer_keys
        )
        if parsed.confidence > best.confidence:
            best = parsed
    return best


def parse_utterance_multilang(
    text: str,
    language: str = "en-IN",
    languages_to_try: list[str] | None = None,
    expecting: str = "command",
    alternatives: list[str] | None = None,
    pending: dict | None = None,
    known_customer_keys: set[str] | None = None,
) -> tuple[ParsedUtterance, str]:
    """Parse `text` across `languages_to_try` (prioritizing `language` and detected script).

    - If `language` produces a non-UNKNOWN intent with confidence >= 0.6, it wins immediately.
    - Otherwise parses with script-detected / fallback languages in order and keeps the
      strictly higher confidence result (`language` wins ties).
    - Returns `(winning_parse, detected_language)`.
    """
    if languages_to_try:
        ordered_langs: list[str] = []
        if language in languages_to_try:
            ordered_langs.append(language)
        for lg in languages_to_try:
            if lg not in ordered_langs:
                ordered_langs.append(lg)
    else:
        script_langs = detect_script_languages(text)
        ordered_langs = [language]
        for lg in script_langs:
            if lg not in ordered_langs and lg in ALL_SUPPORTED_LANGUAGES:
                ordered_langs.append(lg)
        for lg in ("en-IN", "hi-IN", "ta-IN", *ALL_SUPPORTED_LANGUAGES):
            if lg not in ordered_langs:
                ordered_langs.append(lg)

    first_lang = ordered_langs[0]
    best_parsed = parse_utterance(
        text=text,
        language=first_lang,
        expecting=expecting,
        alternatives=alternatives,
        pending=pending,
        known_customer_keys=known_customer_keys,
    )
    best_lang = first_lang

    if best_parsed.intent != "UNKNOWN" and best_parsed.confidence >= 0.6:
        return best_parsed, best_lang

    for alt_lang in ordered_langs[1:]:
        cand_parsed = parse_utterance(
            text=text,
            language=alt_lang,
            expecting=expecting,
            alternatives=alternatives,
            pending=pending,
            known_customer_keys=known_customer_keys,
        )
        if cand_parsed.intent != "UNKNOWN" and (
            best_parsed.intent == "UNKNOWN"
            or cand_parsed.confidence > best_parsed.confidence
        ):
            best_parsed = cand_parsed
            best_lang = alt_lang

    return best_parsed, best_lang
