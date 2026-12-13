"""Deterministic multilingual NLU parser for voice-first Inventory commands."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.nlu.normalize import _NATIVE_DIGIT_MAP
from app.services.inventory import normalize_unit

_UNIT_WORDS = (
    "packets?", "pkts?", "packs?", "पैकेट", "पैक",
    "cartons?", "कार्टन",
    "box(?:es)?", "बॉक्स", "पेटी",
    "bottles?", "बोतल",
    "bags?", "बोरा", "बोरी",
    "kgs?", "kilos?", "kilograms?", "किलो",
    "g(?:ms?)?", "grams?", "ग्राम",
    "litres?", "liters?", "ltrs?", "लीटर", "ml",
    "pieces?", "pcs?", "units?", "पीस", "नग",
    "tins?", "jars?", "dozens?", "दर्जन",
)
_UNIT_ALT = "|".join(_UNIT_WORDS)

_SIZE_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)\s*(kgs?|kilos?|kilograms?|g(?:ms?)?|grams?|litres?|liters?|ltrs?|ml|किलो|ग्राम|लीटर)(?=[\s,.;:।)]|$)",
    flags=re.IGNORECASE,
)

_NUMBER_WORDS: dict[str, float] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "twenty five": 25, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100,
    "ek": 1, "एक": 1, "do": 2, "दो": 2, "teen": 3, "तीन": 3,
    "char": 4, "चार": 4, "paanch": 5, "panch": 5, "पांच": 5, "पाँच": 5,
    "chhah": 6, "छह": 6, "saat": 7, "सात": 7, "aath": 8, "आठ": 8,
    "nau": 9, "नौ": 9, "das": 10, "दस": 10, "barah": 12, "बारह": 12,
    "pandrah": 15, "पंद्रह": 15, "bees": 20, "बीस": 20,
}

_DELIVERY_AUDIT_GUARD_RE = re.compile(
    r"\b(?:delivery|delivered|from\s+[A-Za-z]|instead\s+of|damaged|missing|short|billed|expected|discrepanc|ordered)\b|"
    r"(?:डिलीवरी|टूटा|क्षतिग्रस्त|कम\s+आया|गायब)",
    flags=re.IGNORECASE,
)

_LOST_SALE_GUARD_RE = re.compile(
    r"\b(?:out\s+of\s+stock|no\s+stock|unavailable|not\s+available|couldn'?t\s+find|turned\s+away|asked\s+for|customers?)\b|"
    r"(?:माँगा|मांगा|नहीं\s+मिला|खत्म\s+हो\s+गया)",
    flags=re.IGNORECASE,
)


@dataclass
class InventoryParseResult:
    """Structured parse output for voice-first Inventory commands."""

    intent: str
    data: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    missing: list[str] = field(default_factory=list)


def _normalize_digits_and_words(text: str) -> str:
    s = str(text or "").strip().translate(_NATIVE_DIGIT_MAP)
    for phrase, val in sorted(_NUMBER_WORDS.items(), key=lambda kv: -len(kv[0])):
        if phrase.isascii():
            s = re.sub(rf"\b{re.escape(phrase)}\b", str(int(val)), s, flags=re.IGNORECASE)
        else:
            s = re.sub(rf"(?<!\S){re.escape(phrase)}(?!\S)", str(int(val)), s)
    return s


def _clean_phrase(raw: str) -> str:
    s = re.sub(
        r"\b(?:we\s+sell|we\s+stock|add\s+to\s+inventory|new\s+item|more|currently|in\s+stock|stock|left|remaining|available)\b",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(?:(?<=^)|(?<=[\s,;:(]))(?:के|का|की|को|अभी|हमारे\s+पास|हम|बेचते\s+हैं|हैं|है)(?=[\s,.;:।)]|$)",
        " ",
        s,
    )
    s = re.sub(r"\s+", " ", s.strip(" ,.:;\"'"))
    return s[:100]


def _split_brand_and_product(desc: str) -> tuple[str, str | None]:
    cleaned = " ".join(desc.strip(" ,.:;").split())
    if not cleaned:
        return "", None
    words = cleaned.split()
    if len(words) >= 2:
        brand = words[0].title() if words[0].isascii() else words[0]
        prod = " ".join(words[1:])
        prod = prod.title() if prod.isascii() else prod
        return prod[:100], brand[:80]
    prod = cleaned.title() if cleaned.isascii() else cleaned
    return prod[:100], None


def _parse_low_stock_query(norm: str) -> InventoryParseResult | None:
    if re.search(
        r"\b(?:running\s+low|low\s+stock|low\s+items|items?\s+low|needs?\s+restock(?:ing)?)\b|"
        r"(?:कौन\s*सा\s*सामान\s*कम|कम\s+स्टॉक|सामान\s+कम\s+है)",
        norm,
        flags=re.IGNORECASE,
    ):
        return InventoryParseResult(
            intent="INVENTORY_LOW_STOCK",
            data={"low_stock_only": True},
            confidence=0.92,
        )
    return None


def _parse_stock_query(norm: str) -> InventoryParseResult | None:
    m_en = re.search(
        rf"\b(?:how\s+many|how\s+much)\s+(?:({_UNIT_ALT})\s+of\s+)?([A-Za-z0-9\u0900-\u0D7F\s-]+?)\s+(?:are|is)\s+(?:left|remaining|in\s+stock|available)\b",
        norm,
        flags=re.IGNORECASE,
    )
    if m_en:
        unit = normalize_unit(m_en.group(1)) if m_en.group(1) else None
        item_q = _clean_phrase(m_en.group(2))
        if item_q:
            return InventoryParseResult(
                intent="INVENTORY_QUERY",
                data={"item_query": item_q, "unit": unit},
                confidence=0.9,
            )

    m_chk = re.search(
        r"\b(?:check\s+stock\s+(?:of|for)|stock\s+(?:of|for)|quantity\s+of)\s+([A-Za-z0-9\u0900-\u0D7F\s-]+?)(?:\?|$)",
        norm,
        flags=re.IGNORECASE,
    )
    if m_chk:
        item_q = _clean_phrase(m_chk.group(1))
        if item_q:
            return InventoryParseResult(
                intent="INVENTORY_QUERY",
                data={"item_query": item_q, "unit": None},
                confidence=0.88,
            )

    m_hi = re.search(
        rf"([A-Za-z0-9\u0900-\u0D7F\s-]+?)\s+(?:के|का|की)\s+कितने\s*(?:({_UNIT_ALT}))?\s*(?:बचे|बाकी|बचा|स्टॉक)",
        norm,
        flags=re.IGNORECASE,
    )
    if m_hi:
        item_q = _clean_phrase(m_hi.group(1))
        unit = normalize_unit(m_hi.group(2)) if m_hi.group(2) else None
        if item_q:
            return InventoryParseResult(
                intent="INVENTORY_QUERY",
                data={"item_query": item_q, "unit": unit},
                confidence=0.88,
            )
    return None


def _parse_inventory_create(orig: str, norm: str) -> InventoryParseResult | None:
    is_create = bool(
        re.search(
            r"\b(?:we\s+sell|we\s+stock|add\s+(?:new\s+)?item|add\s+product)\b|बेचते\s+हैं|बेचता\s+हूँ",
            norm,
            flags=re.IGNORECASE,
        )
    )
    if not is_create:
        return None

    # Split item description clause from initial-stock clause (e.g. "There are 12 packets currently.")
    clauses = [c.strip() for c in re.split(r"[.।;]+", norm) if c.strip()]
    first_clause = clauses[0] if clauses else norm
    rest_text = " ".join(clauses[1:]) if len(clauses) > 1 else ""

    # Extract package size (e.g. "5 kg" / "5 kilo")
    pkg_size: str | None = None
    m_size = _SIZE_RE.search(first_clause)
    if m_size:
        val = m_size.group(1)
        u_canon = normalize_unit(m_size.group(2))
        pkg_size = f"{val} {u_canon}"
        desc_before_size = first_clause[: m_size.start()]
        after_size = first_clause[m_size.end() :]
    else:
        desc_before_size = first_clause
        after_size = ""

    # Determine base selling unit from first clause or fallback to rest clause
    base_unit = "packet"
    m_unit = re.search(rf"(?:(?<=^)|(?<=[\s\d,;:(]))({_UNIT_ALT})(?=[\s,.;:।)]|$)", after_size, flags=re.IGNORECASE)
    if not m_unit:
        m_unit = re.search(rf"(?:(?<=^)|(?<=[\s\d,;:(]))({_UNIT_ALT})(?=[\s,.;:।)]|$)", first_clause, flags=re.IGNORECASE)
    if m_unit and (not m_size or m_unit.group(1).lower() != m_size.group(2).lower()):
        base_unit = normalize_unit(m_unit.group(1), default="packet")

    # Clean product + brand phrase
    desc_clean = re.sub(
        r"^(?:we\s+sell|we\s+stock|add\s+(?:new\s+)?(?:item|product)|हम)\s+",
        "",
        desc_before_size,
        flags=re.IGNORECASE,
    )
    desc_clean = _clean_phrase(desc_clean)
    prod_name, brand = _split_brand_and_product(desc_clean)
    if not prod_name:
        return None

    # Extract initial stock count from trailing clause or comma segment
    init_qty = 0.0
    search_init_in = rest_text
    if not search_init_in:
        m_comma = re.search(r",\s*([^,]+)$", first_clause)
        if m_comma and not _SIZE_RE.search(m_comma.group(1)):
            search_init_in = m_comma.group(1)
    if search_init_in:
        m_init = re.search(
            rf"(\d+(?:\.\d+)?)\s*(?:({_UNIT_ALT})(?=[\s,.;:।)]|$))?",
            search_init_in,
            flags=re.IGNORECASE,
        )
        if m_init:
            init_qty = float(m_init.group(1))
            if m_init.group(2):
                base_unit = normalize_unit(m_init.group(2), default=base_unit)

    return InventoryParseResult(
        intent="INVENTORY_CREATE",
        data={
            "product_name": prod_name,
            "brand": brand,
            "variant": pkg_size,
            "package_size": pkg_size,
            "base_unit": base_unit,
            "initial_quantity": init_qty,
            "original_transcript": orig.strip(),
        },
        confidence=0.92,
    )


def _parse_inventory_receive(orig: str, norm: str) -> InventoryParseResult | None:
    if _DELIVERY_AUDIT_GUARD_RE.search(norm):
        return None

    is_receive = bool(
        re.search(
            r"\b(?:received|restocked|stock\s+arrived|added\s+stock|got\s+stock)\b|(?:आए\s+हैं|आया\s+है|आए|स्टॉक\s+आया)",
            norm,
            flags=re.IGNORECASE,
        )
    )
    if not is_receive:
        return None

    # Check conversion phrase: "... containing 12 packets" / "... with 12 packets per carton" / "... जिसमें 12 पैकेट"
    conversion_factor: float | None = None
    conversion_unit: str | None = None
    work = norm
    m_conv = re.search(
        rf"(?:\b(?:containing|has|with|of|per\s+(?:{_UNIT_ALT}))\s+|जिसमें\s+)(\d+(?:\.\d+)?)\s+({_UNIT_ALT})(?:\b|(?=\s|$))",
        work,
        flags=re.IGNORECASE,
    )
    if m_conv:
        conversion_factor = float(m_conv.group(1))
        conversion_unit = normalize_unit(m_conv.group(2))
        work = (work[: m_conv.start()] + " " + work[m_conv.end() :]).strip()

    # Pattern A (English): "We received 10 [more] packets [of Aashirvaad atta]" / "received 1 carton of oil"
    m_en = re.search(
        rf"\b(\d+(?:\.\d+)?)\s+(?:more\s+)?(?:({_UNIT_ALT})(?=\s|[.।]|$)\s*)?(?:of\s+)?([A-Za-z0-9\u0900-\u0D7F\s-]*?)(?:\s+(?:received|arrived|restocked|came)|[.।]|$)",
        work,
        flags=re.IGNORECASE,
    )
    # Trim leading "we received" if m_en matched after it
    m_post = re.search(
        rf"\b(?:we\s+)?(?:received|restocked|got)\s+(\d+(?:\.\d+)?)\s+(?:more\s+)?(?:({_UNIT_ALT})(?=\s|[.।]|$)\s*)?(?:of\s+)?([A-Za-z0-9\u0900-\u0D7F\s-]*?)(?:[.।]|$)",
        work,
        flags=re.IGNORECASE,
    )
    # Pattern B (Hindi / SOV): "आशीर्वाद आटा के 10 पैकेट आए"
    m_hi = re.search(
        rf"^([A-Za-z0-9\u0900-\u0D7F\s-]+?)\s+(?:के|का|की)\s+(\d+(?:\.\d+)?)\s*(?:({_UNIT_ALT}))?\s*(?:और\s+)?(?:आए|आया|मिले)",
        work,
        flags=re.IGNORECASE,
    )

    qty: float | None = None
    unit: str | None = None
    item_q = ""
    if m_hi:
        item_q = _clean_phrase(m_hi.group(1))
        qty = float(m_hi.group(2))
        unit = normalize_unit(m_hi.group(3)) if m_hi.group(3) else None
    elif m_post:
        qty = float(m_post.group(1))
        unit = normalize_unit(m_post.group(2)) if m_post.group(2) else None
        item_q = _clean_phrase(m_post.group(3))
    elif m_en:
        qty = float(m_en.group(1))
        unit = normalize_unit(m_en.group(2)) if m_en.group(2) else None
        item_q = _clean_phrase(m_en.group(3))

    if item_q and re.fullmatch(rf"(?:{_UNIT_ALT})", item_q, flags=re.IGNORECASE):
        if not unit:
            unit = normalize_unit(item_q)
        item_q = ""

    if qty is None:
        return None
    if not item_q and not unit:
        return None

    missing_fields = ["item_query"] if not item_q else []
    return InventoryParseResult(
        intent="INVENTORY_RECEIVE",
        data={
            "item_query": item_q,
            "quantity": qty,
            "unit": unit,
            "conversion_factor": conversion_factor,
            "conversion_unit": conversion_unit,
            "original_transcript": orig.strip(),
        },
        confidence=0.82 if missing_fields else 0.9,
        missing=missing_fields,
    )


def _parse_inventory_sell(orig: str, norm: str) -> InventoryParseResult | None:
    if _LOST_SALE_GUARD_RE.search(norm):
        return None
    if not re.search(r"\b(?:were\s+sold|was\s+sold|sold)\b|(?:बिके|बिका|बिक\s+गए|बिक\s+गया|बेचे)", norm, flags=re.IGNORECASE):
        return None

    m_pre = re.search(
        rf"\b(\d+(?:\.\d+)?)\s+(?:({_UNIT_ALT})\s+)?(?:of\s+)?([A-Za-z0-9\u0900-\u0D7F\s-]+?)\s+(?:were|was|are|is)?\s*sold\b",
        norm,
        flags=re.IGNORECASE,
    )
    m_post = re.search(
        rf"\bsold\s+(\d+(?:\.\d+)?)\s+(?:({_UNIT_ALT})\s+)?(?:of\s+)?([A-Za-z0-9\u0900-\u0D7F\s-]+?)(?:[.।]|$)",
        norm,
        flags=re.IGNORECASE,
    )
    m_hi = re.search(
        rf"^([A-Za-z0-9\u0900-\u0D7F\s-]+?)\s+(?:के|का|की)\s+(\d+(?:\.\d+)?)\s*(?:({_UNIT_ALT}))?\s*(?:बिके|बिका|बिक\s+गए|बिक\s+गया|बेचे)",
        norm,
        flags=re.IGNORECASE,
    )

    qty: float | None = None
    unit: str | None = None
    item_q = ""
    if m_hi:
        item_q = _clean_phrase(m_hi.group(1))
        qty = float(m_hi.group(2))
        unit = normalize_unit(m_hi.group(3)) if m_hi.group(3) else None
    elif m_pre:
        qty = float(m_pre.group(1))
        unit = normalize_unit(m_pre.group(2)) if m_pre.group(2) else None
        item_q = _clean_phrase(m_pre.group(3))
    elif m_post:
        qty = float(m_post.group(1))
        unit = normalize_unit(m_post.group(2)) if m_post.group(2) else None
        item_q = _clean_phrase(m_post.group(3))

    if qty is None or not item_q:
        return None

    return InventoryParseResult(
        intent="INVENTORY_SELL",
        data={
            "item_query": item_q,
            "quantity": qty,
            "unit": unit,
            "original_transcript": orig.strip(),
        },
        confidence=0.9,
    )


def parse_inventory_utterance(text: str) -> InventoryParseResult | None:
    """Parse an English, Hindi, or code-mixed utterance into an Inventory command or None."""
    if not text or not text.strip():
        return None
    norm = _normalize_digits_and_words(text)

    for parser_fn in (_parse_low_stock_query, _parse_stock_query):
        res = parser_fn(norm)
        if res is not None:
            return res

    res = _parse_inventory_create(text, norm)
    if res is not None:
        return res

    res = _parse_inventory_sell(text, norm)
    if res is not None:
        return res

    res = _parse_inventory_receive(text, norm)
    if res is not None:
        return res

    return None
