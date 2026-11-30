"""Rule-based intent and slot parser for Voice Khata."""

import unicodedata
from dataclasses import dataclass, field

from app.nlu.lexicon import load_lexicon, load_numbers_data
from app.nlu.names import _levenshtein, extract_name, strip_tamil_case_suffix
from app.nlu.normalize import normalize_text, tokenize
from app.nlu.numbers import select_amount

_SELF_PRONOUNS = {"i", "me", "my", "main", "मैं", "நான்"}
_AMBIGUOUS_UDHAR_TOKEN = "उधर"


@dataclass(frozen=True)
class ParsedUtterance:
    """Structured result of parsing one utterance (or best alternative)."""

    intent: str
    slots: dict[str, str | int | None] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    confidence: float = 0.0
    normalized_text: str = ""
    candidate_name: str | None = None


def _build_keyword_sets(language: str) -> dict[str, set[str]]:
    lex = load_lexicon(language)
    return {k: set(v) for k, v in lex.items()}


def _get_all_number_words() -> set[str]:
    data = load_numbers_data()
    return (
        set(data["values"])
        | set(data["compound_hundreds"])
        | set(data["multipliers"])
        | set(data["standalone_fractionals"])
        | set(data["prefix_fractionals"])
    )


def _starts_with_combining_mark(text: str) -> bool:
    return bool(text) and unicodedata.category(text[0]).startswith("M")


def split_glued_tokens(tokens: list[str], language: str = "en-IN") -> list[str]:
    """Split unrecognised tokens of 5+ chars that start or end with a known 3+ char type/number word.

    Example: 'सौजमा' (5 chars) ends with 'जमा' (3 chars) -> ['सौ', 'जमा'].
    Arbitrary nonsense like 'शाहजमल' does not start or end with a type/number word and is left intact.
    """
    kw = _build_keyword_sets(language)
    number_words = _get_all_number_words()
    strict_credit = kw["credit_words"] - {_AMBIGUOUS_UDHAR_TOKEN}
    type_words = strict_credit | kw["payment_words"]

    recognised = (
        type_words
        | number_words
        | kw["balance_words"]
        | kw["today_words"]
        | kw["total_words"]
        | kw["undo_words"]
        | kw["yes_words"]
        | kw["no_words"]
        | kw["currency_words"]
        | kw["stop_words"]
        | kw["honorifics"]
        | kw["particles_giver_is_customer"]
        | kw["particles_giver_is_shop"]
        | {"gave", _AMBIGUOUS_UDHAR_TOKEN}
    )

    anchors = sorted(
        {w for w in (type_words | number_words) if len(w) >= 3 and " " not in w},
        key=len,
        reverse=True,
    )

    out: list[str] = []
    for tok in tokens:
        if len(tok) < 5 or tok.isdigit() or tok in recognised:
            out.append(tok)
            continue

        split_pair: tuple[str, str] | None = None
        for anchor in anchors:
            if len(anchor) >= len(tok):
                continue

            # Check prefix match: tok == anchor + rem
            if tok.startswith(anchor):
                rem = tok[len(anchor) :]
                if (
                    len(rem) >= 2
                    and not _starts_with_combining_mark(rem)
                    and not (anchor.isascii() and len(anchor) == 3 and rem not in recognised)
                ):
                    split_pair = (anchor, rem)
                    break

            # Check suffix match: tok == rem + anchor
            if tok.endswith(anchor):
                rem = tok[: len(tok) - len(anchor)]
                if (
                    len(rem) >= 2
                    and not _starts_with_combining_mark(anchor)
                    and not (anchor.isascii() and len(anchor) == 3 and rem not in recognised)
                ):
                    split_pair = (rem, anchor)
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


