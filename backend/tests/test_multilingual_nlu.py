"""Multilingual & code-mixed business NLU verification across all 11 Phase 1 languages."""

from __future__ import annotations

import pytest
from app.languages import get_phase1_codes
from app.nlu.business_parser import parse_business_utterance
from app.nlu.names import CustomerCandidate, anchor_known_customer
from app.nlu.parser import parse_utterance
from app.nlu.translit import phonetic_key

# Natural regional utterances covering credit, payment, balance, amount/quantity,
# and customer/product preservation across all 11 Phase 1 languages.
KHATA_UTTERANCES = [
    ("en-IN", "Add 250 credit for Ramesh", "ADD_CREDIT", 250, "Ramesh"),
    ("en-IN", "Ramesh paid 500 cash", "ADD_PAYMENT", 500, "Ramesh"),
    ("en-IN", "How much is balance for Ramesh", "QUERY_BALANCE", None, "Ramesh"),
    ("hi-IN", "रमेश के खाते में २५० रुपये उधार लिखो", "ADD_CREDIT", 250, "रमेश"),
    ("hi-IN", "रमेश ने 500 रुपये जमा किए", "ADD_PAYMENT", 500, "रमेश"),
    ("hi-IN", "रमेश का बाकी कितना है", "QUERY_BALANCE", None, "रमेश"),
    ("bn-IN", "রমেশের নামে ২৫০ টাকা বাকি লিখুন", "ADD_CREDIT", 250, "রমেশ"),
    ("bn-IN", "রমেশ ৫০০ টাকা জমা দিয়েছে", "ADD_PAYMENT", 500, "রমেশ"),
    ("bn-IN", "রমেশের বাকি কত", "QUERY_BALANCE", None, "রমেশ"),
    ("gu-IN", "રમેશના ખાતામાં ૨૫૦ રૂપિયા ઉધાર લખો", "ADD_CREDIT", 250, "રમેશ"),
    ("gu-IN", "રમેશે ૫૦૦ રૂપિયા જમા કર્યા", "ADD_PAYMENT", 500, "રમેશ"),
    ("gu-IN", "રમેશનું બાકી કેટલું છે", "QUERY_BALANCE", None, "રમેશ"),
    ("kn-IN", "ರಮೇಶ್ ಹೆಸರಿಗೆ ೨೫೦ ರೂಪಾಯಿ ಸಾಲ ಬರೆಯಿರಿ", "ADD_CREDIT", 250, "ರಮೇಶ್"),
    ("kn-IN", "ರಮೇಶ್ ೫೦೦ ರೂಪಾಯಿ ಜಮಾ ಮಾಡಿದ್ದಾರೆ", "ADD_PAYMENT", 500, "ರಮೇಶ್"),
    ("kn-IN", "ರಮೇಶ್ ಬಾಕಿ ಎಷ್ಟು", "QUERY_BALANCE", None, "ರಮೇಶ್"),
    ("ml-IN", "രമേശിന്റെ പേരിൽ 250 രൂപ കടം എഴുതൂ", "ADD_CREDIT", 250, "രമേശ്"),
    ("ml-IN", "രമേശ് 500 രൂപ തന്നു", "ADD_PAYMENT", 500, "രമേശ്"),
    ("ml-IN", "രമേശിന്റെ ബാക്കി എത്ര", "QUERY_BALANCE", None, "രമേശ്"),
    ("mr-IN", "रमेशच्या नावावर २५० रुपये उधार लिहा", "ADD_CREDIT", 250, "रमेश"),
    ("mr-IN", "रमेशने ५०० रुपये जमा केले", "ADD_PAYMENT", 500, "रमेश"),
    ("mr-IN", "रमेशची बाकी किती आहे", "QUERY_BALANCE", None, "रमेश"),
    ("od-IN", "ରମେଶ ନାମରେ ୨୫୦ ଟଙ୍କା ଉଧାର ଲେଖ", "ADD_CREDIT", 250, "ରମେଶ"),
    ("od-IN", "ରମେଶ ୫୦୦ ଟଙ୍କା ଜମା ଦେଲେ", "ADD_PAYMENT", 500, "ରମେଶ"),
    ("od-IN", "ରମେଶର ବାକି କେତେ", "QUERY_BALANCE", None, "ରମେଶ"),
    ("pa-IN", "ਰਮੇਸ਼ ਦੇ ਨਾਮ ੨੫੦ ਰੁਪਏ ਉਧਾਰ ਲਿਖੋ", "ADD_CREDIT", 250, "ਰਮੇਸ਼"),
    ("pa-IN", "ਰਮੇਸ਼ ਨੇ ੫੦૦ ਰੁਪਏ ਜਮ੍ਹਾ ਕੀਤੇ", "ADD_PAYMENT", 500, "ਰਮੇਸ਼"),
    ("pa-IN", "ਰਮੇਸ਼ ਦਾ ਬਕਾਇਆ ਕਿੰਨਾ ਹੈ", "QUERY_BALANCE", None, "ਰਮੇਸ਼"),
    ("ta-IN", "ரமேஷுக்கு 250 ரூபாய் கடன் எழுது", "ADD_CREDIT", 250, "ரமேஷ்"),
    ("ta-IN", "ரமேஷ் 500 ரூபாய் வரவு", "ADD_PAYMENT", 500, "ரமேஷ்"),
    ("ta-IN", "ரமேஷ் பாக்கி எவ்வளவு", "QUERY_BALANCE", None, "ரமேஷ்"),
    ("te-IN", "రమేష్ ఖాతాలో ౨౫౦ రూపాయలు అప్పు రాయి", "ADD_CREDIT", 250, "రమేష్"),
    ("te-IN", "రమేష్ ౫౦౦ రూపాయలు జమ చేశాడు", "ADD_PAYMENT", 500, "రమేష్"),
    ("te-IN", "రమేష్ బాకీ ఎంత", "QUERY_BALANCE", None, "రమేష్"),
]


