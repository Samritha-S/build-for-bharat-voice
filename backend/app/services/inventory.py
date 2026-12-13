"""Voice-first Inventory service: items, deterministic unit conversions, balances, and movements."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from app.security import AuthContext
from app.services.audit import append_audit_event
from app.services.customers import utc_now_iso

_UNIT_CANONICAL_MAP: dict[str, str] = {
    "packet": "packet",
    "packets": "packet",
    "pkt": "packet",
    "pkts": "packet",
    "pack": "packet",
    "packs": "packet",
    "पैक": "packet",
    "पैकेट": "packet",
    "প্যাকেট": "packet",
    "પૅકેટ": "packet",
    "ಪ್ಯಾಕೇಟ್": "packet",
    "പാക്കറ്റ്": "packet",
    "ପ୍ୟାକେଟ୍": "packet",
    "ਪੈਕੇਟ": "packet",
    "பாக்கெட்": "packet",
    "ప్యాకెట్": "packet",
    "carton": "carton",
    "cartons": "carton",
    "कार्टन": "carton",
    "পেটি": "carton",
    "કાર્ટન": "carton",
    "ಕಾರ್ಟನ್": "carton",
    "കാർട്ടൺ": "carton",
    "ପେଟି": "carton",
    "ਕਾਰਟਨ": "carton",
    "கார்ட்டன்": "carton",
    "కార్టన్": "carton",
    "box": "box",
    "boxes": "box",
    "बॉक्स": "box",
    "पेटी": "box",
    "பெட்டி": "box",
    "bottle": "bottle",
    "bottles": "bottle",
    "बोतल": "bottle",
    "বোতল": "bottle",
    "બાટલી": "bottle",
    "ಬಾಟಲಿ": "bottle",
    "കുപ്പി": "bottle",
    "ବୋତଲ": "bottle",
    "ਬੋਤਲ": "bottle",
    "பாட்டில்": "bottle",
    "సీసా": "bottle",
    "bag": "bag",
    "bags": "bag",
    "बोरा": "bag",
    "बोरी": "bag",
    "मूटा": "bag",
    "மூட்டை": "bag",
    "kg": "kg",
    "kgs": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "किलो": "kg",
    "கிலோ": "kg",
    "কেজি": "kg",
    "કિલો": "kg",
    "ಕೆಜಿ": "kg",
    "കിലോ": "kg",
    "କିଲୋ": "kg",
    "ਕਿਲੋ": "kg",
    "కిలో": "kg",
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "ग्राम": "g",
    "litre": "litre",
    "litres": "litre",
    "liter": "litre",
    "liters": "litre",
    "l": "litre",
    "ltr": "litre",
    "लीटर": "litre",
    "லிட்டர்": "litre",
    "ml": "ml",
    "piece": "piece",
    "pieces": "piece",
    "pc": "piece",
    "pcs": "piece",
    "unit": "piece",
    "units": "piece",
    "पीस": "piece",
    "नग": "piece",
    "tin": "tin",
    "tins": "tin",
    "jar": "jar",
    "jars": "jar",
    "dozen": "dozen",
    "dozens": "dozen",
    "दर्जन": "dozen",
}

_SEARCH_STOPWORDS = {
    "of", "in", "the", "a", "an", "for", "and", "or",
    "ka", "ke", "ki", "ko", "se", "mein", "me",
    "का", "के", "की", "को", "में", "से",
}


def normalize_unit(unit: str | None, default: str = "piece") -> str:
    """Normalize singular/plural and regional unit tokens into a canonical label."""
    if not unit or not isinstance(unit, str):
        return default
    raw = " ".join(unit.strip().lower().split())
    if not raw:
        return default
    if raw in _UNIT_CANONICAL_MAP:
        return _UNIT_CANONICAL_MAP[raw]
    if raw.endswith("s") and len(raw) > 2 and raw[:-1] in _UNIT_CANONICAL_MAP:
        return _UNIT_CANONICAL_MAP[raw[:-1]]
    return raw[:30]


def normalize_search_key(*parts: str | None) -> str:
    """Normalize text for deterministic item/product key matching."""
    combined = " ".join(str(p or "").strip() for p in parts if p and str(p).strip())
    low = combined.lower().translate(str.maketrans({"-": " ", "_": " ", ".": " "}))
    tokens = [t for t in re.split(r"\s+", low) if t and t not in _SEARCH_STOPWORDS]
    return " ".join(tokens)[:180]


def _item_tokens(item_row: sqlite3.Row | dict[str, Any]) -> set[str]:
    aliases: list[str] = []
    raw_aliases = item_row["aliases_json"] if isinstance(item_row, sqlite3.Row) else item_row.get("aliases_json")
    if isinstance(raw_aliases, str) and raw_aliases.strip():
        try:
            parsed = json.loads(raw_aliases)
            if isinstance(parsed, list):
                aliases = [str(a) for a in parsed if a]
        except ValueError:
            aliases = []
    elif isinstance(item_row, dict) and isinstance(item_row.get("aliases"), list):
        aliases = [str(a) for a in item_row["aliases"] if a]

    key = normalize_search_key(
        item_row["brand"] if isinstance(item_row, sqlite3.Row) else item_row.get("brand"),
        item_row["product_name"] if isinstance(item_row, sqlite3.Row) else item_row.get("product_name"),
        item_row["variant"] if isinstance(item_row, sqlite3.Row) else item_row.get("variant"),
        item_row["package_size"] if isinstance(item_row, sqlite3.Row) else item_row.get("package_size"),
        *aliases,
    )
    return set(key.split()) if key else set()


def _item_display_label(item: dict[str, Any]) -> str:
    parts = [p for p in (item.get("brand"), item.get("product_name"), item.get("variant")) if p]
    if not parts and item.get("product_name"):
        parts = [item["product_name"]]
    return " ".join(parts)


def convert_to_base_quantity(
    item: dict[str, Any],
    quantity: float,
    unit: str | None,
    *,
    explicit_conversion: float | None = None,
) -> tuple[float, float, bool]:
    """Convert `(quantity, unit)` into the item's `base_unit` deterministically.

    Returns `(base_qty, conversion_factor_applied, needs_conversion)`.
    Never assumes an unknown conversion factor.
    """
    qty = float(quantity)
    base_unit = normalize_unit(item.get("base_unit"), default="packet")
    req_unit = normalize_unit(unit, default=base_unit) if unit else base_unit

    if req_unit == base_unit:
        return round(qty, 3), 1.0, False

    if explicit_conversion is not None and float(explicit_conversion) > 0:
        factor = float(explicit_conversion)
        return round(qty * factor, 3), factor, False

    purchase_unit = item.get("purchase_unit")
    conv_factor = item.get("conversion_factor")
    if (
        purchase_unit
        and conv_factor is not None
        and float(conv_factor) > 0
        and normalize_unit(purchase_unit) == req_unit
    ):
        factor = float(conv_factor)
        return round(qty * factor, 3), factor, False

    return 0.0, 0.0, True


def _load_item_row(conn: sqlite3.Connection, item_id: int, shop_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT i.*, COALESCE(b.current_quantity, 0.0) AS current_quantity,
               COALESCE(b.unit, i.base_unit) AS balance_unit,
               COALESCE(b.updated_at, i.updated_at) AS balance_updated_at
        FROM inventory_items i
        LEFT JOIN stock_balances b ON b.item_id = i.id
        WHERE i.id = ? AND i.shop_id = ?
        """,
        (item_id, shop_id),
    ).fetchone()