def _parse_single(
    text: str,
    language: str,
    expecting: str,
    pending: dict | None,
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
    token_set = set(tokens)

    # 1. Confirmation mode: check yes/no first (e.g. 'ji' / 'जी' means yes here).
    if expecting == "confirm":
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

    # 2. Undo intent
    if token_set & kw["undo_words"]:
        return ParsedUtterance(
            intent="UNDO",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.85,
            normalized_text=norm,
        )

    # 3. Today's total (today + total, no name needed)
    if (token_set & kw["today_words"]) and (token_set & kw["total_words"]):
        return ParsedUtterance(
            intent="QUERY_TODAY",
            slots={"type": None, "amount": None, "name": None},
            missing=[],
            confidence=0.90,
            normalized_text=norm,
        )

    # 4. Extract amount and name
    context_words = (
        kw["currency_words"]
        | kw["credit_words"]
        | kw["payment_words"]
        | kw["particles_giver_is_customer"]
        | kw["particles_giver_is_shop"]
    )
    amount_match, multiple_numbers = select_amount(tokens, context_words)
    amount = amount_match.value if amount_match else None

    excluded_indices: set[int] = set()
    if amount_match is not None:
        excluded_indices.update(range(amount_match.start, amount_match.end))

    all_known = (
        kw["credit_words"]
        | kw["payment_words"]
        | kw["balance_words"]
        | kw["today_words"]
        | kw["total_words"]
        | kw["undo_words"]
        | kw["currency_words"]
        | kw["stop_words"]
        | kw["particles_giver_is_customer"]
        | kw["particles_giver_is_shop"]
        | {"gave", _AMBIGUOUS_UDHAR_TOKEN}
    )
    if expecting == "confirm":
        all_known = all_known | kw["yes_words"] | kw["no_words"]

    strict_credit_words = kw["credit_words"] - {_AMBIGUOUS_UDHAR_TOKEN}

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

    name = extract_name(tokens, excluded_indices, all_known, kw["honorifics"])

    # 5. Balance query: balance word AND a name AND no amount
    has_balance_word = bool(token_set & kw["balance_words"])
    if has_balance_word and name and amount is None:
        conf = 0.5 + 0.2 + 0.15
        return ParsedUtterance(
            intent="QUERY_BALANCE",
            slots={"type": None, "amount": None, "name": name},
            missing=[],
            confidence=round(conf, 2),
            normalized_text=norm,
        )

    # 6. Determine entry type (credit vs payment)
    has_giver_customer = bool(token_set & kw["particles_giver_is_customer"])
    has_giver_shop = bool(token_set & kw["particles_giver_is_shop"])
    has_payment = bool(token_set & kw["payment_words"]) or fuzzy_payment
    has_strict_credit = bool(token_set & strict_credit_words) or fuzzy_credit
    effective_amount = amount if amount is not None else (pending or {}).get("amount")
    effective_name = name if name is not None else (pending or {}).get("name")
    # "उधर" is accepted as credit ONLY when both an amount and a name are present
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
        # e.g. Hindi "को ... दिए" -> shopkeeper gave to customer -> credit
        entry_type = "credit"
        unambiguous_type = True
    elif has_payment and not has_credit:
        entry_type = "payment"
        unambiguous_type = not fuzzy_payment or bool(token_set & kw["payment_words"])
    elif (has_credit and not has_payment) or (has_giver_shop and has_credit):
        entry_type = "credit"
        unambiguous_type = not used_only_udhar_mishearing

    # 7. Slot-filling mode when expecting="slot"
    if expecting == "slot":
        filled_type = entry_type
        filled_amount = amount
        filled_name = name
        if any(v is not None for v in (filled_type, filled_amount, filled_name)):
            merged = dict(pending or {})
            if filled_type is not None:
                merged["type"] = filled_type
            if filled_amount is not None:
                merged["amount"] = filled_amount
            if filled_name is not None:
                merged["name"] = filled_name
            missing_after: list[str] = []
            if not merged.get("type"):
                missing_after.append("type")
            if not merged.get("amount"):
                missing_after.append("amount")
            if not merged.get("name"):
                missing_after.append("name")
            return ParsedUtterance(
                intent="FILL_SLOT",
                slots={
                    "type": merged.get("type"),
                    "amount": merged.get("amount"),
                    "name": merged.get("name"),
                },
                missing=missing_after,
                confidence=0.80,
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
            amount_match.start, amount_match.end, tokens, kw["currency_words"]
        ):
            conf += 0.15
        if name is not None:
            conf += 0.15
        if multiple_numbers:
            conf -= 0.1

        if name and any(strip_tamil_case_suffix(t) != t for t in tokens):
            conf = min(conf, 1.0)

        return ParsedUtterance(
            intent=intent,
            slots={"type": entry_type, "amount": amount, "name": name},
            missing=missing,
            confidence=round(max(0.0, min(1.0, conf)), 2),
            normalized_text=norm,
        )

    # 9. Balance query even without a name (missing=["name"])
    if has_balance_word and amount is None:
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
        candidate_name=name if not (token_set & (kw["today_words"] | kw["total_words"])) else None,
    )


def parse_utterance(
    text: str,
    language: str = "en-IN",
    expecting: str = "command",
    alternatives: list[str] | None = None,
    pending: dict | None = None,
) -> ParsedUtterance:
    """Parse primary text and optional browser alternatives, keeping the highest confidence."""
    candidates = [text]
    if alternatives:
        candidates.extend(alt for alt in alternatives if alt and alt != text)

    best = _parse_single(candidates[0], language, expecting, pending)
    for alt in candidates[1:]:
        parsed = _parse_single(alt, language, expecting, pending)
        if parsed.confidence > best.confidence:
            best = parsed
    return best