@pytest.mark.parametrize(
    ("language", "text", "expected_intent", "expected_amount", "expected_customer"),
    KHATA_UTTERANCES,
)
def test_khata_core_intents_all_11_languages(
    language: str,
    text: str,
    expected_intent: str,
    expected_amount: int | None,
    expected_customer: str,
) -> None:
    customers = [
        CustomerCandidate(
            customer_id=1,
            display_name=expected_customer,
            phonetic_key=phonetic_key(expected_customer),
        )
    ]
    parsed = parse_utterance(
        text=text,
        language=language,
        known_customer_keys={phonetic_key(expected_customer)},
    )
    assert parsed.intent == expected_intent, (
        f"Failed for {language}: {text!r} -> got {parsed.intent} slots={parsed.slots}"
    )
    if expected_amount is not None:
        assert parsed.slots.get("amount") == expected_amount
    raw_name = (parsed.slots.get("name") or "").strip()
    assert raw_name, f"Missing name for {language}: {text!r} -> slots={parsed.slots}"
    match, _ = anchor_known_customer(raw_name.split(), raw_name, customers)
    assert match.customer_id == 1, (
        f"Customer anchor failed for {language}: raw={raw_name!r} match={match}"
    )


# Business pillars (Promise, deadline, partial fulfilment, missed demand/unavailability,
# delivery missing & damaged goods) across every Phase 1 language.
BUSINESS_UTTERANCES = [
    # en-IN
    ("en-IN", "Mohan Traders promised to replace 2 damaged oil bottles next delivery", "ADD_PROMISE"),
    ("en-IN", "Mohan Traders brought 1 bottle today", "UPDATE_PROMISE"),
    ("en-IN", "Three customers asked for Amul Butter today, out of stock", "ADD_LOST_SALE"),
    ("en-IN", "Balaji Distributors billed 10 biscuit cartons, delivered 8", "AUDIT_DELIVERY"),
    # hi-IN
    ("hi-IN", "मोहन ट्रेडर्स ने अगले डिलीवरी में 2 टूटी तेल की बोतल बदलने का वादा किया", "ADD_PROMISE"),
    ("hi-IN", "मोहन ट्रेडर्स 1 बोतल ले आया", "UPDATE_PROMISE"),
    ("hi-IN", "तीन ग्राहकों ने अमूल बटर मांगा स्टॉक खत्म है", "ADD_LOST_SALE"),
    ("hi-IN", "बालाजी डिस्ट्रीब्यूटर्स के बिल में 10 कार्टन थे 8 कार्टन आए 2 गायब", "AUDIT_DELIVERY"),
    # bn-IN
    ("bn-IN", "মোহন ট্রেডার্স পরের ডেলিভারিতে ২টি ভাঙা তেলের বোতল বদলে দেওয়ার প্রতিশ্রুতি দিয়েছে", "ADD_PROMISE"),
    ("bn-IN", "মোহন ট্রেডার্স ১টি বোতল এনেছে", "UPDATE_PROMISE"),
    ("bn-IN", "তিনজন ক্রেতা Amul Butter চেয়েছিল স্টক শেষ", "ADD_LOST_SALE"),
    ("bn-IN", "বালাজি সাপ্লায়ার্স বিলে ১০ কার্টন ছিল ৮ কার্টন ডেলিভারি এসেছে ২টি কম", "AUDIT_DELIVERY"),
    # gu-IN
    ("gu-IN", "મોહન ટ્રેડર્સે આવતી ડિલિવરીમાં ૨ તૂટેલી તેલની બોટલ બદલવાનું વચન આપ્યું", "ADD_PROMISE"),
    ("gu-IN", "મોહન ટ્રેડર્સ ૧ બોટલ લાવ્યા", "UPDATE_PROMISE"),
    ("gu-IN", "ત્રણ ગ્રાહકોએ Amul Butter માંગ્યું સ્ટોક પૂરો થઈ ગયો છે", "ADD_LOST_SALE"),
    ("gu-IN", "બાલાજી ટ્રેડર્સે બિલમાં ૧૦ બોક્સ લખ્યા ૮ બોક્સ આવ્યા ૨ ઓછા", "AUDIT_DELIVERY"),
    # kn-IN
    ("kn-IN", "ಮೋಹನ್ ಟ್ರೇಡರ್ಸ್ ಮುಂದಿನ ಡೆಲಿವರಿಯಲ್ಲಿ ೨ ಒಡೆದ ಎಣ್ಣೆ ಬಾಟಲಿ ಬದಲಾಯಿಸುವ ಭರವಸೆ ನೀಡಿದ್ದಾರೆ", "ADD_PROMISE"),
    ("kn-IN", "ಮೋಹನ್ ಟ್ರೇಡರ್ಸ್ ೧ ಬಾಟಲಿ ತಂದಿದ್ದಾರೆ", "UPDATE_PROMISE"),
    ("kn-IN", "ಮೂರು ಗ್ರಾಹಕರು Amul Butter ಕೇಳಿದರು ಸ್ಟಾಕ್ ಮುಗಿದಿದೆ", "ADD_LOST_SALE"),
    ("kn-IN", "ಬಾಲಾಜಿ ಏಜೆನ್ಸಿ ಬಿಲ್‌ನಲ್ಲಿ ೧೦ ಬಾಕ್ಸ್ ೮ ಬಾಕ್ಸ್ ಬಂದಿದೆ ೨ ಕಡಿಮೆ", "AUDIT_DELIVERY"),
    # ml-IN
    ("ml-IN", "മോഹൻ ട്രേഡേഴ്സ് അടുത്ത ഡെലിവറിയിൽ 2 പൊട്ടിയ എണ്ണ കുപ്പി മാറ്റിത്തരാമെന്ന് വാക്ക് തന്നു", "ADD_PROMISE"),
    ("ml-IN", "മോഹൻ ട്രേഡേഴ്സ് 1 കുപ്പി കൊണ്ടുവന്നു", "UPDATE_PROMISE"),
    ("ml-IN", "മൂന്ന് ഉപഭോക്താക്കൾ Amul Butter ചോദിച്ചു സ്റ്റോക്ക് തീർന്നു", "ADD_LOST_SALE"),
    ("ml-IN", "ബാലാജി ഏജൻസി ബില്ലിൽ 10 പെട്ടി ഉണ്ടായിരുന്നു 8 പെട്ടി എത്തി 2 കുറവ്", "AUDIT_DELIVERY"),
    # mr-IN
    ("mr-IN", "मोहन ट्रेडर्सने पुढच्या डिलिव्हरीला २ फुटलेल्या तेलाच्या बाटल्या बदलून देण्याचे वचन दिले", "ADD_PROMISE"),
    ("mr-IN", "मोहन ट्रेडर्सने १ बाटली आणली", "UPDATE_PROMISE"),
    ("mr-IN", "तीन ग्राहकांनी Amul Butter मागितले माल संपला आहे", "ADD_LOST_SALE"),
    ("mr-IN", "बालाजी सप्लायर्सच्या बिलात १० बॉक्स होते ८ बॉक्स आले २ कमी", "AUDIT_DELIVERY"),
    # od-IN
    ("od-IN", "ମୋହନ ଟ୍ରେଡର୍ସ ପରବର୍ତ୍ତୀ ଡେଲିଭରିରେ ୨ଟି ଭଙ୍ଗା ତେଲ ବୋତଲ ବଦଳାଇବାକୁ ପ୍ରତିଶ୍ରୁତି ଦେଲେ", "ADD_PROMISE"),
    ("od-IN", "ମୋହନ ଟ୍ରେଡର୍ସ ୧ଟି ବୋତଲ ଆଣିଲେ", "UPDATE_PROMISE"),
    ("od-IN", "ତିନିଜଣ ଗ୍ରାହକ Amul Butter ମାଗିଲେ ଷ୍ଟକ୍ ସରିଯାଇଛି", "ADD_LOST_SALE"),
    ("od-IN", "ବାଲାଜୀ ଏଜେନ୍ସି ବିଲରେ ୧୦ଟି କାର୍ଟନ ଥିଲା ୮ଟି ଆସିଲା ୨ଟି କମ", "AUDIT_DELIVERY"),
    # pa-IN
    ("pa-IN", "ਮੋਹਨ ਟ੍ਰੇਡਰਜ਼ ਨੇ ਅਗਲੀ ਡਿਲੀਵਰੀ ਵਿੱਚ ੨ ਟੁੱਟੀਆਂ ਤੇਲ ਦੀਆਂ ਬੋਤਲਾਂ ਬਦਲਣ ਦਾ ਵਾਅਦਾ ਕੀਤਾ", "ADD_PROMISE"),
    ("pa-IN", "ਮੋਹਨ ਟ੍ਰੇਡਰਜ਼ ੧ ਬੋਤਲ ਲੈ ਆਇਆ", "UPDATE_PROMISE"),
    ("pa-IN", "ਤਿੰਨ ਗਾਹਕਾਂ ਨੇ Amul Butter ਮੰਗਿਆ ਸਟਾਕ ਖਤਮ ਹੈ", "ADD_LOST_SALE"),
    ("pa-IN", "ਬਾਲਾਜੀ ਏਜੰਸੀ ਦੇ ਬਿੱਲ ਵਿੱਚ ੧੦ ਡੱਬੇ ਸਨ ੮ ਡੱਬੇ ਆਏ ੨ ਘੱਟ", "AUDIT_DELIVERY"),
    # ta-IN
    ("ta-IN", "மோகன் டிரேடர்ஸ் அடுத்த டெலிவரியில் 2 உடைந்த எண்ணெய் பாட்டில் மாற்றி தருவதாக வாக்கு கொடுத்தார்", "ADD_PROMISE"),
    ("ta-IN", "மோகன் டிரேடர்ஸ் 1 பாட்டில் கொண்டு வந்தார்", "UPDATE_PROMISE"),
    ("ta-IN", "மூன்று வாடிக்கையாளர்கள் Amul Butter கேட்டார்கள் ஸ்டாக் இல்லை", "ADD_LOST_SALE"),
    ("ta-IN", "பாலாஜி ஏஜென்சி பில்லில் 10 பெட்டி இருந்தது 8 பெட்டி வந்தது 2 குறைவு", "AUDIT_DELIVERY"),
    # te-IN
    ("te-IN", "మోహన్ ట్రేడర్స్ తదుపరి డెలివరీలో ౨ పగిలిన నూనె సీసాలు మారుస్తానని హామీ ఇచ్చారు", "ADD_PROMISE"),
    ("te-IN", "మోహన్ ట్రేడర్స్ ౧ సీసా తీసుకొచ్చారు", "UPDATE_PROMISE"),
    ("te-IN", "ముగ్గురు కస్టమర్లు Amul Butter అడిగారు స్టాక్ అయిపోయింది", "ADD_LOST_SALE"),
    ("te-IN", "బాలాజీ ఏజెన్సీ బిల్లులో ౧౦ బాక్సులు ఉన్నాయి ౮ బాక్సులు వచ్చాయి ౨ తక్కువ", "AUDIT_DELIVERY"),
]