def _row_to_item_dict(
    row: sqlite3.Row,
    *,
    movements: list[dict[str, Any]] | None = None,
    expected_incoming: dict[str, Any] | None = None,
    restock_suggestion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        aliases = json.loads(row["aliases_json"] or "[]")
        if not isinstance(aliases, list):
            aliases = []
    except ValueError:
        aliases = []

    current_qty = round(float(row["current_quantity"]), 3)
    threshold = float(row["low_stock_threshold"]) if row["low_stock_threshold"] is not None else None
    is_low_stock = threshold is not None and current_qty <= threshold

    return {
        "id": int(row["id"]),
        "product_name": str(row["product_name"]),
        "brand": row["brand"],
        "variant": row["variant"],
        "package_size": row["package_size"],
        "base_unit": str(row["base_unit"]),
        "purchase_unit": row["purchase_unit"],
        "conversion_factor": float(row["conversion_factor"]) if row["conversion_factor"] is not None else None,
        "low_stock_threshold": threshold,
        "is_low_stock": is_low_stock,
        "aliases": [str(a) for a in aliases],
        "current_quantity": current_qty,
        "unit": str(row["balance_unit"] or row["base_unit"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["balance_updated_at"] or row["updated_at"]),
        "movements": movements if movements is not None else [],
        "expected_incoming": expected_incoming,
        "restock_suggestion": restock_suggestion,
    }


def _row_to_movement_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "item_id": int(row["item_id"]),
        "movement_type": str(row["movement_type"]),
        "quantity_delta": round(float(row["quantity_delta"]), 3),
        "reported_quantity": round(float(row["reported_quantity"]), 3),
        "reported_unit": str(row["reported_unit"]),
        "base_unit": str(row["base_unit"]),
        "conversion_applied": float(row["conversion_applied"]),
        "source": str(row["source"]),
        "confirmation_status": str(row["confirmation_status"]),
        "source_delivery_id": int(row["source_delivery_id"]) if row["source_delivery_id"] is not None else None,
        "source_delivery_item_id": int(row["source_delivery_item_id"]) if row["source_delivery_item_id"] is not None else None,
        "note": row["note"],
        "original_transcript": row["original_transcript"],
        "client_request_id": row["client_request_id"],
        "created_at": str(row["created_at"]),
    }


def _query_open_promises_by_item(conn: sqlite3.Connection, shop_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT id, party_name, commitment_type, item_name, quantity, fulfilled_quantity, unit, due_date, status
        FROM commitments
        WHERE shop_id = ?
          AND party_kind = 'supplier'
          AND commitment_type IN ('product_delivery', 'damaged_replacement', 'missing_replacement')
          AND status IN ('pending', 'partially_fulfilled', 'overdue')
          AND item_name IS NOT NULL
        ORDER BY id DESC
        """,
        (shop_id,),
    ).fetchall()


def _query_missed_demand_30d(conn: sqlite3.Connection, shop_id: int) -> list[sqlite3.Row]:
    cutoff = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return conn.execute(
        """
        SELECT product_name, product_key,
               COUNT(*) AS event_count,
               SUM(COALESCE(customer_count, 1)) AS total_customers,
               SUM(COALESCE(requested_quantity, 0)) AS total_requested_qty
        FROM missed_demand_events
        WHERE shop_id = ? AND occurred_at >= ?
        GROUP BY LOWER(product_key)
        """,
        (shop_id, cutoff),
    ).fetchall()


def _match_promise_rows(item: dict[str, Any], promise_rows: list[sqlite3.Row]) -> dict[str, Any] | None:
    item_toks = _item_tokens(item)
    prod_toks = set(normalize_search_key(item.get("product_name")).split())
    if not prod_toks:
        return None
    matched: list[dict[str, Any]] = []
    total_qty = 0.0
    unit_seen: str | None = None
    for p in promise_rows:
        p_toks = set(normalize_search_key(str(p["item_name"] or "")).split())
        if not p_toks:
            continue
        if p_toks.issubset(item_toks) or prod_toks.issubset(p_toks):
            qty = float(p["quantity"] or 0.0)
            ful = float(p["fulfilled_quantity"] or 0.0)
            rem = round(max(0.0, qty - ful), 3)
            if rem <= 0 and qty > 0:
                continue
            total_qty = round(total_qty + rem, 3)
            if not unit_seen and p["unit"]:
                unit_seen = normalize_unit(str(p["unit"]))
            matched.append(
                {
                    "id": int(p["id"]),
                    "party_name": str(p["party_name"]),
                    "remaining_quantity": rem if qty > 0 else None,
                    "unit": p["unit"],
                    "due_date": p["due_date"],
                    "status": str(p["status"]),
                }
            )
    if not matched:
        return None
    return {
        "quantity": total_qty,
        "unit": unit_seen or item.get("base_unit"),
        "count": len(matched),
        "commitments": matched[:5],
    }


def _match_lost_sales_suggestion(
    item: dict[str, Any],
    missed_rows: list[sqlite3.Row],
) -> dict[str, Any] | None:
    item_toks = _item_tokens(item)
    prod_toks = set(normalize_search_key(item.get("product_name")).split())
    if not prod_toks:
        return None
    events = 0
    customers = 0
    req_qty = 0.0
    for r in missed_rows:
        m_toks = set(normalize_search_key(str(r["product_name"] or r["product_key"] or "")).split())
        if not m_toks:
            continue
        if m_toks.issubset(item_toks) or prod_toks.issubset(m_toks):
            events += int(r["event_count"] or 0)
            customers += int(r["total_customers"] or 0)
            req_qty += float(r["total_requested_qty"] or 0.0)
    if events == 0:
        return None
    return {
        "missed_events_30d": events,
        "missed_customers_30d": customers,
        "requested_quantity_30d": round(req_qty, 3) if req_qty > 0 else None,
        "suggested_restock": True,
    }


def resolve_inventory_item(
    conn: sqlite3.Connection,
    shop_id: int,
    query: str,
    *,
    brand: str | None = None,
    variant: str | None = None,
) -> tuple[str, dict[str, Any] | None, list[dict[str, Any]]]:
    """Resolve `query` against shop inventory items -> ('exact'|'ambiguous'|'none', item, candidates)."""
    q_norm = normalize_search_key(brand, query, variant)
    if not q_norm:
        return "none", None, []
    q_tokens = set(q_norm.split())

    rows = conn.execute(
        """
        SELECT i.*, COALESCE(b.current_quantity, 0.0) AS current_quantity,
               COALESCE(b.unit, i.base_unit) AS balance_unit,
               COALESCE(b.updated_at, i.updated_at) AS balance_updated_at
        FROM inventory_items i
        LEFT JOIN stock_balances b ON b.item_id = i.id
        WHERE i.shop_id = ?
        ORDER BY i.id ASC
        """,
        (shop_id,),
    ).fetchall()

    scored: list[tuple[float, sqlite3.Row, dict[str, Any]]] = []
    for row in rows:
        item_dict = _row_to_item_dict(row)
        item_toks = _item_tokens(row)
        prod_norm = normalize_search_key(row["product_name"])
        full_norm = normalize_search_key(row["brand"], row["product_name"], row["variant"], row["package_size"])
        brand_prod_norm = normalize_search_key(row["brand"], row["product_name"])
        alias_norms = {normalize_search_key(a) for a in item_dict["aliases"] if normalize_search_key(a)}

        if q_norm in {full_norm, brand_prod_norm} or q_norm in alias_norms:
            scored.append((1.0, row, item_dict))
            continue

        if q_tokens.issubset(item_toks):
            extra = len(item_toks - q_tokens)
            score = 0.92 - min(0.2, extra * 0.03)
            scored.append((score, row, item_dict))
            continue

        prod_toks = set(prod_norm.split())
        if prod_toks and prod_toks.issubset(q_tokens):
            overlap = len(q_tokens & item_toks) / max(1, len(item_toks))
            scored.append((0.75 + 0.15 * overlap, row, item_dict))
            continue

        # Partial token overlap >= 1 meaningful non-unit token matching product_name or brand
        brand_toks = set(normalize_search_key(row["brand"]).split())
        shared = q_tokens & (prod_toks | brand_toks)
        if shared:
            score = 0.5 + 0.3 * (len(shared) / max(1, len(q_tokens | prod_toks)))
            scored.append((score, row, item_dict))

    if not scored:
        return "none", None, []

    scored.sort(key=lambda x: (-x[0], int(x[1]["id"])))
    top_score = scored[0][0]
    exact_ties = [item for sc, _, item in scored if sc >= 0.99]
    if len(exact_ties) == 1:
        return "exact", exact_ties[0], [exact_ties[0]]

    # Check if top matches are ambiguous across distinct brands/variants (e.g. "atta" matches 2 brands)
    close_candidates = [item for sc, _, item in scored if top_score - sc <= 0.08]
    if len(close_candidates) == 1:
        return "exact", close_candidates[0], [close_candidates[0]]

    if len(close_candidates) > 1:
        return "ambiguous", None, close_candidates[:5]

    return "exact", scored[0][2], [scored[0][2]]


def get_inventory_item(
    conn: sqlite3.Connection,
    item_id: int,
    *,
    shop_id: int,
    movement_limit: int = 12,
) -> dict[str, Any] | None:
    """Return one inventory item for `shop_id` with balance, recent movements, and cross-module context."""
    row = _load_item_row(conn, item_id, shop_id)
    if row is None:
        return None
    mov_rows = conn.execute(
        """
        SELECT * FROM stock_movements
        WHERE shop_id = ? AND item_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        (shop_id, item_id, movement_limit),
    ).fetchall()
    item = _row_to_item_dict(row, movements=[_row_to_movement_dict(m) for m in mov_rows])
    promises = _query_open_promises_by_item(conn, shop_id)
    missed = _query_missed_demand_30d(conn, shop_id)
    item["expected_incoming"] = _match_promise_rows(item, promises)
    item["restock_suggestion"] = _match_lost_sales_suggestion(item, missed)
    return item


def create_inventory_item(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    product_name: str,
    brand: str | None = None,
    variant: str | None = None,
    package_size: str | None = None,
    base_unit: str = "packet",
    purchase_unit: str | None = None,
    conversion_factor: float | None = None,
    initial_quantity: float = 0.0,
    low_stock_threshold: float | None = None,
    aliases: list[str] | None = None,
    original_transcript: str | None = None,
    client_request_id: str | None = None,
    source: str = "voice",
    auth: AuthContext | None = None,
) -> tuple[dict[str, Any], bool]:
    """Create a shop-scoped inventory item with initial balance and movement idempotently."""
    if client_request_id:
        existing_mov = conn.execute(
            "SELECT item_id FROM stock_movements WHERE shop_id = ? AND client_request_id = ?",
            (shop_id, client_request_id),
        ).fetchone()
        if existing_mov is not None:
            return get_inventory_item(conn, int(existing_mov["item_id"]), shop_id=shop_id) or {}, False

    clean_product = " ".join(product_name.strip().split())[:100]
    if not clean_product:
        raise ValueError("Product name is required.")
    clean_brand = " ".join(brand.strip().split())[:80] if brand and brand.strip() else None
    clean_variant = " ".join(variant.strip().split())[:80] if variant and variant.strip() else None
    clean_pkg = " ".join(package_size.strip().split())[:60] if package_size and package_size.strip() else None
    clean_base_unit = normalize_unit(base_unit, default="packet")
    clean_purchase_unit = normalize_unit(purchase_unit) if purchase_unit and purchase_unit.strip() else None
    init_qty = max(0.0, round(float(initial_quantity), 3))

    search_key = normalize_search_key(clean_brand, clean_product, clean_variant, clean_pkg)
    existing_item = conn.execute(
        "SELECT id FROM inventory_items WHERE shop_id = ? AND search_key = ?",
        (shop_id, search_key),
    ).fetchone()
    if existing_item is not None:
        return get_inventory_item(conn, int(existing_item["id"]), shop_id=shop_id) or {}, False

    alias_list: list[str] = []
    for cand in (aliases or []):
        c = " ".join(str(cand).strip().split())[:80]
        if c and c.lower() not in {a.lower() for a in alias_list}:
            alias_list.append(c)
    if clean_brand and clean_product:
        combined = f"{clean_brand} {clean_product}"
        if combined.lower() not in {a.lower() for a in alias_list}:
            alias_list.append(combined)

    ts = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO inventory_items (
            shop_id, product_name, brand, variant, package_size,
            base_unit, purchase_unit, conversion_factor, low_stock_threshold,
            aliases_json, search_key, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            clean_product,
            clean_brand,
            clean_variant,
            clean_pkg,
            clean_base_unit,
            clean_purchase_unit,
            float(conversion_factor) if conversion_factor is not None else None,
            float(low_stock_threshold) if low_stock_threshold is not None else None,
            json.dumps(alias_list, ensure_ascii=False),
            search_key,
            ts,
            ts,
        ),
    )
    item_id = int(cur.lastrowid)

    conn.execute(
        """
        INSERT INTO stock_balances (item_id, shop_id, current_quantity, unit, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (item_id, shop_id, init_qty, clean_base_unit, ts),
    )

    clean_source = source if source in {"voice", "typed", "delivery", "adjustment", "system"} else "voice"
    conn.execute(
        """
        INSERT INTO stock_movements (
            shop_id, item_id, movement_type, quantity_delta,
            reported_quantity, reported_unit, base_unit, conversion_applied,
            source, confirmation_status, note, original_transcript, client_request_id, created_at
        )
        VALUES (?, ?, 'initial_stock', ?, ?, ?, ?, 1.0, ?, 'confirmed', ?, ?, ?, ?)
        """,
        (
            shop_id,
            item_id,
            init_qty,
            init_qty,
            clean_base_unit,
            clean_base_unit,
            clean_source,
            "Initial confirmed stock",
            original_transcript,
            client_request_id,
            ts,
        ),
    )

    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=auth.user_id if auth else None,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type="inventory_item_created",
        module="inventory",
        record_id=str(item_id),
        new_value={
            "product_name": clean_product,
            "brand": clean_brand,
            "variant": clean_variant,
            "package_size": clean_pkg,
            "base_unit": clean_base_unit,
            "initial_quantity": init_qty,
        },
        source=clean_source if clean_source in {"voice", "typed"} else "manual",
        auth_context={"role": auth.role if auth else "owner"},
        client_request_id=client_request_id,
        created_at=ts,
    )
    return get_inventory_item(conn, item_id, shop_id=shop_id) or {}, True


def record_stock_movement(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    item_id: int,
    movement_type: str,
    quantity: float,
    unit: str | None = None,
    conversion_factor: float | None = None,
    save_conversion: bool = True,
    source: str = "voice",
    confirmation_status: str = "confirmed",
    source_delivery_id: int | None = None,
    source_delivery_item_id: int | None = None,
    note: str | None = None,
    original_transcript: str | None = None,
    client_request_id: str | None = None,
    auth: AuthContext | None = None,
) -> tuple[dict[str, Any], bool]:
    """Record a stock movement idempotently and update accepted `stock_balances` deterministically."""
    if client_request_id:
        existing_mov = conn.execute(
            "SELECT item_id FROM stock_movements WHERE shop_id = ? AND client_request_id = ?",
            (shop_id, client_request_id),
        ).fetchone()
        if existing_mov is not None:
            return get_inventory_item(conn, int(existing_mov["item_id"]), shop_id=shop_id) or {}, False

    item = get_inventory_item(conn, item_id, shop_id=shop_id)
    if item is None:
        raise LookupError(f"Inventory item {item_id} not found.")

    valid_types = {
        "initial_stock",
        "stock_received",
        "stock_sold",
        "damaged_goods",
        "missing_goods",
        "adjustment",
        "correction",
    }
    if movement_type not in valid_types:
        raise ValueError(f"Unsupported movement_type: {movement_type}")

    rep_qty = float(quantity)
    if rep_qty < 0:
        raise ValueError("Movement quantity cannot be negative.")

    base_unit = normalize_unit(item["base_unit"])
    rep_unit = normalize_unit(unit, default=base_unit) if unit else base_unit
    base_qty, applied_factor, needs_conv = convert_to_base_quantity(
        item,
        rep_qty,
        rep_unit,
        explicit_conversion=conversion_factor,
    )
    if needs_conv:
        raise ValueError(
            f"Conversion factor required from '{rep_unit}' to '{base_unit}' for {_item_display_label(item)}."
        )

    current_qty = float(item["current_quantity"])
    if movement_type in {"initial_stock", "stock_received"}:
        delta = base_qty
    elif movement_type == "stock_sold":
        if current_qty - base_qty < -1e-6:
            raise ValueError(
                f"Insufficient stock for {_item_display_label(item)}: available {current_qty:g} {base_unit}, requested {base_qty:g} {base_unit}."
            )
        delta = -base_qty
    elif movement_type in {"damaged_goods", "missing_goods"}:
        # Missing and damaged goods are audited explicitly without inflating accepted stock.
        delta = 0.0
    else:
        # adjustment / correction: set signed delta if adjustment note indicates decrease or add
        delta = base_qty if confirmation_status == "confirmed" else 0.0

    if confirmation_status != "confirmed":
        delta = 0.0

    new_qty = round(max(0.0, current_qty + delta), 3)
    ts = utc_now_iso()

    if (
        save_conversion
        and conversion_factor is not None
        and float(conversion_factor) > 0
        and rep_unit != base_unit
        and item.get("conversion_factor") is None
    ):
        conn.execute(
            """
            UPDATE inventory_items
            SET purchase_unit = ?, conversion_factor = ?, updated_at = ?
            WHERE id = ? AND shop_id = ?
            """,
            (rep_unit, float(conversion_factor), ts, item_id, shop_id),
        )

    conn.execute(
        """
        UPDATE stock_balances
        SET current_quantity = ?, unit = ?, updated_at = ?
        WHERE item_id = ? AND shop_id = ?
        """,
        (new_qty, base_unit, ts, item_id, shop_id),
    )

    clean_source = source if source in {"voice", "typed", "delivery", "adjustment", "system"} else "voice"
    conn.execute(
        """
        INSERT INTO stock_movements (
            shop_id, item_id, movement_type, quantity_delta,
            reported_quantity, reported_unit, base_unit, conversion_applied,
            source, confirmation_status, source_delivery_id, source_delivery_item_id,
            note, original_transcript, client_request_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            item_id,
            movement_type,
            round(delta, 3),
            round(rep_qty, 3),
            rep_unit,
            base_unit,
            applied_factor,
            clean_source,
            confirmation_status,
            source_delivery_id,
            source_delivery_item_id,
            note.strip()[:200] if note else None,
            original_transcript,
            client_request_id,
            ts,
        ),
    )

    append_audit_event(
        conn,
        shop_id=shop_id,
        actor_user_id=auth.user_id if auth else None,
        actor_username=auth.username if auth else "system",
        actor_role=auth.role if auth else "owner",
        action_type=f"inventory_{movement_type}",
        module="inventory",
        record_id=str(item_id),
        previous_value={"current_quantity": current_qty, "unit": base_unit},
        new_value={
            "current_quantity": new_qty,
            "quantity_delta": round(delta, 3),
            "reported_quantity": round(rep_qty, 3),
            "reported_unit": rep_unit,
        },
        source=clean_source if clean_source in {"voice", "typed"} else "manual",
        auth_context={"role": auth.role if auth else "owner"},
        client_request_id=client_request_id,
        created_at=ts,
    )

    return get_inventory_item(conn, item_id, shop_id=shop_id) or {}, True


