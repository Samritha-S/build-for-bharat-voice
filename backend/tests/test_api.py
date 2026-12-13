"""Integration tests for Voice Khata FastAPI endpoints and error shapes."""

from pathlib import Path

import pytest
from app.db import init_db
from app.main import create_app
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from app.security import api_rate_limiter, login_rate_limiter

    login_rate_limiter.reset()
    api_rate_limiter.reset()
    db_file = str(tmp_path / "api_khata.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    monkeypatch.setenv("APP_ENV", "development")
    init_db(db_file)
    app = create_app()
    tc = TestClient(app)
    reg = tc.post(
        "/api/auth/register",
        json={
            "shop_name": "Test Kirana",
            "username": "test_owner",
            "password": "TestPassword123",
        },
    )
    assert reg.status_code == 201
    tc.headers["X-CSRF-Token"] = reg.json()["csrf_token"]
    return tc


def test_health(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_seed_and_reset_guard(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    r1 = client.post("/api/demo/seed")
    assert r1.status_code == 200
    assert r1.json()["seeded"] is True
    assert r1.json()["customers"] == 5

    # Calling again without reset is a no-op
    r2 = client.post("/api/demo/seed")
    assert r2.status_code == 200
    assert r2.json()["seeded"] is False

    # Disallow reset when ALLOW_DEMO_RESET=false
    monkeypatch.setenv("ALLOW_DEMO_RESET", "false")
    r_forbidden = client.post("/api/demo/seed?reset=true")
    assert r_forbidden.status_code == 403
    assert r_forbidden.json()["error"]["code"] == "reset_not_allowed"

    # Allow reset when ALLOW_DEMO_RESET=true
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    r_reset = client.post("/api/demo/seed?reset=true")
    assert r_reset.status_code == 200
    assert r_reset.json()["seeded"] is True


def test_entries_lifecycle_idempotency_and_void(client: TestClient) -> None:
    payload = {
        "customer_id": None,
        "customer_name": "Ramesh",
        "type": "credit",
        "amount": 300,
        "language": "hi-IN",
        "spoken_text": "रमेश को 300 रुपये उधार",
        "client_request_id": "req-abc-123",
    }
    r_create = client.post("/api/entries", json=payload)
    assert r_create.status_code == 201
    data = r_create.json()
    assert data["customer"]["display_name"] == "Ramesh"
    assert data["customer"]["balance"] == 300
    entry_id = data["entry"]["id"]
    customer_id = data["customer"]["id"]

    # Repeated client_request_id returns 200 and does not double-add
    r_dup = client.post("/api/entries", json=payload)
    assert r_dup.status_code == 200
    assert r_dup.json()["customer"]["balance"] == 300
    assert r_dup.json()["entry"]["id"] == entry_id

    # Check customer detail endpoint
    r_cust = client.get(f"/api/customers/{customer_id}")
    assert r_cust.status_code == 200
    assert r_cust.json()["balance"] == 300
    assert len(r_cust.json()["entries"]) == 1

    # Void entry
    r_void = client.post(f"/api/entries/{entry_id}/void")
    assert r_void.status_code == 200
    assert r_void.json()["customer"]["balance"] == 0
    assert r_void.json()["entry"]["voided_at"] is not None


def test_voice_interpret_existing_near_queries_and_undo(client: TestClient) -> None:
    client.post("/api/demo/seed")

    # 1. Existing customer match in Devanagari ("रमेश")
    r_add = client.post(
        "/api/voice/interpret",
        json={
            "text": "रमेश को 200 रुपये उधार",
            "alternatives": ["रमेश को दो सौ रुपये उधार"],
            "language": "hi-IN",
            "expecting": "command",
        },
    )
    assert r_add.status_code == 200
    body = r_add.json()
    assert body["intent"] == "ADD_CREDIT"
    assert body["slots"] == {"type": "credit", "amount": 200, "name": "रमेश"}
    assert body["customer"]["status"] == "existing"
    assert body["customer"]["display_name"] == "Ramesh"

    # 2. Near match: Rakesh vs Ramesh -> status == 'near', candidate includes balance
    r_near = client.post(
        "/api/voice/interpret",
        json={
            "text": "Rakesh paid 100",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert r_near.status_code == 200
    near_body = r_near.json()
    assert near_body["intent"] == "ADD_PAYMENT"
    assert near_body["customer"]["status"] == "near"
    ramesh_cand = next(
        (c for c in near_body["customer"]["candidates"] if c["display_name"] == "Ramesh"),
        None,
    )
    assert ramesh_cand is not None
    assert ramesh_cand["balance"] == 450

    # 3. Balance query returns inline result
    r_bal = client.post(
        "/api/voice/interpret",
        json={
            "text": "ரமேஷ் எவ்வளவு பாக்கி",
            "language": "ta-IN",
            "expecting": "command",
        },
    )
    assert r_bal.status_code == 200
    bal_body = r_bal.json()
    assert bal_body["intent"] == "QUERY_BALANCE"
    assert bal_body["result"]["display_name"] == "Ramesh"
    assert bal_body["result"]["balance"] == 450

    # 4. Today's summary query returns inline result
    r_today = client.post(
        "/api/voice/interpret",
        json={
            "text": "आज का कुल",
            "language": "hi-IN",
            "expecting": "command",
        },
    )
    assert r_today.status_code == 200
    assert r_today.json()["intent"] == "QUERY_TODAY"
    assert r_today.json()["result"]["entries"] >= 1

    # 5. Undo returns latest active entry inline
    r_undo = client.post(
        "/api/voice/interpret",
        json={
            "text": "undo last entry",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert r_undo.status_code == 200
    assert r_undo.json()["intent"] == "UNDO"
    assert r_undo.json()["result"]["entry"] is not None


def test_validation_and_not_found_error_shapes(client: TestClient) -> None:
    # Amount out of range -> 400 with {"error": {"code": "invalid_amount", ...}}
    r_amt = client.post(
        "/api/entries",
        json={
            "customer_name": "Ramesh",
            "type": "credit",
            "amount": 0,
            "language": "en-IN",
        },
    )
    assert r_amt.status_code == 400
    assert r_amt.json()["error"]["code"] == "invalid_amount"

    r_amt_high = client.post(
        "/api/entries",
        json={
            "customer_name": "Ramesh",
            "type": "credit",
            "amount": 10_000_001,
            "language": "en-IN",
        },
    )
    assert r_amt_high.status_code == 400
    assert r_amt_high.json()["error"]["code"] == "invalid_amount"

    # Text over 300 chars -> 400 with invalid_text
    r_text = client.post(
        "/api/voice/interpret",
        json={
            "text": "a" * 301,
            "language": "en-IN",
        },
    )
    assert r_text.status_code == 400
    assert r_text.json()["error"]["code"] == "invalid_text"

    # Unknown customer ID -> 404 with customer_not_found
    r_missing_cust = client.get("/api/customers/9999")
    assert r_missing_cust.status_code == 404
    assert r_missing_cust.json()["error"]["code"] == "customer_not_found"

    # Unknown entry ID -> 404 with entry_not_found
    r_missing_entry = client.post("/api/entries/9999/void")
    assert r_missing_entry.status_code == 404
    assert r_missing_entry.json()["error"]["code"] == "entry_not_found"


def test_query_balance_multiple_exact_key_matches_returns_candidates_with_balances(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If two customers in the DB share the same phonetic key, QUERY_BALANCE returns
    both candidates with their current balances in result.candidates.
    """
    from app.db import get_db
    from app.services.customers import create_customer
    from app.services.ledger import create_entry

    with get_db() as conn:
        c1 = create_customer(conn, "Ramesh", shop_id=1)
        c2 = create_customer(conn, "Ramesha", shop_id=1)  # Also phonetic key RMS
        create_entry(
            conn,
            shop_id=1,
            customer_id=c1["id"],
            customer_name="Ramesh",
            entry_type="credit",
            amount=300,
            language="en-IN",
        )
        create_entry(
            conn,
            shop_id=1,
            customer_id=c2["id"],
            customer_name="Ramesha",
            entry_type="credit",
            amount=750,
            language="en-IN",
        )

    resp = client.post(
        "/api/voice/interpret",
        json={
            "text": "how much does Ramesh owe",
            "language": "en-IN",
            "expecting": "command",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "QUERY_BALANCE"
    assert body["customer"]["status"] == "near"
    assert body["result"] is not None
    cands = body["result"]["candidates"]
    assert len(cands) == 2
    assert {c["display_name"]: c["balance"] for c in cands} == {
        "Ramesh": 300,
        "Ramesha": 750,
    }


def test_noisy_multi_token_name_subspan_matching(client: TestClient) -> None:
    """Verify multi-token noisy names match single tokens/pairs in the voice route:
    - 'सुनीता शाहजमल' matches Sunita, sets slot name to 'सुनीता', lowers confidence by 0.1
    - 'Ramesh bhai please' matches Ramesh
    - 'random words here' stays new
    - two-customer ambiguity stays near
    """
    from app.db import get_db
    from app.routes.voice import resolve_spoken_customer

    client.post("/api/demo/seed")

    # Baseline confidence for clean "सुनीता 100 जमा"
    r_clean = client.post(
        "/api/voice/interpret",
        json={"text": "सुनीता 100 जमा", "language": "hi-IN"},
    )
    clean_conf = r_clean.json()["confidence"]

    # 1. "सुनीता शाहजमल" matches Sunita with confidence lowered by 0.1
    r_sunita = client.post(
        "/api/voice/interpret",
        json={"text": "सुनीता शाहजमल 100 जमा", "language": "hi-IN"},
    )
    assert r_sunita.status_code == 200
    b_sunita = r_sunita.json()
    assert b_sunita["customer"]["status"] == "existing"
    assert b_sunita["customer"]["display_name"] == "Sunita"
    assert b_sunita["slots"]["name"] == "सुनीता"
    assert b_sunita["confidence"] == round(clean_conf - 0.1, 2)

    # 2. "Ramesh bhai please" matches Ramesh (via route endpoint and direct route helper)
    r_ramesh = client.post(
        "/api/voice/interpret",
        json={"text": "Ramesh bhai please 200 udhaar", "language": "en-IN"},
    )
    assert r_ramesh.status_code == 200
    assert r_ramesh.json()["customer"]["status"] == "existing"
    assert r_ramesh.json()["customer"]["display_name"] == "Ramesh"
    assert r_ramesh.json()["slots"]["name"] == "Ramesh"

    with get_db() as conn:
        match_direct, resolved_name, lowered_conf = resolve_spoken_customer(
            conn, "Ramesh bhai please", 0.85, shop_id=1
        )
        assert match_direct.status == "existing"
        assert match_direct.display_name == "Ramesh"
        assert resolved_name == "Ramesh"
        assert lowered_conf == 0.75

    # 3. "random words here" stays new
    r_random = client.post(
        "/api/voice/interpret",
        json={"text": "random words here 200 udhaar", "language": "en-IN"},
    )
    assert r_random.status_code == 200
    b_random = r_random.json()
    assert b_random["customer"]["status"] == "new"
    assert b_random["slots"]["name"] == "Random Words Here"
    assert b_random["confidence"] == 0.85

    # 4. Two-customer ambiguity stays near
    r_ambig = client.post(
        "/api/voice/interpret",
        json={"text": "Ramesh Sunita 200 udhaar", "language": "en-IN"},
    )
    assert r_ambig.status_code == 200
    b_ambig = r_ambig.json()
    assert b_ambig["customer"]["status"] == "near"
    cand_names = {c["display_name"] for c in b_ambig["customer"]["candidates"]}
    assert {"Ramesh", "Sunita"}.issubset(cand_names)


def test_add_pending_when_customer_matched_without_amount_or_type(client: TestClient) -> None:
    """When an utterance matches an existing or near customer but has no amount and no type,
    return ADD_PENDING with slots.name set and missing=['type', 'amount'].
    """
    client.post("/api/demo/seed")

    # 1. "सुनीता शाहजमल" (garbled amount/type) matches existing Sunita -> ADD_PENDING
    r_garbled = client.post(
        "/api/voice/interpret",
        json={"text": "सुनीता शाहजमल", "language": "hi-IN"},
    )
    assert r_garbled.status_code == 200
    b_garbled = r_garbled.json()
    assert b_garbled["intent"] == "ADD_PENDING"
    assert b_garbled["slots"] == {"type": None, "amount": None, "name": "सुनीता"}
    assert b_garbled["missing"] == ["type", "amount"]
    assert b_garbled["customer"]["status"] == "existing"
    assert b_garbled["customer"]["display_name"] == "Sunita"

    # 2. Near customer match ("Rakesh") without amount/type -> ADD_PENDING with status="near"
    r_near = client.post(
        "/api/voice/interpret",
        json={"text": "Rakesh", "language": "en-IN"},
    )
    assert r_near.status_code == 200
    b_near = r_near.json()
    assert b_near["intent"] == "ADD_PENDING"
    assert b_near["slots"]["name"] == "Rakesh"
    assert b_near["missing"] == ["type", "amount"]
    assert b_near["customer"]["status"] == "near"

    # 3. Balance query and today query must NOT become ADD_PENDING
    r_bal = client.post(
        "/api/voice/interpret",
        json={"text": "सुनीता बाकी", "language": "hi-IN"},
    )
    assert r_bal.json()["intent"] == "QUERY_BALANCE"

    r_today = client.post(
        "/api/voice/interpret",
        json={"text": "आज का कुल", "language": "hi-IN"},
    )
    assert r_today.json()["intent"] == "QUERY_TODAY"

    # 4. Unrecognised words with no matching customer stay UNKNOWN
    for unknown_text in ("hello there", "शाहजमल"):
        r_unk = client.post(
            "/api/voice/interpret",
            json={"text": unknown_text, "language": "hi-IN"},
        )
        assert r_unk.status_code == 200
        b_unk = r_unk.json()
        assert b_unk["intent"] == "UNKNOWN"
        assert b_unk["slots"]["name"] is None
        assert b_unk["missing"] == []


def test_phase_3c_top_owed_total_owed_and_show_customer(client: TestClient) -> None:
    """Verify QUERY_TOP_OWED, QUERY_TOTAL_OWED, and SHOW_CUSTOMER results in /api/voice/interpret."""
    client.post("/api/demo/seed")

    # 1. QUERY_TOP_OWED returns top 3 customers by balance
    r_top = client.post(
        "/api/voice/interpret",
        json={"text": "who owes the most", "language": "en-IN"},
    )
    assert r_top.status_code == 200
    b_top = r_top.json()
    assert b_top["intent"] == "QUERY_TOP_OWED"
    top_custs = b_top["result"]["customers"]
    assert 1 <= len(top_custs) <= 3
    assert top_custs[0]["display_name"] == "Meena"
    assert top_custs[0]["balance"] == 2100

    # 2. QUERY_TOTAL_OWED returns total_baaki across all customers
    r_tot = client.post(
        "/api/voice/interpret",
        json={"text": "total baaki", "language": "hi-IN"},
    )
    assert r_tot.status_code == 200
    b_tot = r_tot.json()
    assert b_tot["intent"] == "QUERY_TOTAL_OWED"
    assert b_tot["result"]["total_baaki"] == 4600
    assert b_tot["result"]["customers"] == 5

    # 3. SHOW_CUSTOMER returns customer balance and last 3 entries
    r_show = client.post(
        "/api/voice/interpret",
        json={"text": "Show Sunita's khata", "language": "en-IN"},
    )
    assert r_show.status_code == 200
    b_show = r_show.json()
    assert b_show["intent"] == "SHOW_CUSTOMER"
    assert b_show["result"]["display_name"] == "Sunita"
    assert b_show["result"]["balance"] == 1200
    assert len(b_show["result"]["last_entries"]) == 3


WAKE_WORD_CASES: list[tuple[str, str, bool, str, str]] = [
    # (language, text, expected_wake, expected_remaining, expected_intent)
    ("en-IN", "khata", True, "", "UNKNOWN"),
    ("en-IN", "hey khata", True, "", "UNKNOWN"),
    ("en-IN", "ok khata ramesh 200 credit", True, "ramesh 200 credit", "ADD_CREDIT"),
    ("en-IN", "kata ramesh 200 credit", True, "ramesh 200 credit", "ADD_CREDIT"),
    ("en-IN", "katha sunita paid 150", True, "sunita paid 150", "ADD_PAYMENT"),
    ("hi-IN", "कथा रमेश 200 उधार", True, "रमेश 200 उधार", "ADD_CREDIT"),
    ("hi-IN", "खाता रमेश का कितना बाकी है", True, "रमेश का कितना बाकी है", "QUERY_BALANCE"),
    ("hi-IN", "हे काटा सुनीता 100 जमा", True, "सुनीता 100 जमा", "ADD_PAYMENT"),
    ("ta-IN", "காதா", True, "", "UNKNOWN"),
    ("ta-IN", "ஏய் கதா ரமேஷ் 200 கடன்", True, "ரமேஷ் 200 கடன்", "ADD_CREDIT"),
    ("ta-IN", "காட்டா சுனிதா 100 வரவு", True, "சுனிதா 100 வரவு", "ADD_PAYMENT"),
    # Without wake word -> wake False
    ("en-IN", "ramesh 200 credit", False, "", "UNKNOWN"),
    ("hi-IN", "रमेश को 200 उधार", False, "", "UNKNOWN"),
    ("ta-IN", "ரமேஷ் 200 கடன்", False, "", "UNKNOWN"),
    # Wake word in the middle of a sentence -> wake False
    ("en-IN", "show ramesh khata", False, "", "UNKNOWN"),
    ("hi-IN", "रमेश का खाता दिखाओ", False, "", "UNKNOWN"),
]


@pytest.mark.parametrize(
    ("lang", "text", "expected_wake", "expected_remaining", "expected_intent"),
    WAKE_WORD_CASES,
)
def test_shop_mode_wake_word_gate(
    client: TestClient,
    lang: str,
    text: str,
    expected_wake: bool,
    expected_remaining: str,
    expected_intent: str,
) -> None:
    """Verify gate='wake_required' wake-word detection across en, hi, and ta (Item F1)."""
    assert len(WAKE_WORD_CASES) >= 12
    client.post("/api/demo/seed")
    resp = client.post(
        "/api/voice/interpret",
        json={
            "text": text,
            "language": lang,
            "expecting": "command",
            "gate": "wake_required",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["wake"] is expected_wake
    assert body["remaining_text"] == expected_remaining
    assert body["intent"] == expected_intent


def test_multilanguage_interpret_and_detected_language(client: TestClient) -> None:
    """Verify languages_to_try and detected_language on POST /api/voice/interpret (G1)."""
    client.post("/api/demo/seed")

    # 1. Tamil query sent while UI language is en-IN -> detected_language == 'ta-IN'
    r_ta = client.post(
        "/api/voice/interpret",
        json={
            "text": "இன்றைய மொத்தம்",
            "language": "en-IN",
        },
    )
    assert r_ta.status_code == 200
    b_ta = r_ta.json()
    assert b_ta["intent"] == "QUERY_TODAY"
    assert b_ta["detected_language"] == "ta-IN"

    # 2. Hindi undo sent while UI language is ta-IN with custom languages_to_try
    r_hi = client.post(
        "/api/voice/interpret",
        json={
            "text": "पिछली एंट्री हटाओ",
            "language": "ta-IN",
            "languages_to_try": ["ta-IN", "hi-IN"],
        },
    )
    assert r_hi.status_code == 200
    b_hi = r_hi.json()
    assert b_hi["intent"] == "UNDO"
    assert b_hi["detected_language"] == "hi-IN"

    # 3. Current language >= 0.6 keeps detected_language == current language
    r_en = client.post(
        "/api/voice/interpret",
        json={
            "text": "how much does Ramesh iwe",
            "language": "en-IN",
        },
    )
    assert r_en.status_code == 200
    b_en = r_en.json()
    assert b_en["intent"] == "QUERY_BALANCE"
    assert b_en["detected_language"] == "en-IN"
    assert b_en["result"]["display_name"] == "Ramesh"