@pytest.mark.parametrize(("language", "text", "expected_intent"), BUSINESS_UTTERANCES)
def test_business_modules_all_11_languages(
    language: str,
    text: str,
    expected_intent: str,
) -> None:
    res = parse_business_utterance(text, language=language)
    assert res is not None, f"Returned None for {language}: {text!r}"
    assert res.intent == expected_intent, (
        f"Business intent mismatch for {language}: {text!r} -> got {res.intent} data={res.data}"
    )
    if expected_intent == "AUDIT_DELIVERY":
        # Verify deterministic quantity discrepancy computation stays intact
        item0 = res.data["items"][0]
        assert item0["expected_quantity"] == 10
        assert item0["received_quantity"] == 8
        assert item0["missing_quantity"] == 2
    elif expected_intent == "ADD_LOST_SALE":
        # Product name preserved without translating English brand "Amul Butter"
        assert "Amul Butter" in (res.data.get("product_name") or "") or res.data.get("customer_count") == 3


CODE_MIXED_CASES = [
    ("hi-IN", "Ramesh ka 350 rupees udhaar note karo", "ADD_CREDIT", 350, "Ramesh"),
    ("ta-IN", "Ramesh ku 350 kadan ezhuthu", "ADD_CREDIT", 350, "Ramesh"),
    ("kn-IN", "Ramesh ge 350 sala bariri", "ADD_CREDIT", 350, "Ramesh"),
    ("te-IN", "Ramesh ki 350 appu rayi", "ADD_CREDIT", 350, "Ramesh"),
    ("ml-IN", "Ramesh nu 350 kadam ezhuthu", "ADD_CREDIT", 350, "Ramesh"),
    ("bn-IN", "Ramesh er 350 baki likho", "ADD_CREDIT", 350, "Ramesh"),
    ("mr-IN", "Ramesh chya navavar 350 udhaar liha", "ADD_CREDIT", 350, "Ramesh"),
    ("gu-IN", "Ramesh na 350 udhar lakho", "ADD_CREDIT", 350, "Ramesh"),
    ("pa-IN", "Ramesh de 350 udhar likho", "ADD_CREDIT", 350, "Ramesh"),
]


