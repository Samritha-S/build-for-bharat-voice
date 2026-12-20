"""Demo sample khata seeder scoped strictly to a specific shop_id."""

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.customers import add_alias, create_customer
from app.services.deliveries import create_delivery_audit
from app.services.inventory import create_inventory_item, record_stock_movement
from app.services.ledger import create_entry
from app.services.lost_sales import create_missed_demand_event
from app.services.promises import create_commitment

SAMPLE_CUSTOMERS: list[dict[str, Any]] = [
    {
        "display_name": "Ramesh",
        "aliases": ["Ramesh", "रमेश", "ரமேஷ்"],
        "entries": [
            (6, "credit", 500, "hi-IN", "रमेश को 500 रुपये उधार"),
            (3, "payment", 200, "hi-IN", "रमेश ने 200 दिए"),
            (0, "credit", 150, "en-IN", "Ramesh 150 udhaar"),
        ],
    },
    {
        "display_name": "Sunita",
        "aliases": ["Sunita", "सुनीता", "சுனிதா"],
        "entries": [
            (5, "credit", 1200, "hi-IN", "सुनीता को 1200 उधार"),
            (2, "payment", 400, "hi-IN", "सुनीता ने 400 रुपये दिए"),
            (0, "credit", 400, "hi-IN", "सुनीता को चार सौ रुपये उधार"),
        ],
    },
    {
        "display_name": "Karthik",
        "aliases": ["Karthik", "कार्तिक", "கார்த்திக்"],
        "entries": [
            (4, "credit", 850, "ta-IN", "கார்த்திக்கு 850 ரூபாய் கடன்"),
            (1, "payment", 350, "ta-IN", "கார்த்திக் 350 ரூபாய் கொடுத்தார்"),
            (0, "credit", 350, "ta-IN", "கார்த்திக்கு 350 ரூபாய் கடன்"),
        ],
    },
    {
        "display_name": "Abdul",
        "aliases": ["Abdul", "अब्दुल", "அப்துல்"],
        "entries": [
            (6, "credit", 600, "hi-IN", "अब्दुल को 600 उधार"),
            (2, "payment", 600, "en-IN", "Abdul paid 600"),
        ],
    },
    {
        "display_name": "Meena",
        "aliases": ["Meena", "मीना", "மீனா"],
        "entries": [
            (5, "credit", 1500, "en-IN", "one thousand five hundred credit Meena"),
            (3, "credit", 900, "ta-IN", "மீனாவுக்கு 900 ரூபாய் கடன்"),
            (1, "payment", 300, "en-IN", "Meena paid 300"),
        ],
    },
]


DEMO_INVENTORY_ITEMS: list[dict[str, Any]] = [
    {
        "key": "atta",
        "product_name": "Atta",
        "brand": "Aashirvaad",
        "variant": "5 kg",
        "package_size": "5 kg",
        "base_unit": "packet",
        "purchase_unit": "bag",
        "conversion_factor": 5.0,
        "initial_quantity": 12.0,
        "low_stock_threshold": 5.0,
        "aliases": ["aashirvaad atta", "atta", "आटा", "आशीर्वाद आटा"],
        "movements": [
            ("stock_received", 5.0, "packet", "Fresh 5 kg atta stock received"),
            ("stock_sold", 6.0, "packet", "Walk-in evening sales"),
        ],
    },
    {
        "key": "oil",
        "product_name": "Oil Bottles",
        "brand": "Fortune",
        "variant": "1 L",
        "package_size": "1 L",
        "base_unit": "bottle",
        "purchase_unit": "carton",
        "conversion_factor": 12.0,
        "initial_quantity": 3.0,
        "low_stock_threshold": 6.0,
        "aliases": ["oil", "oil bottles", "fortune oil", "तेल"],
        "movements": [],
    },
    {
        "key": "salt",
        "product_name": "Salt",
        "brand": "Tata",
        "variant": "1 kg",
        "package_size": "1 kg",
        "base_unit": "packet",
        "purchase_unit": None,
        "conversion_factor": None,
        "initial_quantity": 18.0,
        "low_stock_threshold": 8.0,
        "aliases": ["tata salt", "salt", "नमक"],
        "movements": [],
    },
    {
        "key": "butter",
        "product_name": "Butter",
        "brand": "Aavin",
        "variant": "500 g",
        "package_size": "500 g",
        "base_unit": "packet",
        "purchase_unit": None,
        "conversion_factor": None,
        "initial_quantity": 1.0,
        "low_stock_threshold": 5.0,
        "aliases": ["aavin butter", "butter", "मक्खन"],
        "movements": [],
    },
    {
        "key": "biscuits",
        "product_name": "Biscuits",
        "brand": "Parle-G",
        "variant": "100 g",
        "package_size": "100 g",
        "base_unit": "packet",
        "purchase_unit": "carton",
        "conversion_factor": 24.0,
        "initial_quantity": 20.0,
        "low_stock_threshold": 10.0,
        "aliases": ["parle-g", "parle g", "biscuits", "बिस्कुट"],
        "movements": [],
    },
    {
        "key": "rice",
        "product_name": "Rice",
        "brand": "Sona Masoori",
        "variant": "10 kg",
        "package_size": "10 kg",
        "base_unit": "bag",
        "purchase_unit": None,
        "conversion_factor": None,
        "initial_quantity": 4.0,
        "low_stock_threshold": 5.0,
        "aliases": ["rice", "sona masoori", "sona masoori rice", "चावल"],
        "movements": [],
    },
]


