"""Deterministic multilingual NLU parser for Promise Ledger, Lost Sale Ledger, and Aaya Kya?."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from app.nlu.inventory_parser import parse_inventory_utterance
from app.nlu.lexicon import load_business_lexicon, load_numbers_data
from app.nlu.normalize import _NATIVE_DIGIT_MAP
from app.services.deliveries import compute_item_discrepancy

IST = ZoneInfo("Asia/Kolkata")

_INDIC_WORD_START = r"[A-Za-z\u0900-\u0D7F]"
_INDIC_WORD_CHAR = r"[A-Za-z0-9\u0900-\u0D7F\u200C\u200D]"
_INDIC_PHRASE = rf"{_INDIC_WORD_START}(?:{_INDIC_WORD_CHAR}|[\s.'&-]){{1,50}}?"
_INDIC_ITEM_PHRASE = rf"{_INDIC_WORD_START}(?:{_INDIC_WORD_CHAR}|[\s-]){{1,50}}?"

_NUMBER_WORDS_EXTRA: dict[str, float] = {
    "zero": 0,
    "one": 1, "ek": 1, "एक": 1, "ஒன்று": 1, "ஒரு": 1,
    "two": 2, "do": 2, "दो": 2, "இரண்டு": 2, "ரெண்டு": 2,
    "three": 3, "teen": 3, "तीन": 3, "மூன்று": 3, "மூணு": 3,
    "four": 4, "char": 4, "चार": 4, "நான்கு": 4, "நாலு": 4,
    "five": 5, "paanch": 5, "panch": 5, "पांच": 5, "पाँच": 5, "ஐந்து": 5, "அஞ்சு": 5,
    "six": 6, "chhah": 6, "che": 6, "छह": 6, "ஆறு": 6,
    "seven": 7, "saat": 7, "सात": 7, "ஏழு": 7,
    "eight": 8, "aath": 8, "आठ": 8, "எட்டு": 8,
    "nine": 9, "nau": 9, "नौ": 9, "ஒன்பது": 9,
    "ten": 10, "das": 10, "दस": 10, "பத்து": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "twenty five": 25, "thirty": 30,
    "forty": 40, "fifty": 50, "hundred": 100,
}

_GENERIC_PRODUCT_PHRASES = {
    "a product",
    "product",
    "an item",
    "item",
    "something",
    "thing",
    "a thing",
    "this item",
    "that item",
    "some product",
}


@lru_cache(maxsize=1)
def _biz_tables() -> dict[str, Any]:
    data = load_business_lexicon()
    unit_to_canonical: dict[str, str] = {}
    all_units: list[str] = []
    for canonical, variants in data.get("units", {}).items():
        for v in variants:
            low = v.lower()
            unit_to_canonical[low] = canonical
            all_units.append(low)
    all_units_sorted = sorted(set(all_units), key=len, reverse=True)
    unit_pattern = "|".join(re.escape(u) for u in all_units_sorted)
    return {
        "raw": data,
        "unit_map": unit_to_canonical,
        "unit_pattern": unit_pattern,
    }


@dataclass
class BusinessParseResult:
    """Structured parse output for non-Khata business intelligence intents."""

    intent: str
    data: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    missing: list[str] = field(default_factory=list)


def _word_to_number(token: str) -> float | None:
    t = token.strip().lower().replace(",", "").translate(_NATIVE_DIGIT_MAP)
    if not t:
        return None
    try:
        return float(t) if "." in t else float(int(t))
    except ValueError:
        pass
    if t in _NUMBER_WORDS_EXTRA:
        return _NUMBER_WORDS_EXTRA[t]
    nums_data = load_numbers_data()
    val = nums_data.get("values", {}).get(t)
    if val is not None:
        return float(val)
    return None


def _replace_number_words(text: str) -> str:
    """Convert native digits, attached classifiers, and number words to ASCII digits."""
    s = text.translate(_NATIVE_DIGIT_MAP)
    # Detach Bengali/Odia numeral classifiers (e.g. "2টি" -> "2", "10ଟି" -> "10")
    s = re.sub(r"(?<=\d)(?:টি|টা|ଟି|ଟା|टा)(?=[\s.,!?;:]|$)", " ", s)
    # Expand common fused regional customer-count words
    for fused, num_str in (("তিনজন", "3 জন"), ("দুজন", "2 জন"), ("ତିନିଜଣ", "3 ଜଣ"), ("ଦୁଇଜଣ", "2 ଜଣ"), ("ముగ్గురు", "3 మంది"), ("ఇద్దరు", "2 మంది")):
        s = s.replace(fused, num_str)
    for phrase, val in sorted(_NUMBER_WORDS_EXTRA.items(), key=lambda x: -len(x[0])):
        if " " in phrase:
            s = re.sub(rf"\b{re.escape(phrase)}\b", str(int(val)), s, flags=re.IGNORECASE)

    tokens = s.split()
    out: list[str] = []
    for tok in tokens:
        stripped = tok.strip(".,!?;:")
        punct = tok[len(stripped):] if tok.startswith(stripped) else ""
        num = _word_to_number(stripped)
        if num is not None and not stripped.isdigit():
            val_str = str(int(num)) if num == int(num) else str(num)
            out.append(val_str + punct)
        else:
            out.append(tok)
    return " ".join(out)


def _contains_any_cue(low_text: str, cues: list[str]) -> bool:
    for cue in cues:
        c = cue.lower().strip()
        if not c:
            continue
        if c.isascii():
            if re.search(rf"\b{re.escape(c)}\b", low_text):
                return True
        elif c in low_text:
            return True
    return False


def _extract_due_date_and_condition(text: str) -> tuple[str | None, str | None]:
    low = text.lower()
    today = datetime.now(UTC).astimezone(IST).date()
    biz = _biz_tables()["raw"]

    for label, phrases in biz.get("due_conditions", {}).items():
        if _contains_any_cue(low, phrases):
            return None, label

    if _contains_any_cue(low, biz.get("tomorrow_words", [])):
        return (today + timedelta(days=1)).isoformat(), None
    if _contains_any_cue(low, biz.get("today_words", [])):
        return today.isoformat(), None
    if _contains_any_cue(low, biz.get("next_week_words", [])):
        return (today + timedelta(days=7)).isoformat(), None

    weekdays = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6,
    }
    for day_name, target_wd in weekdays.items():
        if re.search(rf"\b(?:on\s+|by\s+)?{day_name}\b", low):
            days_ahead = (target_wd - today.weekday()) % 7
            if days_ahead == 0:
                days_ahead = 7
            return (today + timedelta(days=days_ahead)).isoformat(), None

    return None, None


def _clean_party_name(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw.strip(" ,.:;\"'"))
    cleaned = re.sub(r"'s$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned[:80]


def _clean_item_phrase(raw: str) -> str:
    s = re.sub(
        r"\b(damaged|missing|pending|extra|broken|leaking|ruined|more)\b",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\s+", " ", s.strip(" ,.:;\"'"))
    return s[:100]


def _extract_unit_from_phrase(phrase: str) -> tuple[str, str | None]:
    tables = _biz_tables()
    pat = tables["unit_pattern"]
    m = re.search(rf"(?:^|\s)({pat})(?:\s|$)", phrase, flags=re.IGNORECASE)
    if m:
        matched = m.group(1).lower()
        return phrase.strip(), matched
    return phrase.strip(), None


def _extract_regional_party(norm: str) -> str | None:
    """Extract party name across English and Indian SOV structures."""
    patterns = (
        rf"^(?:from\s+)?({_INDIC_PHRASE})\s+"
        rf"(?:promised|has\s+promised|said\s+(?:he|she|they)|will\s+(?:replace|deliver|adjust|pay|return|give)|"
        rf"ने\s+.*वादा|वादा|प्रतिশ্রুতি|প্রতিশ্রুতি|વચન|ಭರವಸೆ|വാഗ്ദാനം|वचन|ପ୍ରତିଶ୍ରୁତି|ਵਾਅਦਾ|వాగ్దానం|మాట)",
        rf"\bpending\s+from\s+({_INDIC_PHRASE})(?:[.?!]|$)",
        rf"\bto\s+({_INDIC_PHRASE})'s\s+(?:pending|promise|commitment)\b",
        rf"^({_INDIC_PHRASE})(?:ने|को|से|થી|कडून|ನಿಂದ|ರಿಂದ|യിൽ|ൽ|ଠାରୁ|ਤੋਂ|నుండి|కి|కు|கிட்ட|விடம்|க்கு|র|ের|কে)\s+",
    )
    for pat in patterns:
        m = re.search(pat, norm, flags=re.IGNORECASE)
        if m:
            cand = _clean_party_name(m.group(1))
            cand = re.sub(r"^the\s+", "", cand, flags=re.IGNORECASE).strip()
            if cand and len(cand) >= 2:
                return cand
    return None


def _extract_regional_quantity_unit_item(norm: str) -> tuple[float | None, str | None, str | None]:
    tables = _biz_tables()
    unit_pat = tables["unit_pattern"]
    # English/mixed: "<qty> <adj>? <phrase>"
    m_item = re.search(
        rf"\b(\d+(?:\.\d+)?)\s+(?:(?:damaged|missing|pending|new|extra)\s+)*"
        rf"({_INDIC_ITEM_PHRASE})"
        rf"(?=\s+(?:are|is|still|pending|to|in\s+the|on\s+the|next|tomorrow|today|by|on|from|this|before)\b|[.?!]|$)",
        norm,
        flags=re.IGNORECASE,
    )
    if m_item:
        qty = float(m_item.group(1))
        raw_phrase = _clean_item_phrase(m_item.group(2))
        if raw_phrase:
            _, unit = _extract_unit_from_phrase(raw_phrase)
            return qty, unit, raw_phrase

    # SOV pattern: "<item> <qty> <unit>" or "<qty> <unit> <item>"
    m_sov = re.search(
        rf"(\d+(?:\.\d+)?)\s+({unit_pat})(?:\s+({_INDIC_ITEM_PHRASE}))?",
        norm,
        flags=re.IGNORECASE,
    )
    if m_sov:
        qty = float(m_sov.group(1))
        unit = m_sov.group(2).lower()
        item = _clean_item_phrase(m_sov.group(3)) if m_sov.group(3) else None
        return qty, unit, item

    m_num = re.search(r"\b(\d+(?:\.\d+)?)\b", norm)
    if m_num:
        return float(m_num.group(1)), None, None
    return None, None, None


def _parse_promise_create(text: str) -> BusinessParseResult | None:
    norm = _replace_number_words(text)
    low = norm.lower()
    biz = _biz_tables()["raw"]

    has_promise_cue = _contains_any_cue(low, biz.get("promise_cues", [])) or bool(
        re.search(
            r"\bsaid\s+(?:he|she|they)(?:'d|\s+would|\s+will)\s+(?:bring|deliver|replace|adjust|pay|give)\b",
            low,
        )
    )
    if not has_promise_cue:
        return None

    party_name = _extract_regional_party(norm)

    commitment_type = "product_delivery"
    party_kind = "supplier"
    if _contains_any_cue(low, biz.get("delivery_damaged_words", [])):
        commitment_type = "damaged_replacement"
    elif _contains_any_cue(low, biz.get("delivery_missing_words", [])):
        commitment_type = "missing_replacement"
    elif re.search(r"\b(adjust|adjustment|credit\s+note|deduct)\b", low):
        commitment_type = "monetary_adjustment"
    elif re.search(r"\b(refund)\b", low):
        commitment_type = "refund"
    elif re.search(r"\b(return)\b", low):
        commitment_type = "product_return"
    elif re.search(r"\b(repay|pay|payment|paid|udhaar|baaki)\b", low):
        commitment_type = "customer_repayment"
        party_kind = "customer"
    elif re.search(r"\b(replace|replacement)\b", low):
        commitment_type = "damaged_replacement"

    amount: int | None = None
    m_amt = re.search(
        r"(?:₹|rs\.?|rupees?|inr|रुपये|रुपए|ரூபாய்|টাকা|રૂપિયા|ರೂಪಾಯಿ|രൂപ|ଟଙ୍କା|ਰੁਪਏ|రూపాయలు)\s*(\d+)|"
        r"(\d+)\s*(?:₹|rs\.?|rupees?|inr|रुपये|रुपए|ரூபாய்|টাকা|રૂપિયા|ರೂಪಾಯಿ|രൂപ|ଟଙ୍କା|ਰੁਪਏ|రూపాయలు)",
        low,
    )
    if m_amt:
        amount = int(m_amt.group(1) or m_amt.group(2))
    elif commitment_type in ("monetary_adjustment", "refund", "customer_repayment", "outstanding_payment"):
        m_num = re.search(r"\b(\d{2,7})\b", low)
        if m_num:
            amount = int(m_num.group(1))

    quantity: float | None = None
    unit: str | None = None
    item_name: str | None = None
    if amount is None or commitment_type in (
        "product_delivery",
        "damaged_replacement",
        "missing_replacement",
        "product_return",
    ):
        quantity, unit, item_name = _extract_regional_quantity_unit_item(norm)

    due_date, due_condition = _extract_due_date_and_condition(text)

    missing: list[str] = []
    if not party_name:
        missing.append("party_name")

    return BusinessParseResult(
        intent="ADD_PROMISE",
        data={
            "party_name": party_name,
            "party_kind": party_kind,
            "commitment_type": commitment_type,
            "description": text.strip(),
            "item_name": item_name,
            "quantity": quantity,
            "unit": unit,
            "amount": amount,
            "due_date": due_date,
            "due_condition": due_condition,
            "original_transcript": text.strip(),
        },
        confidence=0.88 if party_name else 0.65,
        missing=missing,
    )


def _parse_promise_update(text: str) -> BusinessParseResult | None:
    norm = _replace_number_words(text)
    low = norm.lower()
    tables = _biz_tables()
    biz = tables["raw"]
    unit_pat = tables["unit_pattern"]

    has_update_cue = _contains_any_cue(low, biz.get("promise_update_cues", []))
    has_promise_ref = bool(
        re.search(
            rf"\b(of\s+the|missing|damaged|replacement|promise|commitment)\b|(?:{unit_pat})",
            low,
        )
    )
    if not (has_update_cue and has_promise_ref):
        return None

    party_name: str | None = None
    m_party = re.search(
        rf"^(?:the\s+)?({_INDIC_PHRASE})\s+"
        r"(?:brought|delivered|replaced|fulfilled|settled|completed|लाया|दिया|கொண்டு|এনে|આપી|ತಂದರು|കൊണ്ടുവന്നു|आणून|ଆଣି|ਲਿਆ|తీసుకొచ్చారు)",
        norm,
        flags=re.IGNORECASE,
    )
    if m_party:
        cand = _clean_party_name(m_party.group(1))
        if cand.lower() not in ("distributor", "supplier", "he", "she", "they"):
            party_name = cand
    if not party_name:
        party_name = _extract_regional_party(norm)

    mark_fulfilled = _contains_any_cue(low, biz.get("promise_full_words", []))

    qty_delta: float | None = None
    item_name: str | None = None
    m_partial = re.search(
        rf"\b(\d+(?:\.\d+)?)\s+(?:of\s+the\s+\d+\s+)?(?:missing\s+|damaged\s+)?({_INDIC_ITEM_PHRASE})(?=\s+(?:today|now|just)\b|[.?!]|$)",
        norm,
        flags=re.IGNORECASE,
    )
    if m_partial and not mark_fulfilled:
        qty_delta = float(m_partial.group(1))
        item_name = _clean_item_phrase(m_partial.group(2))
    elif m_partial:
        item_name = _clean_item_phrase(m_partial.group(2))
    else:
        q, _, itm = _extract_regional_quantity_unit_item(norm)
        if not mark_fulfilled:
            qty_delta = q
        item_name = itm

    return BusinessParseResult(
        intent="UPDATE_PROMISE",
        data={
            "party_name": party_name,
            "item_name": item_name,
            "fulfilled_quantity_delta": qty_delta,
            "mark_fulfilled": mark_fulfilled,
            "original_transcript": text.strip(),
        },
        confidence=0.84,
    )


def _parse_lost_sale(text: str) -> BusinessParseResult | None:
    norm = _replace_number_words(text)
    low = norm.lower()
    tables = _biz_tables()
    biz = tables["raw"]
    unit_pat = tables["unit_pattern"]

    has_lost_cue = _contains_any_cue(low, biz.get("lost_sale_cues", [])) or bool(
        re.search(r"\blost\s+\d+\s+sales?\b", low)
    )
    if not has_lost_cue:
        return None

    cust_words_pat = "|".join(
        re.escape(w.lower()) for w in sorted(biz.get("customer_count_words", []), key=len, reverse=True)
    )
    customer_count: int | None = None
    m_cust = re.search(rf"\b(\d+)\s+(?:{cust_words_pat})\b", low)
    if m_cust:
        customer_count = int(m_cust.group(1))

    requested_quantity: float | None = None
    unit: str | None = None
    product_name: str | None = None

    m_req_qty = re.search(
        rf"(?:asked\s+for|asking\s+for|wanted|looking\s+for)\s+(\d+(?:\.\d+)?)\s+({unit_pat})\s+(?:of\s+)?"
        rf"([A-Za-z0-9\u0900-\u0D7F\s-]{{2,50}}?)"
        rf"(?=\s*(?:,|[.?!]|$|\b(?:today|yesterday|this\s+week|but|and|so|because|we\s+don|i\s+didn)\b))",
        norm,
        flags=re.IGNORECASE,
    )
    if m_req_qty:
        requested_quantity = float(m_req_qty.group(1))
        unit = m_req_qty.group(2).lower()
        product_name = _clean_item_phrase(m_req_qty.group(3))
    else:
        m_prod = re.search(
            r"(?:asked\s+for|asking\s+for|wanted|looking\s+for|ran\s+out\s+of|"
            r"because\s+(?:there\s+was\s+)?no|out\s+of\s+stock\s+(?:of|for))\s+"
            r"([A-Za-z0-9\u0900-\u0D7F\s-]{2,50}?)"
            r"(?=\s*(?:,|[.?!]|$|\b(?:today|yesterday|this\s+week|but|and|so|because|we\s+don|i\s+didn)\b))",
            norm,
            flags=re.IGNORECASE,
        )
        if m_prod:
            product_name = _clean_item_phrase(m_prod.group(1))

    # Regional fallback: extract embedded Latin brand/product or Indic phrase before lost-sale verb
    if not product_name:
        m_brand = re.search(
            r"\b([A-Z][A-Za-z0-9-]*(?:\s+[A-Za-z0-9-]+){0,2})\b",
            norm,
        )
        if m_brand:
            cand = m_brand.group(1).strip()
            if cand.lower() not in {"today", "yesterday", "we", "i", "no"}:
                product_name = cand
        if not product_name:
            m_sov_prod = re.search(
                rf"(?:{_INDIC_WORD_CHAR}+\s+)?([A-Za-z0-9\u0900-\u0D7F-]{{2,40}}(?:\s+[A-Za-z0-9\u0900-\u0D7F-]{{2,30}})?)\s+"
                r"(?:मांगा|नहीं\s+था|स्टॉक\s+नहीं|கேட்டார்கள்|இல்லை|চেয়েছিল|ছিল\s+না|માંગ્યું|નહોતું|ಕೇಳಿದರು|ಇರಲಿಲ್ಲ|ചോദിച്ചു|ഉണ്ടായിരുന്നില്ല|मागितले|नव्हते|ମାଗିଲେ|ନଥିଲା|ਮੰਗਿਆ|ਨਹੀਂ\s+ਸੀ|అడిగారు|లేదు)",
                norm,
            )
            if m_sov_prod:
                cand_prod = _clean_item_phrase(m_sov_prod.group(1))
                if cand_prod and not cand_prod.isdigit():
                    product_name = cand_prod

    if product_name and product_name.lower() in _GENERIC_PRODUCT_PHRASES:
        product_name = None

    reason = "out_of_stock"
    if re.search(r"\b(don'?t\s+stock|do\s+not\s+stock|not\s+stocked|never\s+stocked|don'?t\s+carry)\b", low):
        reason = "not_stocked"
    elif re.search(r"\b(brand|that\s+brand)\b", low):
        reason = "brand_unavailable"
    elif re.search(r"\b(quantity|size|pack\s+size|only\s+had\s+smaller)\b", low):
        reason = "quantity_unavailable"
    elif re.search(r"\b(supplier|distributor)\b", low):
        reason = "supplier_unavailable"
    elif re.search(r"\b(price|expensive|costly|too\s+high)\b", low):
        reason = "price_rejection"

    missing: list[str] = []
    if not product_name:
        missing.append("product_name")

    return BusinessParseResult(
        intent="ADD_LOST_SALE",
        data={
            "product_name": product_name,
            "customer_count": customer_count,
            "requested_quantity": requested_quantity,
            "unit": unit,
            "reason": reason,
            "original_transcript": text.strip(),
        },
        confidence=0.88 if product_name else 0.6,
        missing=missing,
    )


def _parse_delivery_audit(text: str) -> BusinessParseResult | None:
    norm = _replace_number_words(text)
    low = norm.lower()
    tables = _biz_tables()
    biz = tables["raw"]
    unit_pat = tables["unit_pattern"]

    # Regional / SOV pattern: "<billed> <N1> ... <arrived/delivered> <N2>"
    has_billed = _contains_any_cue(low, biz.get("delivery_billed_words", []))
    has_arrived = _contains_any_cue(low, biz.get("delivery_arrived_words", [])) or (
        has_billed and bool(re.search(r"\bdelivered\s+\d+", low))
    )
    has_delivery_cue = has_billed or has_arrived or _contains_any_cue(
        low, biz.get("delivery_missing_words", [])
    ) or _contains_any_cue(
        low, biz.get("delivery_damaged_words", [])
    ) or bool(re.search(r"\b(delivery|instead\s+of|except)\b", low))

    has_audit_verb = has_billed or has_arrived or _contains_any_cue(
        low, biz.get("delivery_missing_words", [])
    ) or _contains_any_cue(
        low, biz.get("delivery_damaged_words", [])
    ) or bool(re.search(r"\b(instead\s+of|except)\b", low))

    if not (has_delivery_cue and has_audit_verb):
        return None

    # Require at least one explicit audit marker rather than a bare promise/lost-sale sentence
    explicit_audit = bool(
        re.search(r"\b(billed|arrived|came\s+instead\s+of|instead\s+of|invoice\s+says|is\s+missing|are\s+missing|is\s+damaged|are\s+damaged|except)\b", low)
        or has_billed
        or (
            has_arrived
            and (_contains_any_cue(low, biz.get("delivery_missing_words", [])) or _contains_any_cue(low, biz.get("delivery_damaged_words", [])))
        )
        or _contains_any_cue(low, biz.get("delivery_damaged_words", []))
        or _contains_any_cue(low, biz.get("delivery_missing_words", []))
    )
    if not explicit_audit:
        return None

    supplier_name: str | None = None
    m_sup = re.match(
        rf"^(?:from\s+)?({_INDIC_PHRASE})\s*(?::|delivery\b)",
        norm,
        flags=re.IGNORECASE,
    )
    if m_sup:
        cand = _clean_party_name(m_sup.group(1))
        if cand.lower() not in ("invoice", "bill", "today", "yesterday"):
            supplier_name = cand

    clauses = [c.strip() for c in re.split(r"[.;\n]+", norm) if c.strip()]
    items: list[dict[str, Any]] = []

    billed_pat = "|".join(re.escape(w.lower()) for w in biz.get("delivery_billed_words", []))
    arrived_pat = "|".join(re.escape(w.lower()) for w in biz.get("delivery_arrived_words", []))
    missing_pat = "|".join(re.escape(w.lower()) for w in biz.get("delivery_missing_words", []))
    damaged_pat = "|".join(re.escape(w.lower()) for w in biz.get("delivery_damaged_words", []))

    for clause in clauses:
        c_low = clause.lower()

        m1 = re.search(
            r"\b(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{2,45}?)\s+(?:were|was)?\s*billed\b"
            r".*?\b(?:only\s+)?(\d+(?:\.\d+)?)\s+(?:arrived|came|received)\b",
            c_low,
        )
        if m1:
            exp = float(m1.group(1))
            prod, unit = _extract_unit_from_phrase(m1.group(2))
            rec = float(m1.group(3))
            dmg = 0.0
            m_dmg = re.search(rf"\b(\d+(?:\.\d+)?)\s+(?:is|are|were|was)?\s*(?:{damaged_pat})", c_low)
            if m_dmg:
                dmg = float(m_dmg.group(1))
            calc = compute_item_discrepancy(exp, rec, dmg)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        m1b = re.search(
            r"\b(?:invoice|bill)\s+says\s+(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{2,45}?)"
            r"(?:,\s*(?:but|and)?|\s+(?:but|and))\s+(?:only\s+)?(\d+(?:\.\d+)?)\s+(?:arrived|came|received)\b",
            c_low,
        )
        if m1b:
            exp = float(m1b.group(1))
            prod, unit = _extract_unit_from_phrase(m1b.group(2))
            rec = float(m1b.group(3))
            dmg = 0.0
            m_dmg = re.search(rf"\b(\d+(?:\.\d+)?)\s+(?:is|are|were|was)?\s*(?:{damaged_pat})", c_low)
            if m_dmg:
                dmg = float(m_dmg.group(1))
            calc = compute_item_discrepancy(exp, rec, dmg)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        m2 = re.search(
            r"\b(?:only\s+)?(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{2,45}?)\s+"
            r"(?:came|arrived|received)\s+instead\s+of\s+(\d+(?:\.\d+)?)\b",
            c_low,
        )
        if m2:
            rec = float(m2.group(1))
            prod, unit = _extract_unit_from_phrase(m2.group(2))
            exp = float(m2.group(3))
            dmg = 0.0
            m_dmg = re.search(rf"\b(\d+(?:\.\d+)?)\s+(?:is|are|were|was)?\s*(?:{damaged_pat})", c_low)
            if m_dmg:
                dmg = float(m_dmg.group(1))
            calc = compute_item_discrepancy(exp, rec, dmg)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        m3a = re.search(
            r"\bexcept\s+(?:for\s+)?(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{2,45}?)\b$",
            c_low,
        )
        if m3a:
            miss = float(m3a.group(1))
            prod, unit = _extract_unit_from_phrase(m3a.group(2))
            calc = compute_item_discrepancy(miss, 0.0, 0.0)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        m3 = re.search(
            r"\b(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{2,45}?)\s+(?:arrived|came|received)\b"
            rf"(?:.*?\b(\d+(?:\.\d+)?)\s+(?:is|are|were|was)?\s*(?:{damaged_pat}))?",
            c_low,
        )
        if m3:
            rec = float(m3.group(1))
            prod, unit = _extract_unit_from_phrase(m3.group(2))
            dmg = float(m3.group(3)) if m3.group(3) else 0.0
            calc = compute_item_discrepancy(rec, rec, dmg)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        # Regional / SOV fallback: "<billed> <N1> ... <arrived/delivered> <N2>"
        if _contains_any_cue(c_low, biz.get("delivery_billed_words", [])) and (
            _contains_any_cue(c_low, biz.get("delivery_arrived_words", []))
            or bool(re.search(r"\bdelivered\s+\d+", c_low))
        ):
            nums = [float(n) for n in re.findall(r"(?<!\d)(\d+(?:\.\d+)?)(?!\d)", c_low)]
            if len(nums) >= 2:
                exp, rec = nums[0], nums[1]
                dmg = nums[2] if len(nums) >= 3 and _contains_any_cue(c_low, biz.get("delivery_damaged_words", [])) else 0.0
                _, unit = _extract_unit_from_phrase(clause)
                m_eng_item = re.search(rf"\b\d+(?:\.\d+)?\s+([A-Za-z][A-Za-z0-9\s-]{{1,30}}?(?:{unit_pat}))\b", c_low)
                prod_label = m_eng_item.group(1).strip() if m_eng_item else (unit or "delivery item")
                calc = compute_item_discrepancy(exp, rec, dmg)
                items.append({"product_name": prod_label.title() if prod_label.isascii() else prod_label, "unit": unit, **calc})
                continue

        m4_miss = re.search(
            rf"\b(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{{2,45}}?)\s+(?:is|are|were|was)?\s*(?:{missing_pat})",
            c_low,
        )
        if m4_miss:
            miss = float(m4_miss.group(1))
            prod, unit = _extract_unit_from_phrase(m4_miss.group(2))
            calc = compute_item_discrepancy(miss, 0.0, 0.0)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        m4 = re.search(
            rf"\b(\d+(?:\.\d+)?)\s+([A-Za-z0-9\u0900-\u0D7F\s-]{{2,45}}?)\s+(?:is|are|were|was)?\s*(?:{damaged_pat})",
            c_low,
        )
        if m4:
            dmg = float(m4.group(1))
            prod, unit = _extract_unit_from_phrase(m4.group(2))
            calc = compute_item_discrepancy(dmg, dmg, dmg)
            items.append({"product_name": prod.title() if prod.isascii() else prod, "unit": unit, **calc})
            continue

        # Regional standalone damaged / missing count: e.g. "<item> <N> <damaged/missing>"
        m_reg_dmg = re.search(rf"(\d+(?:\.\d+)?)\s*(?:{_INDIC_WORD_CHAR}+\s+){{0,3}}(?:{damaged_pat})", c_low)
        if m_reg_dmg:
            dmg = float(m_reg_dmg.group(1))
            m_eng = re.search(r"\b([A-Za-z][A-Za-z0-9\s-]{2,35})\b", clause)
            _, unit = _extract_unit_from_phrase(clause)
            prod_label = m_eng.group(1).strip() if m_eng else (unit or "delivery item")
            calc = compute_item_discrepancy(dmg, dmg, dmg)
            items.append({"product_name": prod_label.title() if prod_label.isascii() else prod_label, "unit": unit, **calc})
            continue

        m_reg_miss = re.search(rf"(\d+(?:\.\d+)?)\s*(?:{_INDIC_WORD_CHAR}+\s+){{0,3}}(?:{missing_pat})", c_low)
        if m_reg_miss and not _contains_any_cue(c_low, biz.get("delivery_billed_words", [])):
            miss = float(m_reg_miss.group(1))
            m_eng = re.search(r"\b([A-Za-z][A-Za-z0-9\s-]{2,35})\b", clause)
            _, unit = _extract_unit_from_phrase(clause)
            prod_label = m_eng.group(1).strip() if m_eng else (unit or "delivery item")
            calc = compute_item_discrepancy(miss, 0.0, 0.0)
            items.append({"product_name": prod_label.title() if prod_label.isascii() else prod_label, "unit": unit, **calc})

    if not items:
        return None

    return BusinessParseResult(
        intent="AUDIT_DELIVERY",
        data={
            "supplier_name": supplier_name,
            "items": items,
            "original_transcript": text.strip(),
        },
        confidence=0.86 if items else 0.5,
        missing=["supplier_name"] if not supplier_name else [],
    )


def _parse_business_queries(text: str) -> BusinessParseResult | None:
    low = text.lower().strip()
    biz = _biz_tables()["raw"]

    if _contains_any_cue(low, biz.get("query_attention_cues", [])):
        return BusinessParseResult(intent="QUERY_ATTENTION", data={}, confidence=0.9)

    if re.search(
        r"\b(?:what\s+deliveries\s+(?:are\s+)?pending|pending\s+deliveries|deliveries\s+(?:are\s+)?pending)\b",
        low,
    ):
        return BusinessParseResult(
            intent="QUERY_PROMISES",
            data={"party_name": None, "status": "open"},
            confidence=0.9,
        )

    if any(
        re.search(rf"\b{cue}\b", low) if cue.isascii() else cue in low
        for cue in biz.get("query_promises_cues", [])
    ):
        party_name: str | None = None
        m_from = re.search(rf"\bfrom\s+({_INDIC_PHRASE})(?:\?|$)", text, flags=re.IGNORECASE)
        m_did = re.search(rf"\b(?:what\s+did|did)\s+({_INDIC_PHRASE})\s+(?:promise|fulfil)", text, flags=re.IGNORECASE)
        if m_from:
            party_name = _clean_party_name(m_from.group(1))
        elif m_did:
            party_name = _clean_party_name(m_did.group(1))
        status_filter = "overdue" if "overdue" in low else "open"
        return BusinessParseResult(
            intent="QUERY_PROMISES",
            data={"party_name": party_name, "status": status_filter},
            confidence=0.9,
        )

    if _contains_any_cue(low, biz.get("query_lost_sales_cues", [])):
        period = "7d" if "week" in low else "today" if "today" in low else "30d"
        return BusinessParseResult(
            intent="QUERY_LOST_SALES",
            data={"period": period},
            confidence=0.9,
        )

    if _contains_any_cue(low, biz.get("query_deliveries_cues", [])):
        return BusinessParseResult(
            intent="QUERY_DELIVERIES",
            data={},
            confidence=0.9,
        )

    return None


def parse_business_utterance(text: str, language: str = "en-IN") -> BusinessParseResult | None:
    """Try to parse `text` as a Promise, Lost Sale, Aaya Kya?, or Business Query intent.

    Returns None when the utterance does not match any of the 3 business modules,
    allowing the existing Khata parser to handle it untouched.
    """
    del language  # Business cues operate across all 11 Phase 1 languages + code-mixing
    if not text or not text.strip():
        return None

    q = _parse_business_queries(text)
    if q is not None:
        return q

    inv = parse_inventory_utterance(text)
    if inv is not None:
        return BusinessParseResult(
            intent=inv.intent,
            data=inv.data,
            confidence=inv.confidence,
            missing=inv.missing,
        )

    pc = _parse_promise_create(text)
    if pc is not None:
        return pc

    d = _parse_delivery_audit(text)
    if d is not None:
        return d

    ls = _parse_lost_sale(text)
    if ls is not None:
        return ls

    pu = _parse_promise_update(text)
    if pu is not None:
        return pu

    return None
