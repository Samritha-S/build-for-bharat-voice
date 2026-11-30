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

from app.nlu.lexicon import load_numbers_data

MAX_AMOUNT = 10_000_000


@dataclass(frozen=True)
class NumberMatch:
    """A parsed number span within a token list."""

    value: int
    start: int  # inclusive token index
    end: int  # exclusive token index


def _is_number_token(token: str, data: dict) -> bool:
    return (
        token.isdigit()
        or token in data["values"]
        or token in data["compound_hundreds"]
        or token in data["multipliers"]
        or token in data["standalone_fractionals"]
        or token in data["prefix_fractionals"]
    )


def _eval_number_span(tokens: list[str], data: dict) -> int | None:
    """Evaluate a contiguous sequence of number tokens using the Indian accumulator."""
    values: dict[str, int] = data["values"]
    compound_hundreds: dict[str, int] = data["compound_hundreds"]
    multipliers: dict[str, int] = data["multipliers"]
    standalone_fracs: dict[str, float] = data["standalone_fractionals"]
    prefix_fracs: dict[str, float] = data["prefix_fractionals"]

    total = 0.0
    current = 0.0
    pending_frac: float | None = None
    pending_prefix_offset: float | None = None
    saw_any = False

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        saw_any = True

        if tok in prefix_fracs:
            pending_prefix_offset = prefix_fracs[tok]
            i += 1
            continue

        if tok in standalone_fracs:
            frac = standalone_fracs[tok]
            # Check if followed by a multiplier (e.g., "सवा सौ", "डेढ़ हज़ार")
            if i + 1 < len(tokens) and tokens[i + 1] in multipliers:
                pending_frac = frac
            else:
                current += frac
            i += 1
            continue

        if tok in compound_hundreds:
            current += compound_hundreds[tok]
            i += 1
            continue

        if tok in multipliers:
            mult = multipliers[tok]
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
        num_val = int(tok) if tok.isdigit() else values[tok]

        if pending_prefix_offset is not None:
            # e.g. "साढ़े तीन सौ" -> base becomes 3.5 before multiplier
            current += num_val + pending_prefix_offset
            pending_prefix_offset = None
            # If no multiplier follows, e.g. "साढ़े तीन", round/keep as float until end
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
    data = load_numbers_data()
    matches: list[NumberMatch] = []

    i = 0
    n = len(tokens)
    while i < n:
        if not _is_number_token(tokens[i], data):
            i += 1
            continue

        j = i + 1
        while j < n and _is_number_token(tokens[j], data):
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
