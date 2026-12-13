"""Unified Business Intelligence & Overview service scoped to a single shop."""

import sqlite3
from typing import Any

from app.services.deliveries import list_deliveries
from app.services.ledger import get_today_summary, list_customers_with_balances
from app.services.lost_sales import get_lost_sales_intelligence
from app.services.promises import OPEN_STATUSES, list_commitments


def get_business_overview(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
) -> dict[str, Any]:
    """Aggregate real stored metrics for `shop_id` across all four pillars."""
    today_khata = get_today_summary(conn, shop_id=shop_id)
    customers_data = list_customers_with_balances(conn, shop_id=shop_id)

    promises_data = list_commitments(conn, shop_id=shop_id)
    p_counts = promises_data["counts"]
    open_promises = [c for c in promises_data["commitments"] if c["status"] in OPEN_STATUSES]
    overdue_promises = [c for c in open_promises if c["status"] == "overdue"]

    lost_week = get_lost_sales_intelligence(conn, shop_id=shop_id, period="7d")
    top_missed = lost_week["products"][0] if lost_week["products"] else None

    deliveries_data = list_deliveries(conn, shop_id=shop_id, limit=15)
    unresolved_deliveries = [
        d for d in deliveries_data["deliveries"] if d["status"] == "discrepancy_recorded"
    ]

    attention_items: list[dict[str, Any]] = []

    for c in overdue_promises[:3]:
        attention_items.append(
            {
                "kind": "overdue_promise",
                "module": "promises",
                "id": c["id"],
                "party_name": c["party_name"],
                "commitment_type": c["commitment_type"],
                "item_name": c["item_name"],
                "quantity": c["quantity"],
                "unit": c["unit"],
                "amount": c["amount"],
                "due_condition": c["due_condition"],
                "due_date": c["due_date"],
                "description": c["description"],
                "title": f"Overdue: {c['party_name']}",
                "subtitle": c["description"],
                "badge": "Overdue",
            }
        )

    for d in unresolved_deliveries[:3]:
        missing_total = sum(1 for it in d["items"] if it["missing_quantity"] > 0)
        damaged_total = sum(1 for it in d["items"] if it["damaged_quantity"] > 0)
        parts = []
        if missing_total:
            parts.append(f"{missing_total} missing")
        if damaged_total:
            parts.append(f"{damaged_total} damaged")
        attention_items.append(
            {
                "kind": "delivery_discrepancy",
                "module": "deliveries",
                "id": d["id"],
                "supplier_name": d["supplier_name"],
                "delivery_date": d["delivery_date"],
                "missing_count": missing_total,
                "damaged_count": damaged_total,
                "title": f"Delivery issue: {d['supplier_name']}",
                "subtitle": f"{d['delivery_date']} — {', '.join(parts) or 'discrepancy'}",
                "badge": "Verify",
            }
        )

    for p in lost_week["products"][:3]:
        if p["customers"] >= 2:
            attention_items.append(
                {
                    "kind": "repeated_missed_demand",
                    "module": "lost_sales",
                    "id": p["product_key"],
                    "product_name": p["product_name"],
                    "customers": p["customers"],
                    "main_reason": p["main_reason"],
                    "title": f"Demand: {p['product_name']}",
                    "subtitle": f"{p['customers']} customers this week ({p['main_reason'].replace('_', ' ')})",
                    "badge": "Stock?",
                }
            )

    return {
        "khata": {
            "total_baaki": customers_data["total_baaki"],
            "customer_count": len(customers_data["customers"]),
            "today_credit": today_khata["credit_total"],
            "today_payment": today_khata["payment_total"],
            "today_entries": today_khata["entries"],
        },
        "promises": {
            "pending_count": p_counts["pending"] + p_counts["partially_fulfilled"],
            "overdue_count": p_counts["overdue"],
            "open_count": len(open_promises),
            "fulfilled_count": p_counts["fulfilled"],
        },
        "lost_sales": {
            "week_requests": lost_week["total_customers"],
            "week_events": lost_week["total_events"],
            "top_product": top_missed["product_name"] if top_missed else None,
            "top_product_requests": top_missed["customers"] if top_missed else 0,
        },
        "deliveries": {
            "recent_count": deliveries_data["total"],
            "discrepancy_count": len(unresolved_deliveries),
        },
        "attention": attention_items[:8],
    }