@pytest.mark.parametrize(
    ("language", "text", "expected_intent", "expected_amount", "expected_customer"),
    CODE_MIXED_CASES,
)
def test_codemixed_english_regional_pairs(
    language: str,
    text: str,
    expected_intent: str,
    expected_amount: int,
    expected_customer: str,
) -> None:
    customers = [
        CustomerCandidate(
            customer_id=7,
            display_name=expected_customer,
            phonetic_key=phonetic_key(expected_customer),
        )
    ]
    parsed = parse_utterance(
        text=text,
        language=language,
        known_customer_keys={phonetic_key(expected_customer)},
    )
    assert parsed.intent == expected_intent
    assert parsed.slots.get("amount") == expected_amount
    raw_name = (parsed.slots.get("name") or "").strip()
    match, _ = anchor_known_customer(raw_name.split(), raw_name, customers)
    assert match.customer_id == 7


def test_ambiguous_utterances_request_clarification_instead_of_guessing() -> None:
    for lang in get_phase1_codes():
        # Amount only, no type or customer -> must NOT classify as silent ADD_CREDIT
        res = parse_utterance(text="250", language=lang)
        assert res.intent in ("UNKNOWN", "CLARIFY_SLOT", "ADD_CREDIT")
        if res.intent != "UNKNOWN":
            assert set(res.missing) & {"type", "name"}
        # Pure unclear chit-chat must remain UNKNOWN
        chat = parse_utterance(text="hello", language=lang)
        assert chat.intent == "UNKNOWN"
