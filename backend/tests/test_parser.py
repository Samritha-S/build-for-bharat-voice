"""Table-driven tests for the rule-based voice parser (45+ cases)."""

import pytest
from app.nlu.names import CustomerCandidate, anchor_known_customer
from app.nlu.parser import (
    extract_wake_word,
    parse_utterance,
    parse_utterance_multilang,
    split_glued_tokens,
)
from app.nlu.translit import phonetic_key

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

    # --- H1: Tamil numbers, currency suffixes, colloquial forms, glued forms & filler verbs (52 rows) ---
    # Every hundred from 100 to 900
    ("ta-IN", "ரமேஷுக்கு நூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 100, []),
    ("ta-IN", "ரமேஷுக்கு இருநூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "ரமேஷுக்கு முன்னூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 300, []),
    ("ta-IN", "சுனிதா முந்நூறு ரூபாய் வரவு", "command", "ADD_PAYMENT", "சுனிதா", 300, []),
    ("ta-IN", "கார்த்திக் நானூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 400, []),
    ("ta-IN", "மீனா ஐநூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "மீனா", 500, []),
    ("ta-IN", "மீனா ஐந்நூறு ரூபாய் வரவு", "command", "ADD_PAYMENT", "மீனா", 500, []),
    ("ta-IN", "அப்துல் அறுநூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "அப்துல்", 600, []),
    ("ta-IN", "ரமேஷ் எழுநூறு ரூபாய் கொடுத்தார்", "command", "ADD_PAYMENT", "ரமேஷ்", 700, []),
    ("ta-IN", "சுனிதா எண்ணூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "சுனிதா", 800, []),
    ("ta-IN", "கார்த்திக் தொள்ளாயிரம் ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 900, []),

    # 1000 to 5000 in words (plus 10000 and lakh)
    ("ta-IN", "ரமேஷ் ஆயிரம் ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 1000, []),
    ("ta-IN", "சுனிதா இரண்டாயிரம் ரூபாய் கொடுத்தார்", "command", "ADD_PAYMENT", "சுனிதா", 2000, []),
    ("ta-IN", "கார்த்திக் மூவாயிரம் ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 3000, []),
    ("ta-IN", "மீனா நாலாயிரம் ரூபாய் வரவு", "command", "ADD_PAYMENT", "மீனா", 4000, []),
    ("ta-IN", "அப்துல் ஐயாயிரம் ரூபாய் கடன்", "command", "ADD_CREDIT", "அப்துல்", 5000, []),
    ("ta-IN", "ரமேஷ் பத்தாயிரம் ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 10000, []),
    ("ta-IN", "கார்த்திக் ஒரு இலட்சம் ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 100000, []),

    # Compounds with joining forms & colloquial tens/teens/units
    ("ta-IN", "ரமேஷுக்கு இருநூற்று ஐம்பது ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 250, []),
    ("ta-IN", "சுனிதா ஆயிரத்து ஐநூறு ரூபாய் கொடுத்தார்", "command", "ADD_PAYMENT", "சுனிதா", 1500, []),
    ("ta-IN", "கார்த்திக் நூற்று இருபது ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 120, []),
    ("ta-IN", "ரமேஷ் ரெண்டு நூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "மீனா பதிமூன்று ரூபாய் கடன்", "command", "ADD_CREDIT", "மீனா", 13, []),
    ("ta-IN", "அப்துல் நாப்பது ரூபாய் வரவு", "command", "ADD_PAYMENT", "அப்துல்", 40, []),
    ("ta-IN", "சுனிதா அம்பது ரூபாய் கடன்", "command", "ADD_CREDIT", "சுனிதா", 50, []),
    ("ta-IN", "ரமேஷ் தொன்னூறு ரூபாய் வரவு", "command", "ADD_PAYMENT", "ரமேஷ்", 90, []),

    # Digits + currency words, Tamil currency suffixes & glued forms
    ("ta-IN", "ரமேஷ் 200ரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "ரமேஷுக்கு 500 ரூபாய்க்கு கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 500, []),
    ("ta-IN", "சுனிதா 300 ரூபாயை கொடுத்தார்", "command", "ADD_PAYMENT", "சுனிதா", 300, []),
    ("ta-IN", "கார்த்திக் 150 ரூபாய்கள் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 150, []),
    ("ta-IN", "மீனா 250 ரூவா வரவு", "command", "ADD_PAYMENT", "மீனா", 250, []),
    ("ta-IN", "அப்துல் 100 ரூ கடன்", "command", "ADD_CREDIT", "அப்துல்", 100, []),
    ("ta-IN", "ரமேஷ் 400 ருபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 400, []),
    ("ta-IN", "சுனிதா 200 ரூபாயா கடன்", "command", "ADD_CREDIT", "சுனிதா", 200, []),
    ("ta-IN", "ரமேஷ் இருநூறுரூபாய் கடன்", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "சுனிதா ஐநூறுரூபாய்க்கு வரவு", "command", "ADD_PAYMENT", "சுனிதா", 500, []),

    # Colloquial payment, credit & balance questions + proper name safety
    ("ta-IN", "ரமேஷ் 200 குடுத்தார்", "command", "ADD_PAYMENT", "ரமேஷ்", 200, []),
    ("ta-IN", "சுனிதா 300 குடுத்தாங்க", "command", "ADD_PAYMENT", "சுனிதா", 300, []),
    ("ta-IN", "மீனா 150 கொடுத்தாங்க", "command", "ADD_PAYMENT", "மீனா", 150, []),
    ("ta-IN", "கார்த்திக் 500 கட்டினார்", "command", "ADD_PAYMENT", "கார்த்திக்", 500, []),
    ("ta-IN", "அப்துல் 400 கட்டிட்டார்", "command", "ADD_PAYMENT", "அப்துல்", 400, []),
    ("ta-IN", "ரமேஷ் 250 வந்தது", "command", "ADD_PAYMENT", "ரமேஷ்", 250, []),
    ("ta-IN", "ரமேஷ் வந்தது", "command", "UNKNOWN", None, None, []),
    ("ta-IN", "ரமேஷுக்கு 300 கடனாக", "command", "ADD_CREDIT", "ரமேஷ்", 300, []),
    ("ta-IN", "ஆறுமுகம் 200 ரூபாய் கடன்", "command", "ADD_CREDIT", "ஆறுமுகம்", 200, []),
    ("ta-IN", "ரமேஷ் எவ்வளவு தர வேண்டும்", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "ரமேஷ் பாக்கி என்ன", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),

    # Filler verbs in Tamil, Hindi & English
    ("ta-IN", "ரமேஷ் கணக்கில் 200 ரூபாய் கடன் எழுது", "command", "ADD_CREDIT", "ரமேஷ்", 200, []),
    ("ta-IN", "சுனிதா 150 வரவு போடு சேர்", "command", "ADD_PAYMENT", "சுனிதா", 150, []),
    ("ta-IN", "கார்த்திக் 300 கடன் பதிவு குறிப்பிடு", "command", "ADD_CREDIT", "கார்த்திக்", 300, []),
    ("hi-IN", "रमेश के खाते में 200 रुपये उधार लिख दो", "command", "ADD_CREDIT", "रमेश", 200, []),
    ("hi-IN", "सुनीता 150 जमा जोड़ दो", "command", "ADD_PAYMENT", "सुनीता", 150, []),
    ("hi-IN", "अब्दुल खाते में 400 उधार डालो लिखो", "command", "ADD_CREDIT", "अब्दुल", 400, []),
    ("en-IN", "write 200 credit for Ramesh", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "put note 150 payment Sunita", "command", "ADD_PAYMENT", "Sunita", 150, []),

    # --- Tolerant Tamil & Romanised Tamil (try_sentences.py 25 rows + Romanised Tamil variants) ---
    ("en-IN", "Karrtik 600 rubay kadan", "command", "ADD_CREDIT", "Karrtik", 600, []),
    ("en-IN", "Karthik 600 rupai kadan", "command", "ADD_CREDIT", "Karthik", 600, []),
    ("en-IN", "Ramesh 200 ruba kadan", "command", "ADD_CREDIT", "Ramesh", 200, []),
    ("en-IN", "sunita 500 rubaya kadan", "command", "ADD_CREDIT", "Sunita", 500, []),
    ("en-IN", "Ramesh 100 kuduthar", "command", "ADD_PAYMENT", "Ramesh", 100, []),
    ("en-IN", "Ramesh evlo baaki", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "indru motham", "command", "QUERY_TODAY", None, None, []),
    ("ta-IN", "கார்த்திக் 600 ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 600, []),
    ("ta-IN", "கார்த்திக்குக்கு அறுநூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 600, []),
    ("ta-IN", "கார்த்திக் அறுநூறு ரூபா கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 600, []),
    ("ta-IN", "கார்த்திக் 600 ரூவா கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 600, []),
    ("ta-IN", "கார்த்திக் ஆறு நூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "கார்த்திக்", 600, []),
    ("ta-IN", "கார்த்திக் 600 ரூபாய் கடனா போடு", "command", "ADD_CREDIT", "கார்த்திக்", 600, []),
    ("ta-IN", "ரமேஷ் 100 ரூபாய் குடுத்தாங்க", "command", "ADD_PAYMENT", "ரமேஷ்", 100, []),
    ("ta-IN", "ரமேஷ் எவ்வளவு பாக்கி", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "ரமேஷ் எவ்ளோ பாக்கி", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "ரமேஷுக்கு எவ்வளவு கடன்", "command", "QUERY_BALANCE", "ரமேஷ்", None, []),
    ("ta-IN", "சுனிதா 1500 ரூபாய் கடன்", "command", "ADD_CREDIT", "சுனிதா", 1500, []),
    ("ta-IN", "சுனிதா ஆயிரத்து ஐநூறு ரூபாய் கடன்", "command", "ADD_CREDIT", "சுனிதா", 1500, []),
    ("ta-IN", "இன்றைய மொத்தம்", "command", "QUERY_TODAY", None, None, []),
    ("ta-IN", "இன்று மொத்தம் எவ்வளவு", "command", "QUERY_TODAY", None, None, []),
    ("ta-IN", "இன்னைக்கு மொத்தம்", "command", "QUERY_TODAY", None, None, []),
    ("ta-IN", "மொத்த பாக்கி", "command", "QUERY_TOTAL_OWED", None, None, []),
    ("ta-IN", "ஆமாம்", "confirm", "YES", None, None, []),
    ("ta-IN", "இல்லை 300", "confirm", "CORRECT", None, 300, []),
    ("en-IN", "Ramesh aarunooru kadan", "command", "ADD_CREDIT", "Ramesh", 600, []),
    ("en-IN", "Sunita aayiram koduthar", "command", "ADD_PAYMENT", "Sunita", 1000, []),
    ("en-IN", "Abdul 300 vandhuchu", "command", "ADD_PAYMENT", "Abdul", 300, []),
    ("en-IN", "Meena 250 kuduthaanga", "command", "ADD_PAYMENT", "Meena", 250, []),
    ("en-IN", "Ramesh evalo baaki", "command", "QUERY_BALANCE", "Ramesh", None, []),
    ("en-IN", "innaikku motham", "command", "QUERY_TODAY", None, None, []),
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


def test_tamil_glued_currency_and_proper_name_safety() -> None:
    """Verify H1 glued Tamil number+currency splits while proper names stay intact."""
    assert split_glued_tokens(["இருநூறுரூபாய்"], "ta-IN") == ["இருநூறு", "ரூபாய்"]
    assert split_glued_tokens(["ஐநூறுரூபாய்க்கு"], "ta-IN") == ["ஐநூறு", "ரூபாய்க்கு"]
    # Proper names starting with Tamil number words must NEVER be split
    assert split_glued_tokens(["ஆறுமுகம்"], "ta-IN") == ["ஆறுமுகம்"]
    assert split_glued_tokens(["ஏழுமலை"], "ta-IN") == ["ஏழுமலை"]


def test_trailing_confirm_and_large_confirm_flags() -> None:
    """Verify H2 trailing confirm words on complete vs incomplete/large entries."""
    for lang, text, expected_name in (
        ("en-IN", "Ramesh 200 credit yes", "Ramesh"),
        ("en-IN", "Ramesh 200 credit save", "Ramesh"),
        ("en-IN", "Ramesh 200 credit haan", "Ramesh"),
        ("hi-IN", "रमेश को 200 उधार हाँ", "रमेश"),
        ("hi-IN", "रमेश को 200 उधार सेव", "रमेश"),
        ("ta-IN", "ரமேஷுக்கு 200 கடன் ஆம்", "ரமேஷ்"),
        ("ta-IN", "ரமேஷுக்கு 200 கடன் சரி", "ரமேஷ்"),
        ("ta-IN", "ரமேஷுக்கு 200 கடன் சேவ்", "ரமேஷ்"),
    ):
        parsed = parse_utterance(text, language=lang, expecting="command")
        assert parsed.intent == "ADD_CREDIT"
        assert parsed.slots["name"] == expected_name
        assert parsed.slots["amount"] == 200
        assert parsed.missing == []
        assert parsed.trailing_confirm is True
        assert parsed.trailing_large_confirm is False

    # Large amount (> 1,00,000) sets trailing_large_confirm ONLY for confirm/pakka/உறுதி
    large_yes = parse_utterance("Ramesh 150000 credit yes", language="en-IN")
    assert large_yes.trailing_confirm is True
    assert large_yes.trailing_large_confirm is False

    large_confirm = parse_utterance("Ramesh 150000 credit confirm", language="en-IN")
    assert large_confirm.trailing_confirm is True
    assert large_confirm.trailing_large_confirm is True

    # Incomplete entry (missing type) does not trigger trailing_confirm
    incomplete = parse_utterance("Ramesh 200 yes", language="en-IN")
    assert incomplete.missing == ["type"]
    assert incomplete.trailing_confirm is False


def test_extra_wake_variants() -> None:
    """Verify H3 Hindi, Tamil, and English wake word variants."""
    for phrase in (
        "खाता",
        "खाते",
        "बही",
        "कथा",
        "काटा",
        "கணக்கு",
        "கதா",
        "காதா",
        "காட்டா",
        "hello khata",
    ):
        matched, rem = extract_wake_word(phrase)
        assert matched is True, f"Expected wake match for {phrase!r}"
        assert rem == ""

    matched_cmd, rem_cmd = extract_wake_word("hello khata Ramesh 200 credit")
    assert matched_cmd is True
    assert rem_cmd == "ramesh 200 credit"

    matched_bahi, rem_bahi = extract_wake_word("बही खाता रमेश 200 उधार")
    assert matched_bahi is True
    assert rem_bahi == "रमेश 200 उधार"


def test_phonetic_key_variants_and_name_anchoring() -> None:
    """Verify STEP 2 phonetic key collapsing and known-customer anchoring."""
    expected = phonetic_key("Karthik")
    assert expected == "KRTK"
    for variant in ("Karrtik", "Kartik", "கார்த்திக்", "கார்த்திகை"):
        assert phonetic_key(variant) == expected

    # Tamil ழ்/ல்/ள் collapse to L and ந்/ன் collapse to N
    assert phonetic_key("தமிழ்") == phonetic_key("தமில்") == phonetic_key("தமிள்")
    assert phonetic_key("நான்") == phonetic_key("னான்")

    candidates = [
        CustomerCandidate(customer_id=1, display_name="Karthik", phonetic_key="KRTK"),
        CustomerCandidate(customer_id=2, display_name="Ramesh", phonetic_key="RMS"),
    ]
    # Extra unknown filler tokens around a known customer are discarded
    match, anchored = anchor_known_customer(
        ["blah", "Karrtik", "xyz"], "blah Karrtik xyz", candidates
    )
    assert match.status == "existing"
    assert match.display_name == "Karthik"
    assert anchored == "Karrtik"

    # Unknown name falls back to joining leftovers
    new_match, new_name = anchor_known_customer(
        ["Suresh", "Babu"], "Suresh Babu", candidates
    )
    assert new_match.status == "new"
    assert new_name == "Suresh Babu"


def test_fuzzy_post_amount_currency_safety() -> None:
    """Verify STEP 3 fuzzy currency drops RP/RB tokens after amount, but protects Rupesh."""
    # Unlisted RP/RB currency variant directly after amount is dropped
    res_cur = parse_utterance("Ramesh 200 roobai kadan", language="en-IN")
    assert res_cur.intent == "ADD_CREDIT"
    assert res_cur.slots["name"] == "Ramesh"
    assert res_cur.slots["amount"] == 200

    # Customer named Rupesh BEFORE amount is never treated as currency
    res_rupesh = parse_utterance("Rupesh 200 credit", language="en-IN")
    assert res_rupesh.intent == "ADD_CREDIT"
    assert res_rupesh.slots["name"] == "Rupesh"

    # Known customer named Rupesh AFTER amount is never dropped as currency
    res_known_after = parse_utterance(
        "credit 200 Rupesh",
        language="en-IN",
        known_customer_keys={phonetic_key("Rupesh")},
    )
    assert res_known_after.intent == "ADD_CREDIT"
    assert res_known_after.slots["name"] == "Rupesh"