def _seed_demo_inventory(conn: sqlite3.Connection, *, shop_id: int) -> int:
    created_count = 0
    for spec in DEMO_INVENTORY_ITEMS:
        item, _ = create_inventory_item(
            conn,
            shop_id=shop_id,
            product_name=spec["product_name"],
            brand=spec["brand"],
            variant=spec["variant"],
            package_size=spec["package_size"],
            base_unit=spec["base_unit"],
            purchase_unit=spec["purchase_unit"],
            conversion_factor=spec["conversion_factor"],
            initial_quantity=spec["initial_quantity"],
            low_stock_threshold=spec["low_stock_threshold"],
            aliases=spec["aliases"],
            original_transcript=f"We sell {spec['brand']} {spec['product_name']}, {spec['variant']} {spec['base_unit']}.",
            client_request_id=f"seed-{shop_id}-inv-{spec['key']}",
            source="voice",
        )
        created_count += 1
        for m_idx, (m_type, qty, unit, note) in enumerate(spec["movements"]):
            record_stock_movement(
                conn,
                shop_id=shop_id,
                item_id=int(item["id"]),
                movement_type=m_type,
                quantity=qty,
                unit=unit,
                source="voice",
                note=note,
                client_request_id=f"seed-{shop_id}-mov-{spec['key']}-{m_idx}",
            )
    return created_count


