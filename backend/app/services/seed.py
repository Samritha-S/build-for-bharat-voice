"""Demo sample khata seeder (R11).

Creates 5 customers (Ramesh, Sunita, Karthik, Abdul, Meena) with aliases in
Latin, Devanagari, and Tamil and 2 to 4 entries each across the last 7 days.
"""

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.customers import add_alias, create_customer
from app.services.ledger import create_entry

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


def seed_demo_data(
    conn: sqlite3.Connection,
    *,
    reset: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Populate the database with sample customers and entries.

    Does nothing if customers already exist and `reset` is False.
    """
    existing_customers = int(
        conn.execute("SELECT COUNT(*) AS cnt FROM customers").fetchone()["cnt"]
    )
    existing_entries = int(
        conn.execute("SELECT COUNT(*) AS cnt FROM entries").fetchone()["cnt"]
    )

    if existing_customers > 0 and not reset:
        return {
            "seeded": False,
            "customers": existing_customers,
            "entries": existing_entries,
        }

    if reset:
        conn.execute("DELETE FROM entries")
        conn.execute("DELETE FROM customer_aliases")
        conn.execute("DELETE FROM customers")

    base_now = now_utc or datetime.now(UTC)
    total_entries = 0

    for idx, spec in enumerate(SAMPLE_CUSTOMERS):
        created_ts = (base_now - timedelta(days=7) + timedelta(minutes=idx)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        cust = create_customer(conn, spec["display_name"], created_at=created_ts)
        cid = cust["id"]
        for alias in spec["aliases"]:
            add_alias(conn, cid, alias)

        for e_idx, (days_ago, etype, amount, lang, spoken) in enumerate(spec["entries"]):
            entry_ts = (
                base_now - timedelta(days=days_ago) + timedelta(minutes=e_idx)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            create_entry(
                conn,
                customer_id=cid,
                customer_name=None,
                entry_type=etype,
                amount=amount,
                language=lang,
                spoken_text=spoken,
                client_request_id=f"seed-{spec['display_name'].lower()}-{e_idx}",
                created_at=entry_ts,
            )
            total_entries += 1

    return {
        "seeded": True,
        "customers": len(SAMPLE_CUSTOMERS),
        "entries": total_entries,
    }
