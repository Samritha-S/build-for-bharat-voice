"""Extract integer rupee amounts from normalized tokens.

Supports:
- ASCII, Devanagari, and Tamil digits (already normalized to 0-9)
- English, Hindi (Devanagari + Roman), and Tamil number words
- Indian multiplier system (hundred, thousand, lakh, crore)
- Hindi fractional words (सवा, डेढ़, ढाई, साढ़े, पौने)
- Shopkeeper shorthand like "one fifty" -> 150
- Rejects <= 0 and > 10,000,000
"""

from dataclasses import dataclass
from functools import lru_cache

from app.nlu.lexicon import load_numbers_data
from app.nlu.normalize import fold_tamil_variants

MAX_AMOUNT = 10_000_000

# Hindi imperative light-verb stems before auxiliary "दो"/"do" ("लिख दो", "जोड़ दो", "डाल दो").
_HINDI_VERB_STEMS_BEFORE_DO = {
    "लिख", "जोड़", "डाल", "कर", "हटा", "मिटा", "बता",
    "likh", "jod", "daal", "dal", "kar", "hata", "mita",
}


@dataclass(frozen=True)
class NumberMatch:
    """A parsed number span within a token list."""

    value: int
    start: int  # inclusive token index
    end: int  # exclusive token index


@lru_cache(maxsize=1)
def _build_resolved_number_tables() -> dict[str, dict[str, int | float]]:
    """Build exact + folded Tamil number lookup tables from numbers.json."""
    raw = load_numbers_data()
    resolved: dict[str, dict[str, int | float]] = {}
    for section in (
        "values",
        "compound_hundreds",
        "compound_thousands",
        "multipliers",
        "standalone_fractionals",
        "prefix_fractionals",
    ):
        src: dict[str, int | float] = raw.get(section, {})
        merged: dict[str, int | float] = dict(src)
        for key, val in src.items():
            folded = fold_tamil_variants(key)
            if folded not in merged:
                merged[folded] = val
        resolved[section] = merged
    return resolved


def _lookup_in_section(token: str, table: dict[str, int | float]) -> int | float | None:
    if token in table:
        return table[token]
    folded = fold_tamil_variants(token)
    if folded != token and folded in table:
        return table[folded]
    return None


def _is_light_verb_do(tokens: list[str], idx: int) -> bool:
    """Return True when 'दो'/'do' is an auxiliary verb after 'लिख', 'जोड़', etc."""
    return (
        idx > 0
        and tokens[idx] in ("दो", "do")
        and tokens[idx - 1] in _HINDI_VERB_STEMS_BEFORE_DO
    )


def _is_number_token(token: str, data: dict[str, dict[str, int | float]]) -> bool:
    if token.isdigit():
        return True
    return any(
        _lookup_in_section(token, data[sec]) is not None
        for sec in (
            "values",
            "compound_hundreds",
            "compound_thousands",
            "multipliers",
            "standalone_fractionals",
            "prefix_fractionals",
        )
    )


def _eval_number_span(
    tokens: list[str],
    data: dict[str, dict[str, int | float]],
) -> int | None:
    """Evaluate a contiguous sequence of number tokens using the Indian accumulator."""
    values = data["values"]
    compound_hundreds = data["compound_hundreds"]
    compound_thousands = data["compound_thousands"]
    multipliers = data["multipliers"]
    standalone_fracs = data["standalone_fractionals"]
    prefix_fracs = data["prefix_fractionals"]

    total = 0.0
    current = 0.0
    pending_frac: float | None = None
    pending_prefix_offset: float | None = None
    saw_any = False

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        saw_any = True

        prefix_val = _lookup_in_section(tok, prefix_fracs)
        if prefix_val is not None:
            pending_prefix_offset = float(prefix_val)
            i += 1
            continue

        frac_val = _lookup_in_section(tok, standalone_fracs)
        if frac_val is not None:
            frac = float(frac_val)
            # Check if followed by a multiplier (e.g., "सवा सौ", "डेढ़ हज़ार")
            if (
                i + 1 < len(tokens)
                and _lookup_in_section(tokens[i + 1], multipliers) is not None
            ):
                pending_frac = frac
            else:
                current += frac
            i += 1
            continue

        comp_thou = _lookup_in_section(tok, compound_thousands)
        if comp_thou is not None:
            total += current + float(comp_thou)
            current = 0.0
            i += 1
            continue

        comp_hund = _lookup_in_section(tok, compound_hundreds)
        if comp_hund is not None:
            current += float(comp_hund)
            i += 1
            continue

        mult_val = _lookup_in_section(tok, multipliers)
        if mult_val is not None:
            mult = int(mult_val)
            if pending_frac is not None:
                base = pending_frac
                pending_frac = None
            elif pending_prefix_offset is not None:
                base = max(current, 1.0) + pending_prefix_offset
                pending_prefix_offset = None
                current = 0.0
            else:
                base = current if current > 0 else 1.0

            if mult == 100:
                current = base * 100
            else:
                total += base * mult
                current = 0.0
            i += 1
            continue

        # Plain digit or number word
        looked_up = int(tok) if tok.isdigit() else int(_lookup_in_section(tok, values) or 0)
        num_val = looked_up

        if pending_prefix_offset is not None:
            # e.g. "साढ़े तीन सौ" -> base becomes 3.5 before multiplier
            current += num_val + pending_prefix_offset
            pending_prefix_offset = None
        elif (
            1 <= current <= 9
            and 10 <= num_val <= 99
            and i > 0
            and not tokens[i - 1].isdigit()
            and not tok.isdigit()
        ):
            # Shopkeeper shorthand: "one fifty" -> 150, "two fifty" -> 250
            current = current * 100 + num_val
        else:
            current += num_val

        i += 1

    if not saw_any:
        return None

    # If a standalone fractional wasn't consumed by a multiplier (e.g. "डेढ़")
    if pending_frac is not None:
        current += pending_frac

    result = round(total + current)
    if result <= 0 or result > MAX_AMOUNT:
        return None
    return result


def extract_number_matches(tokens: list[str]) -> list[NumberMatch]:
    """Find all valid number spans in a normalized token list."""
    data = _build_resolved_number_tables()
    matches: list[NumberMatch] = []

    i = 0
    n = len(tokens)
    while i < n:
        if _is_light_verb_do(tokens, i) or not _is_number_token(tokens[i], data):
            i += 1
            continue

        j = i + 1
        while (
            j < n
            and not _is_light_verb_do(tokens, j)
            and _is_number_token(tokens[j], data)
        ):
            j += 1

        val = _eval_number_span(tokens[i:j], data)
        if val is not None:
            matches.append(NumberMatch(value=val, start=i, end=j))
        i = j

    return matches


def select_amount(
    tokens: list[str],
    context_words: set[str],
) -> tuple[NumberMatch | None, bool]:
    """Pick the best amount match from tokens.

    If multiple numbers are present, prefer one adjacent to a currency or type word.
    Otherwise pick the largest and flag `ambiguous=True` so confidence can be lowered.
    """
    matches = extract_number_matches(tokens)
    if not matches:
        return None, False

    if len(matches) == 1:
        return matches[0], False

    adjacent: list[NumberMatch] = []
    for m in matches:
        left_tok = tokens[m.start - 1] if m.start > 0 else ""
        right_tok = tokens[m.end] if m.end < len(tokens) else ""
        if left_tok in context_words or right_tok in context_words:
            adjacent.append(m)

    if len(adjacent) == 1:
        return adjacent[0], False
    if adjacent:
        return max(adjacent, key=lambda m: m.value), True
    return max(matches, key=lambda m: m.value), True