def update_low_stock_threshold(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    item_id: int,
    low_stock_threshold: float | None,
) -> dict[str, Any]:
    """Configure or clear the low-stock alert threshold for `item_id`."""
    item = get_inventory_item(conn, item_id, shop_id=shop_id)
    if item is None:
        raise LookupError(f"Inventory item {item_id} not found.")
    ts = utc_now_iso()
    val = float(low_stock_threshold) if low_stock_threshold is not None else None
    conn.execute(
        "UPDATE inventory_items SET low_stock_threshold = ?, updated_at = ? WHERE id = ? AND shop_id = ?",
        (val, ts, item_id, shop_id),
    )
    return get_inventory_item(conn, item_id, shop_id=shop_id) or {}


def list_inventory(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    low_stock_only: bool = False,
) -> dict[str, Any]:
    """List shop inventory items with balances, recent movements, Promise incoming, and Lost-Sale suggestions."""
    rows = conn.execute(
        """
        SELECT i.*, COALESCE(b.current_quantity, 0.0) AS current_quantity,
               COALESCE(b.unit, i.base_unit) AS balance_unit,
               COALESCE(b.updated_at, i.updated_at) AS balance_updated_at
        FROM inventory_items i
        LEFT JOIN stock_balances b ON b.item_id = i.id
        WHERE i.shop_id = ?
        ORDER BY i.updated_at DESC, i.id DESC
        """,
        (shop_id,),
    ).fetchall()

    mov_rows = conn.execute(
        """
        SELECT * FROM stock_movements
        WHERE shop_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT 250
        """,
        (shop_id,),
    ).fetchall()
    mov_by_item: dict[int, list[dict[str, Any]]] = {}
    for m in mov_rows:
        iid = int(m["item_id"])
        bucket = mov_by_item.setdefault(iid, [])
        if len(bucket) < 5:
            bucket.append(_row_to_movement_dict(m))

    promises = _query_open_promises_by_item(conn, shop_id)
    missed = _query_missed_demand_30d(conn, shop_id)

    all_items: list[dict[str, Any]] = []
    for r in rows:
        iid = int(r["id"])
        item = _row_to_item_dict(r, movements=mov_by_item.get(iid, []))
        item["expected_incoming"] = _match_promise_rows(item, promises)
        item["restock_suggestion"] = _match_lost_sales_suggestion(item, missed)
        all_items.append(item)

    low_items = [it for it in all_items if it["is_low_stock"] or (it["restock_suggestion"] is not None)]
    display_items = low_items if low_stock_only else all_items

    return {
        "items": display_items,
        "counts": {
            "total_items": len(all_items),
            "low_stock": sum(1 for it in all_items if it["is_low_stock"]),
            "restock_suggested": sum(1 for it in all_items if it["restock_suggestion"] is not None),
        },
        "recent_movements": [_row_to_movement_dict(m) for m in mov_rows[:20]],
    }


