"""Run the full /api/voice/interpret path (parser + seeded customer matching) on 25 test sentences."""

import os
import sys
import tempfile
from pathlib import Path

# Allow running directly from repo root without manually setting PYTHONPATH
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db import get_db, init_db
from app.routes.voice import interpret_voice
from app.schemas import VoiceInterpretRequest
from app.services.seed import seed_demo_data

# (sentence, language, expecting, expected_intent, expected_customer, expected_amount)
SENTENCES: list[tuple[str, str, str, str, str | None, int | None]] = [
    ("Karrtik 600 rubay kadan", "en-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("Karthik 600 rupai kadan", "en-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("Ramesh 200 ruba kadan", "en-IN", "command", "ADD_CREDIT", "Ramesh", 200),
    ("sunita 500 rubaya kadan", "en-IN", "command", "ADD_CREDIT", "Sunita", 500),
    ("Ramesh 100 kuduthar", "en-IN", "command", "ADD_PAYMENT", "Ramesh", 100),
    ("Ramesh evlo baaki", "en-IN", "command", "QUERY_BALANCE", "Ramesh", None),
    ("indru motham", "en-IN", "command", "QUERY_TODAY", None, None),
    ("கார்த்திக் 600 ரூபாய் கடன்", "ta-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("கார்த்திக்குக்கு அறுநூறு ரூபாய் கடன்", "ta-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("கார்த்திக் அறுநூறு ரூபா கடன்", "ta-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("கார்த்திக் 600 ரூவா கடன்", "ta-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("கார்த்திக் ஆறு நூறு ரூபாய் கடன்", "ta-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("கார்த்திக் 600 ரூபாய் கடனா போடு", "ta-IN", "command", "ADD_CREDIT", "Karthik", 600),
    ("ரமேஷ் 100 ரூபாய் குடுத்தாங்க", "ta-IN", "command", "ADD_PAYMENT", "Ramesh", 100),
    ("ரமேஷ் எவ்வளவு பாக்கி", "ta-IN", "command", "QUERY_BALANCE", "Ramesh", None),
    ("ரமேஷ் எவ்ளோ பாக்கி", "ta-IN", "command", "QUERY_BALANCE", "Ramesh", None),
    ("ரமேஷுக்கு எவ்வளவு கடன்", "ta-IN", "command", "QUERY_BALANCE", "Ramesh", None),
    ("சுனிதா 1500 ரூபாய் கடன்", "ta-IN", "command", "ADD_CREDIT", "Sunita", 1500),
    ("சுனிதா ஆயிரத்து ஐநூறு ரூபாய் கடன்", "ta-IN", "command", "ADD_CREDIT", "Sunita", 1500),
    ("இன்றைய மொத்தம்", "ta-IN", "command", "QUERY_TODAY", None, None),
    ("இன்று மொத்தம் எவ்வளவு", "ta-IN", "command", "QUERY_TODAY", None, None),
    ("இன்னைக்கு மொத்தம்", "ta-IN", "command", "QUERY_TODAY", None, None),
    ("மொத்த பாக்கி", "ta-IN", "command", "QUERY_TOTAL_OWED", None, None),
    ("ஆமாம்", "ta-IN", "confirm", "YES", None, None),
    ("இல்லை 300", "ta-IN", "confirm", "CORRECT", None, 300),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_file = str(Path(tmp_dir) / "try_sentences.db")
        os.environ["DB_PATH"] = db_file
        init_db(db_file)
        with get_db(db_file) as conn:
            seed_demo_data(conn, reset=True)

        header = (
            f"{'Sentence':<40} | {'Lang':<5} | {'Intent':<16} | "
            f"{'Name':<20} | {'Matched':<10} | {'Amount':<6} | {'Status':<8} | {'Check':<5}"
        )
        print(header)
        print("-" * len(header))

        failures = 0
        for sentence, lang, expecting, exp_intent, exp_cust, exp_amt in SENTENCES:
            res = interpret_voice(
                VoiceInterpretRequest(
                    text=sentence,
                    language=lang,  # type: ignore[arg-type]
                    expecting=expecting,  # type: ignore[arg-type]
                )
            )
            name_out = res.slots.name or "-"
            matched_out = (
                res.customer.display_name
                if res.customer.status == "existing" and res.customer.display_name
                else "-"
            )
            amt_out = str(res.slots.amount) if res.slots.amount is not None else "-"
            status_out = res.customer.status
            label = sentence if expecting == "command" else f"{sentence} ({expecting})"

            expected_status = "existing" if exp_cust is not None else "none"
            ok = (
                res.intent == exp_intent
                and (matched_out if exp_cust is not None else None) == exp_cust
                and res.slots.amount == exp_amt
                and status_out == expected_status
                and res.missing == []
            )
            if not ok:
                failures += 1

            print(
                f"{label:<40} | {lang:<5} | {res.intent:<16} | "
                f"{name_out:<20} | {matched_out:<10} | {amt_out:<6} | "
                f"{status_out:<8} | {'PASS' if ok else 'FAIL':<5}"
            )

        print("-" * len(header))
        print(f"Passed: {len(SENTENCES) - failures}/{len(SENTENCES)}")
        return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