def seed_demo_data(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    reset: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Populate `shop_id` with sample customers, entries, promises, lost sales, deliveries, and inventory."""
    existing_customers = int(
        conn.execute(
            "SELECT COUNT(*) AS cnt FROM customers WHERE shop_id = ?", (shop_id,)
        ).fetchone()["cnt"]
    )
    existing_entries = int(
        conn.execute(
            "SELECT COUNT(*) AS cnt FROM entries WHERE shop_id = ?", (shop_id,)
        ).fetchone()["cnt"]
    )

    if existing_customers > 0 and not reset:
        existing_inv = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM inventory_items WHERE shop_id = ?", (shop_id,)
            ).fetchone()["cnt"]
        )
        if existing_inv == 0:
            _seed_demo_inventory(conn, shop_id=shop_id)
        return {
            "seeded": False,
            "customers": existing_customers,
            "entries": existing_entries,
        }

    base_now = now_utc or datetime.now(UTC)
    conn.execute(
        "INSERT OR IGNORE INTO shops (id, name, created_at) VALUES (?, ?, ?)",
        (shop_id, f"Shop {shop_id}", base_now.strftime("%Y-%m-%dT%H:%M:%SZ")),
    )

    if reset:
        conn.execute("DELETE FROM stock_movements WHERE shop_id = ?", (shop_id,))
        conn.execute("DELETE FROM stock_balances WHERE shop_id = ?", (shop_id,))
        conn.execute("DELETE FROM inventory_items WHERE shop_id = ?", (shop_id,))
        conn.execute(
            "DELETE FROM commitment_events WHERE commitment_id IN "
            "(SELECT id FROM commitments WHERE shop_id = ?)",
            (shop_id,),
        )
        conn.execute("DELETE FROM commitments WHERE shop_id = ?", (shop_id,))
        conn.execute(
            "DELETE FROM delivery_items WHERE delivery_id IN "
            "(SELECT id FROM deliveries WHERE shop_id = ?)",
            (shop_id,),
        )
        conn.execute("DELETE FROM deliveries WHERE shop_id = ?", (shop_id,))
        conn.execute("DELETE FROM missed_demand_events WHERE shop_id = ?", (shop_id,))
        conn.execute("DELETE FROM suppliers WHERE shop_id = ?", (shop_id,))
        conn.execute("DELETE FROM entries WHERE shop_id = ?", (shop_id,))
        conn.execute(
            "DELETE FROM customer_aliases WHERE customer_id IN "
            "(SELECT id FROM customers WHERE shop_id = ?)",
            (shop_id,),
        )
        conn.execute("DELETE FROM customers WHERE shop_id = ?", (shop_id,))

    total_entries = 0

    for idx, spec in enumerate(SAMPLE_CUSTOMERS):
        created_ts = (base_now - timedelta(days=7) + timedelta(minutes=idx)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        cust = create_customer(
            conn, spec["display_name"], shop_id=shop_id, created_at=created_ts
        )
        cid = cust["id"]
        for alias in spec["aliases"]:
            add_alias(conn, cid, alias, shop_id=shop_id)

        for e_idx, (days_ago, etype, amount, lang, spoken) in enumerate(spec["entries"]):
            entry_ts = (
                base_now - timedelta(days=days_ago) + timedelta(minutes=e_idx)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            create_entry(
                conn,
                shop_id=shop_id,
                customer_id=cid,
                customer_name=None,
                entry_type=etype,
                amount=amount,
                language=lang,
                spoken_text=spoken,
                client_request_id=f"seed-{shop_id}-{spec['display_name'].lower()}-{e_idx}",
                created_at=entry_ts,
            )
            total_entries += 1

    yesterday_date = (base_now - timedelta(days=1)).strftime("%Y-%m-%d")
    two_days_ago_ts = (base_now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    today_date = base_now.strftime("%Y-%m-%d")

    create_commitment(
        conn,
        shop_id=shop_id,
        party_name="Mohan Traders",
        party_kind="supplier",
        commitment_type="damaged_replacement",
        description="Replace 2 damaged oil bottles in next delivery",
        item_name="oil bottles",
        quantity=2,
        unit="bottles",
        due_condition="next delivery",
        original_transcript="Mohan Traders promised to replace two damaged oil bottles in the next delivery",
        client_request_id=f"seed-{shop_id}-promise-mohan-1",
        created_at=two_days_ago_ts,
    )
    create_commitment(
        conn,
        shop_id=shop_id,
        party_name="Sri Lakshmi Distributors",
        party_kind="supplier",
        commitment_type="monetary_adjustment",
        description="Adjust ₹300 in next invoice",
        amount=300,
        due_condition="next invoice",
        original_transcript="Sri Lakshmi Distributors promised to adjust 300 rupees in the next invoice",
        client_request_id=f"seed-{shop_id}-promise-lakshmi-1",
        created_at=two_days_ago_ts,
    )
    create_commitment(
        conn,
        shop_id=shop_id,
        party_name="Ramesh",
        party_kind="customer",
        commitment_type="customer_repayment",
        description="Repay ₹500 pending balance",
        amount=500,
        due_date=yesterday_date,
        original_transcript="Ramesh promised to pay 500 rupees by yesterday",
        client_request_id=f"seed-{shop_id}-promise-ramesh-1",
        created_at=two_days_ago_ts,
    )

    create_missed_demand_event(
        conn,
        shop_id=shop_id,
        product_name="Aavin butter",
        customer_count=3,
        requested_quantity=3,
        unit="packets",
        reason="out_of_stock",
        original_transcript="Three customers asked for Aavin butter today, but I didn't have any",
        client_request_id=f"seed-{shop_id}-lost-aavin-1",
        occurred_at=(base_now - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    create_missed_demand_event(
        conn,
        shop_id=shop_id,
        product_name="Ponni rice",
        customer_count=5,
        requested_quantity=10,
        unit="kg",
        reason="not_stocked",
        original_transcript="Five customers asked for Ponni rice this week, we don't stock it",
        client_request_id=f"seed-{shop_id}-lost-ponni-1",
        occurred_at=(base_now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    create_missed_demand_event(
        conn,
        shop_id=shop_id,
        product_name="Brown bread",
        customer_count=2,
        requested_quantity=2,
        unit="loaves",
        reason="out_of_stock",
        original_transcript="Two customers asked for brown bread",
        client_request_id=f"seed-{shop_id}-lost-bread-1",
        occurred_at=(base_now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    create_delivery_audit(
        conn,
        shop_id=shop_id,
        supplier_name="Mohan Traders",
        delivery_reference="INV-408",
        delivery_date=today_date,
        items=[
            {
                "product_name": "Oil cartons",
                "expected_quantity": 10,
                "received_quantity": 8,
                "damaged_quantity": 0,
                "unit": "cartons",
            },
            {
                "product_name": "Sugar bags",
                "expected_quantity": 5,
                "received_quantity": 5,
                "damaged_quantity": 1,
                "unit": "bags",
            },
        ],
        original_transcript="Ten oil cartons were billed, only eight arrived. Five sugar bags arrived, one is damaged.",
        client_request_id=f"seed-{shop_id}-delivery-mohan-1",
        created_at=base_now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    inv_count = _seed_demo_inventory(conn, shop_id=shop_id)

    return {
        "seeded": True,
        "customers": len(SAMPLE_CUSTOMERS),
        "entries": total_entries,
        "promises": 3,
        "lost_sales": 3,
        "deliveries": 1,
        "inventory_items": inv_count,
    }