def apply_confirmed_delivery_to_inventory(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    delivery: dict[str, Any],
    auth: AuthContext | None = None,
) -> list[dict[str, Any]]:
    """Idempotently sync accepted quantities from a confirmed Aaya Kya? delivery into Inventory.

    Damaged and missing quantities are recorded with `quantity_delta = 0.0` for auditability
    and never inflate accepted `stock_balances`. Unknown unit conversions are safely skipped.
    """
    if not delivery or delivery.get("approval_status") != "confirmed":
        return []
    delivery_id = int(delivery["id"])
    supplier = str(delivery.get("supplier_name") or "").strip()
    transcript = delivery.get("original_transcript")
    applied: list[dict[str, Any]] = []

    for line in delivery.get("items") or []:
        line_id = int(line["id"])
        prod_name = str(line.get("product_name") or "").strip()
        if not prod_name:
            continue
        match_status, matched_item, _ = resolve_inventory_item(conn, shop_id, prod_name)
        if match_status != "exact" or matched_item is None:
            continue

        item_id = int(matched_item["id"])
        unit = line.get("unit")
        received_qty = max(0.0, float(line.get("received_quantity") or 0.0))
        damaged_qty = max(0.0, float(line.get("damaged_quantity") or 0.0))
        missing_qty = max(0.0, float(line.get("missing_quantity") or 0.0))
        accepted_qty = round(max(0.0, received_qty - damaged_qty), 3)

        if accepted_qty > 0:
            _, _, needs_conv = convert_to_base_quantity(matched_item, accepted_qty, unit)
            if not needs_conv:
                _, created = record_stock_movement(
                    conn,
                    shop_id=shop_id,
                    item_id=item_id,
                    movement_type="stock_received",
                    quantity=accepted_qty,
                    unit=unit,
                    source="delivery",
                    confirmation_status="confirmed",
                    source_delivery_id=delivery_id,
                    source_delivery_item_id=line_id,
                    note=f"Delivery #{delivery_id} from {supplier}" if supplier else f"Delivery #{delivery_id}",
                    original_transcript=transcript,
                    client_request_id=f"delivery:{delivery_id}:item:{line_id}:accepted",
                    auth=auth,
                )
                if created:
                    applied.append({"item_id": item_id, "type": "stock_received", "quantity": accepted_qty})

        if damaged_qty > 0:
            _, _, needs_conv = convert_to_base_quantity(matched_item, damaged_qty, unit)
            if not needs_conv:
                record_stock_movement(
                    conn,
                    shop_id=shop_id,
                    item_id=item_id,
                    movement_type="damaged_goods",
                    quantity=damaged_qty,
                    unit=unit,
                    source="delivery",
                    confirmation_status="confirmed",
                    source_delivery_id=delivery_id,
                    source_delivery_item_id=line_id,
                    note=f"Damaged in delivery #{delivery_id} from {supplier}",
                    original_transcript=transcript,
                    client_request_id=f"delivery:{delivery_id}:item:{line_id}:damaged",
                    auth=auth,
                )

        if missing_qty > 0:
            _, _, needs_conv = convert_to_base_quantity(matched_item, missing_qty, unit)
            if not needs_conv:
                record_stock_movement(
                    conn,
                    shop_id=shop_id,
                    item_id=item_id,
                    movement_type="missing_goods",
                    quantity=missing_qty,
                    unit=unit,
                    source="delivery",
                    confirmation_status="confirmed",
                    source_delivery_id=delivery_id,
                    source_delivery_item_id=line_id,
                    note=f"Missing in delivery #{delivery_id} from {supplier}",
                    original_transcript=transcript,
                    client_request_id=f"delivery:{delivery_id}:item:{line_id}:missing",
                    auth=auth,
                )

    return applied
