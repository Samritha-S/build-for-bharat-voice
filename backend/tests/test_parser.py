"""Table-driven tests for the rule-based voice parser (45+ cases)."""

import pytest
from app.nlu.parser import (
    parse_utterance,
    parse_utterance_multilang,
    split_glued_tokens,
)

# Columns: (language, text, expecting, expected_intent, expected_name, expected_amount, expected_missing)
PARSER_CASES: list[tuple[str, str, str, str, str | None, int | None, list[str]]] = [
    # --- English (en-IN) ---
    ("en-IN", "add 200 credit for Ramesh", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "Ramesh owes 500 rupees", "command", "ADD_CREDIT", "Ramesh", 500, []),
    ("en-IN", "Ramesh paid 100", "command", "ADD_PAYMENT", "Ramesh", 100, []),
    ("en-IN", "received 250 from Sunita", "command", "ADD_PAYMENT", "Sunita", 250, []),
    ("en-IN", "two hundred credit Ramesh", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "one thousand five hundred credit Meena", "command", "ADD_CREDIT", "Meena", 1500, []),
    ("en-IN", "200 udhaar Ramesh", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "I gave Ramesh 100", "command", "ADD_CREDIT", "Ramesh", 100, []),
    ("en-IN", "Ramesh gave 100", "command", "ADD_PAYMENT", "Ramesh", 100, []),
    ("en-IN", "add ₹1,500 credit Karthik", "command", "ADD_CREDIT", "Karthik", 1500, []),
    ("en-IN", "one fifty credit Abdul", "command", "ADD_CREDIT", "Abdul", 150, []),
    ("en-IN", "how much does Ramesh owe", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "Sunita balance", "command", "QUERY_BALANCE", "Sunita", None, []),
    ("en-IN", "today's total", "command", "QUERY_TODAY", None, None, []),
    ("en-IN", "undo last entry", "command", "UNDO", None, None, []),
    ("en-IN", "Ramesh 200", "command", "ADD_CREDIT", "Ramesh", 200, ["type"]),
    ("en-IN", "add credit for Ramesh", "command", "ADD_CREDIT", "Ramesh", None, ["amount"]),
    ("en-IN", "add 200 credit", "command", "ADD_CREDIT", None, 200, ["name"]),
    ("en-IN", "yes", "confirm", "YES", None, None, []),
    ("en-IN", "no", "confirm", "NO", None, None, []),
    ("en-IN", "hello there", "command", "UNKNOWN", None, None, []),

    # --- Hindi (hi-IN, Devanagari & Romanized) ---
    ("hi-IN", "रमेश को 200 रुपये उधार", "command", "ADD_CREDIT", "रमेश", 200, []),
    ("hi-IN", "रमेश को दो सौ रुपये उधार", "command", "ADD_CREDIT", "रमेश", 200, []),
    ("hi-IN", "ढाई हज़ार उधार अब्दुल को", "command", "ADD_CREDIT", "अब्दुल", 2500, []),
    ("hi-IN", "रमेश ने 100 दिए", "command", "ADD_PAYMENT", "रमेश", 100, []),
    ("hi-IN", "रमेश को 100 दिए", "command", "ADD_CREDIT", "रमेश", 100, []),
    ("hi-IN", "सुनीता ने डेढ़ सौ रुपये दिए", "command", "ADD_PAYMENT", "सुनीता", 150, []),
    ("hi-IN", "कार्तिक को २०० रुपये उधार", "command", "ADD_CREDIT", "कार्तिक", 200, []),
    ("hi-IN", "मीना ने पाँच सौ जमा किए", "command", "ADD_PAYMENT", "मीना", 500, []),
    ("hi-IN", "रमेश का कितना बाकी है", "command", "QUERY_BALANCE", "रमेश", None, []),
    ("hi-IN", "सुनीता बाकी", "command", "QUERY_BALANCE", "सुनीता", None, []),
    ("hi-IN", "आज का कुल", "command", "QUERY_TODAY", None, None, []),
    ("hi-IN", "पिछली एंट्री हटाओ", "command", "UNDO", None, None, []),
    ("hi-IN", "Ramesh ko 200 rupaye udhaar", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("hi-IN", "Ramesh ne sau rupaye diye", "command", "ADD_PAYMENT", "Ramesh", 100, []),
    ("hi-IN", "Ramesh ji ko 300 udhaar", "command", "ADD_CREDIT", "Ramesh", 300, []),
    ("hi-IN", "हाँ", "confirm", "YES", None, None, []),
    ("hi-IN", "जी", "confirm", "YES", None, None, []),
    ("hi-IN", "नहीं", "confirm", "NO", None, None, []),

    # --- Tamil (ta-IN) ---
    ("ta-IN", "ரமேஷ்க்கு 200 ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "ரமேஷுக்கு 200 ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "இருநூறு ரூபாய் கடன் சுனிதா", "command", "ADD_CREDIT", "சுனிதா", 200, []),
    ("ta-IN", "ரமேஷ் 100 ரூபாய் கொடுத்தார்", "command", "ADD_PAYMENT", "ரமேஷ்", 100, []),
    ("ta-IN", "நான் ரமேஷுக்கு 100 கொடுத்தேன்", "command", "ADD_CREDIT", "ரமேஷ்", 100, []),
    ("ta-IN", "கார்த்திக் ௨௦௦ ரூபாய் வரவு", "command", "ADD_PAYMENT", "கார்த்திக்", 200, []),
    ("ta-IN", "ரமேஷ் எவ்வளவு பாக்கி", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "இன்றைய மொத்தம்", "command", "QUERY_TODAY", None, None, []),
    ("ta-IN", "கடைசி பதிவை நீக்கு", "command", "UNDO", None, None, []),
    ("ta-IN", "ஆம்", "confirm", "YES", None, None, []),
    ("ta-IN", "இல்லை", "confirm", "NO", None, None, []),

    # --- Spoken type-word variants & fuzzy matches (Bug 1, 14 rows across en/hi/ta) ---
    ("en-IN", "Ramesh 200 udhar", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "Ramesh ko 200 udhari", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "Sunita 300 udhaari", "command", "ADD_CREDIT", "Sunita", 300, []),
    ("en-IN", "Ramesh 150 jamai", "command", "ADD_PAYMENT", "Ramesh", 150, []),
    ("en-IN", "Ramesh ne 150 jamayi", "command", "ADD_PAYMENT", "Ramesh", 150, []),
    ("en-IN", "Abdul 400 jamaa", "command", "ADD_PAYMENT", "Abdul", 400, []),
    ("en-IN", "Meena 250 credt", "command", "ADD_CREDIT", "Meena", 250, []),
    ("en-IN", "Karthik 300 recived", "command", "ADD_PAYMENT", "Karthik", 300, []),
    ("hi-IN", "रमेश 200 उधर", "command", "ADD_CREDIT", "रमेश", 200, []),
    ("hi-IN", "रमेश को 200 उधर", "command", "ADD_CREDIT", "रमेश", 200, []),
    ("hi-IN", "सुनीता 150 जमाई", "command", "ADD_PAYMENT", "सुनीता", 150, []),
    ("hi-IN", "सुनीता ने 150 जमाई", "command", "ADD_PAYMENT", "सुनीता", 150, []),
    ("ta-IN", "ரமேஷ் 200 கடனா", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "சுனிதா 300 கடன", "command", "ADD_CREDIT", "சுனிதா", 300, []),

    # --- Phase 3C voice-first addendum rows (28 new rows across en, hi, ta) ---
    # Corrections at confirm step (R18)
    ("en-IN", "no, 300", "confirm", "CORRECT", None, 300, []),
    ("en-IN", "no, Rakesh", "confirm", "CORRECT", "Rakesh", None, []),
    ("en-IN", "change amount to 300", "confirm", "CORRECT", None, 300, []),
    ("en-IN", "credit nahi, payment", "confirm", "CORRECT", None, None, []),
    ("hi-IN", "nahi 300", "confirm", "CORRECT", None, 300, []),
    ("hi-IN", "nahi Rakesh", "confirm", "CORRECT", "Rakesh", None, []),
    ("hi-IN", "naam Rakesh", "confirm", "CORRECT", "Rakesh", None, []),
    ("hi-IN", "उधार नहीं पेमेंट", "confirm", "CORRECT", None, None, []),
    ("ta-IN", "இல்லை 300", "confirm", "CORRECT", None, 300, []),
    ("ta-IN", "பெயர் ரமேஷ் மாற்று", "confirm", "CORRECT", "ரமேஷ்", None, []),

    # Choose between customers (R19)
    ("en-IN", "two", "choose", "CHOOSE", None, 2, []),
    ("en-IN", "first", "choose", "CHOOSE", None, None, []),
    ("hi-IN", "doosra", "choose", "CHOOSE", None, None, []),
    ("ta-IN", "இரண்டாவது", "choose", "CHOOSE", None, None, []),

    # Large amount confirm (R20)
    ("en-IN", "confirm", "large_confirm", "CONFIRM_LARGE", None, None, []),
    ("hi-IN", "pakka", "large_confirm", "CONFIRM_LARGE", None, None, []),
    ("hi-IN", "पक्का", "large_confirm", "CONFIRM_LARGE", None, None, []),
    ("ta-IN", "உறுதி", "large_confirm", "CONFIRM_LARGE", None, None, []),

    # Navigation and extra queries (R21)
    ("en-IN", "Show Ramesh's khata", "command", "SHOW_CUSTOMER", "Ramesh", None, []),
    ("hi-IN", "Ramesh ka khata dikhao", "command", "SHOW_CUSTOMER", "Ramesh", None, []),
    ("ta-IN", "ரமேஷ் கணக்கு காட்டு", "command", "SHOW_CUSTOMER", "ரமேஷ்", None, []),
    ("en-IN", "who owes the most", "command", "QUERY_TOP_OWED", None, None, []),
    ("hi-IN", "sabse zyada baaki kiska", "command", "QUERY_TOP_OWED", None, None, []),
    ("ta-IN", "யாருக்கு அதிக பாக்கி", "command", "QUERY_TOP_OWED", None, None, []),
    ("en-IN", "total baaki", "command", "QUERY_TOTAL_OWED", None, None, []),
    ("en-IN", "total owed", "command", "QUERY_TOTAL_OWED", None, None, []),
    ("ta-IN", "மொத்த பாக்கி", "command", "QUERY_TOTAL_OWED", None, None, []),
    ("en-IN", "back", "command", "BACK", None, None, []),
    ("hi-IN", "wapas", "command", "BACK", None, None, []),
    ("ta-IN", "பின்னால்", "command", "BACK", None, None, []),

    # Language switch & session stop (R16.3, R22)
    ("en-IN", "Tamil", "command", "SWITCH_LANGUAGE", None, None, []),
    ("hi-IN", "हिन्दी", "command", "SWITCH_LANGUAGE", None, None, []),
    ("ta-IN", "English", "confirm", "SWITCH_LANGUAGE", None, None, []),
    ("en-IN", "stop", "command", "STOP", None, None, []),
    ("hi-IN", "bas", "confirm", "STOP", None, None, []),
    ("ta-IN", "போதும்", "command", "STOP", None, None, []),

    # --- Native-script English words & confirm-mode corrections (Item D, 28 rows) ---
    ("hi-IN", "नहीं 300", "confirm", "CORRECT", None, 300, []),
    ("hi-IN", "नही 300", "confirm", "CORRECT", None, 300, []),
    ("hi-IN", "नहि 300", "confirm", "CORRECT", None, 300, []),
    ("hi-IN", "नो 300", "confirm", "CORRECT", None, 300, []),
    ("hi-IN", "nhi 300", "confirm", "CORRECT", None, 300, []),
    ("hi-IN", "नहीं राकेश", "confirm", "CORRECT", "राकेश", None, []),
    ("hi-IN", "नो राकेश", "confirm", "CORRECT", "राकेश", None, []),
    ("ta-IN", "இல்லை ரமேஷ்", "confirm", "CORRECT", "ரமேஷ்", None, []),
    ("ta-IN", "வேண்டாம் 250", "confirm", "CORRECT", None, 250, []),
    ("ta-IN", "வேண்டாம் சுனிதா", "confirm", "CORRECT", "சுனிதா", None, []),
    ("hi-IN", "क्रेडिट रमेश 200", "command", "ADD_CREDIT", "रमेश", 200, []),
    ("hi-IN", "रमेश 100 पेड", "command", "ADD_PAYMENT", "रमेश", 100, []),
    ("hi-IN", "सुनीता 150 रिसीव्ड", "command", "ADD_PAYMENT", "सुनीता", 150, []),
    ("hi-IN", "रमेश बैलेंस", "command", "QUERY_BALANCE", "रमेश", None, []),
    ("hi-IN", "आज का टोटल", "command", "QUERY_TODAY", None, None, []),
    ("hi-IN", "अनडू", "command", "UNDO", None, None, []),
    ("hi-IN", "यस", "confirm", "YES", None, None, []),
    ("hi-IN", "कन्फर्म", "large_confirm", "CONFIRM_LARGE", None, None, []),
    ("hi-IN", "शो रमेश खाता", "command", "SHOW_CUSTOMER", "रमेश", None, []),
    ("hi-IN", "इंग्लिश", "command", "SWITCH_LANGUAGE", None, None, []),
    ("ta-IN", "கிரெடிட் ரமேஷ் 200", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "ரமேஷ் 100 பெய்ட்", "command", "ADD_PAYMENT", "ரமேஷ்", 100, []),
    ("ta-IN", "சுனிதா 150 பேமெண்ட்", "command", "ADD_PAYMENT", "சுனிதா", 150, []),
    ("ta-IN", "ரமேஷ் பேலன்ஸ்", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "இன்று டோட்டல்", "command", "QUERY_TODAY", None, None, []),
    ("ta-IN", "அன்டூ", "command", "UNDO", None, None, []),
    ("ta-IN", "எஸ்", "confirm", "YES", None, None, []),
    ("ta-IN", "கன்ஃபர்ம்", "large_confirm", "CONFIRM_LARGE", None, None, []),
    ("en-IN", "stop", "confirm", "STOP", None, None, []),
    ("hi-IN", "स्टॉप", "command", "STOP", None, None, []),
    ("ta-IN", "ஸ்டாப்", "command", "STOP", None, None, []),

    # --- G1: Romanised Hindi & Tamil in English mode (22 rows) ---
    ("en-IN", "Ramesh ne 100 diye", "command", "ADD_PAYMENT", "Ramesh", 100, []),
    ("en-IN", "Sunita ne 200 diya", "command", "ADD_PAYMENT", "Sunita", 200, []),
    ("en-IN", "Ramesh ko 200 udhaar", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "Karthik ko 150 udhar", "command", "ADD_CREDIT", "Karthik", 150, []),
    ("en-IN", "Ramesh ku 200 kadan", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "Meena kku 300 kadan", "command", "ADD_CREDIT", "Meena", 300, []),
    ("en-IN", "Abdul 250 jama", "command", "ADD_PAYMENT", "Abdul", 250, []),
    ("en-IN", "Sunita 100 varavu", "command", "ADD_PAYMENT", "Sunita", 100, []),
    ("en-IN", "Ramesh baaki", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "Sunita paaki", "command", "QUERY_BALANCE", "Sunita", None, []),
    ("en-IN", "Ramesh ka kitna baaki hai", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "aaj ka total", "command", "QUERY_TODAY", None, None, []),
    ("en-IN", "aaj kul", "command", "QUERY_TODAY", None, None, []),
    ("en-IN", "indru motham", "command", "QUERY_TODAY", None, None, []),
    ("en-IN", "sari", "confirm", "YES", None, None, []),
    ("en-IN", "aam", "confirm", "YES", None, None, []),
    ("en-IN", "haan", "confirm", "YES", None, None, []),
    ("en-IN", "illai", "confirm", "NO", None, None, []),
    ("en-IN", "nahi", "confirm", "NO", None, None, []),
    ("en-IN", "vendaam", "confirm", "NO", None, None, []),
    ("en-IN", "hatao", "command", "UNDO", None, None, []),
    ("en-IN", "neekku", "command", "UNDO", None, None, []),

    # --- Owe mishearings & structural QUERY_BALANCE rule (17 rows) ---
    ("en-IN", "how much does Ramesh iwe", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much does Ramesh oh", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much does Ramesh", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "what does Ramesh owe", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "Ramesh owe", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much Ramesh ow", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much does Ramesh o", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much does Ramesh oe", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much does Ramesh i owe", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "how much does Ramesh owl", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "Ramesh kitna", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("hi-IN", "रमेश कितना", "command", "QUERY_BALANCE", "रमेश", None, []),
    ("hi-IN", "सुनीता कितनी", "command", "QUERY_BALANCE", "सुनीता", None, []),
    ("ta-IN", "ரமேஷ் எவ்வளவு", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "Ramesh evvalavu", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "Ramesh owes 500", "command", "ADD_CREDIT", "Ramesh", 500, []),
    ("en-IN", "how much is 500 for Ramesh", "command", "ADD_CREDIT", "Ramesh", 500, ["type"]),
]


@pytest.mark.parametrize(
    ("lang", "text", "expecting", "intent", "name", "amount", "missing"),
    PARSER_CASES,
)
def test_parser_table(
    lang: str,
    text: str,
    expecting: str,
    intent: str,
    name: str | None,
    amount: int | None,
    missing: list[str],
) -> None:
    assert len(PARSER_CASES) >= 45
    res = parse_utterance(text, language=lang, expecting=expecting)
    assert res.intent == intent
    assert res.slots.get("name") == name
    assert res.slots.get("amount") == amount
    assert res.missing == missing


def test_alternatives_pick_highest_confidence() -> None:
    res = parse_utterance(
        text="hello",
        alternatives=["रमेश को 200 रुपये उधार"],
        language="hi-IN",
    )
    assert res.intent == "ADD_CREDIT"
    assert res.slots["name"] == "रमेश"
    assert res.slots["amount"] == 200


def test_slot_filling_merges_pending() -> None:
    res = parse_utterance(
        text="200",
        language="en-IN",
        expecting="slot",
        pending={"type": "credit", "amount": None, "name": "Ramesh"},
    )
    assert res.intent == "FILL_SLOT"
    assert res.slots == {"type": "credit", "amount": 200, "name": "Ramesh"}


def test_udhar_mishearing_requires_name_and_amount_and_lowers_confidence() -> None:
    normal = parse_utterance("रमेश 200 उधार", language="hi-IN")
    misheard = parse_utterance("रमेश 200 उधर", language="hi-IN")
    assert misheard.intent == "ADD_CREDIT"
    assert misheard.slots == {"type": "credit", "amount": 200, "name": "रमेश"}
    assert misheard.confidence < normal.confidence

    # Without both name and amount, "उधर" must not trigger ADD_CREDIT
    no_amount = parse_utterance("रमेश उधर", language="hi-IN")
    assert no_amount.intent == "UNKNOWN"
    no_name = parse_utterance("200 उधर", language="hi-IN")
    assert no_name.intent == "UNKNOWN"


def test_fuzzy_type_word_requires_amount() -> None:
    with_amount = parse_utterance("Ramesh 200 credt", language="en-IN")
    assert with_amount.intent == "ADD_CREDIT"
    assert with_amount.slots["name"] == "Ramesh"

    # Without an amount, fuzzy type matching must not misfire
    without_amount = parse_utterance("Ramesh credt", language="en-IN")
    assert without_amount.intent == "UNKNOWN"


def test_split_glued_tokens_and_leave_nonsense_unsplit() -> None:
    # "सौजमा" (5 chars) ends with known type word "जमा" (3 chars) -> split into ["सौ", "जमा"]
    assert split_glued_tokens(["सौजमा"], "hi-IN") == ["सौ", "जमा"]
    res_sau_jama = parse_utterance("सुनीता सौजमा", language="hi-IN")
    assert res_sau_jama.intent == "ADD_PAYMENT"
    assert res_sau_jama.slots == {"type": "payment", "amount": 100, "name": "सुनीता"}

    # "पाँचसौ" starts with known number word "पाँच" -> split into ["पाँच", "सौ"]
    res_paanch_sau = parse_utterance("रमेश पाँचसौ उधार", language="hi-IN")
    assert res_paanch_sau.intent == "ADD_CREDIT"
    assert res_paanch_sau.slots == {"type": "credit", "amount": 500, "name": "रमेश"}

    # Arbitrary nonsense "शाहजमल" must NOT be split
    assert split_glued_tokens(["शाहजमल"], "hi-IN") == ["शाहजमल"]
    res_nonsense = parse_utterance("शाहजमल", language="hi-IN")
    assert res_nonsense.intent == "UNKNOWN"


def test_slot_type_number_shortcuts_and_choose_index() -> None:
    pending = {"type": None, "amount": 200, "name": "Ramesh"}

    for word in ("one", "ek", "ஒன்று", "pehla", "first"):
        res_c = parse_utterance(word, language="en-IN", expecting="slot_type", pending=pending)
        assert res_c.intent == "FILL_SLOT"
        assert res_c.slots["type"] == "credit"
        assert res_c.slots["amount"] == 200

    for word in ("two", "do", "இரண்டு", "doosra", "second", "payment"):
        res_p = parse_utterance(word, language="en-IN", expecting="slot_type", pending=pending)
        assert res_p.intent == "FILL_SLOT"
        assert res_p.slots["type"] == "payment"
        assert res_p.slots["amount"] == 200

    res_choose = parse_utterance("இரண்டாவது", language="ta-IN", expecting="choose")
    assert res_choose.intent == "CHOOSE"
    assert res_choose.slots["index"] == 2

    res_lang = parse_utterance("தமிழ்", language="en-IN", expecting="command")
    assert res_lang.intent == "SWITCH_LANGUAGE"
    assert res_lang.slots["language"] == "ta-IN"

    res_corr = parse_utterance("credit nahi, payment", language="en-IN", expecting="confirm")
    assert res_corr.intent == "CORRECT"
    assert res_corr.slots["type"] == "payment"


def test_multilang_fallback_and_current_language_tiebreak() -> None:
    """Verify G1 multi-language parsing:
    - Current language wins immediately when confidence >= 0.6 (and wins ties).
    - Falls back to other languages when current language returns UNKNOWN or < 0.6.
    """
    # 1. Current language >= 0.6 wins and sets detected_language to current language
    parsed_en, det_en = parse_utterance_multilang(
        "Ramesh ko 200 udhaar",
        language="en-IN",
    )
    assert parsed_en.intent == "ADD_CREDIT"
    assert parsed_en.confidence >= 0.6
    assert det_en == "en-IN"

    # 2. Pure Tamil sentence while current language is en-IN -> falls back to ta-IN
    parsed_ta, det_ta = parse_utterance_multilang(
        "இன்றைய மொத்தம்",
        language="en-IN",
    )
    assert parsed_ta.intent == "QUERY_TODAY"
    assert det_ta == "ta-IN"

    # 3. Pure Hindi sentence while current language is ta-IN -> falls back to hi-IN
    parsed_hi, det_hi = parse_utterance_multilang(
        "पिछली एंट्री हटाओ",
        language="ta-IN",
    )
    assert parsed_hi.intent == "UNDO"
    assert det_hi == "hi-IN"

    # 4. Restricted languages_to_try=["en-IN"] prevents fallback
    parsed_restricted, det_restricted = parse_utterance_multilang(
        "இன்றைய மொத்தம்",
        language="en-IN",
        languages_to_try=["en-IN"],
    )
    assert parsed_restricted.intent == "UNKNOWN"
    assert det_restricted == "en-IN"
