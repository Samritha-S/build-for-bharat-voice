"""Tests for multilingual number extraction and Indian accumulator logic."""

import pytest
from app.nlu.normalize import tokenize
from app.nlu.numbers import extract_number_matches, select_amount


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("200", 200),
        ("₹200", 200),
        ("1,500", 1500),
        ("1,00,000", 100000),
        ("२००", 200),
        ("௨௦௦", 200),
        ("two hundred", 200),
        ("one thousand five hundred", 1500),
        ("one fifty", 150),
        ("two fifty", 250),
        ("one lakh", 100000),
        ("दो सौ", 200),
        ("2 सौ", 200),
        ("सवा सौ", 125),
        ("डेढ़ सौ", 150),
        ("ढाई हज़ार", 2500),
        ("साढ़े तीन सौ", 350),
        ("पौने दो सौ", 175),
        ("do hazaar paanch sau", 2500),
        ("sau rupaye", 100),
        ("நூறு", 100),
        ("நூற்று இருபது", 120),
        ("ரெண்டு நூறு", 200),
        ("இருநூறு", 200),
        ("இருநூற்று ஐம்பது", 250),
        ("முன்னூறு", 300),
        ("முந்நூறு", 300),
        ("நானூறு", 400),
        ("ஐநூறு", 500),
        ("ஐந்நூறு", 500),
        ("அறுநூறு", 600),
        ("எழுநூறு", 700),
        ("எண்ணூறு", 800),
        ("தொள்ளாயிரம்", 900),
        ("ஆயிரம்", 1000),
        ("ஆயிரத்து ஐநூறு", 1500),
        ("இரண்டாயிரம்", 2000),
        ("மூவாயிரம்", 3000),
        ("நாலாயிரம்", 4000),
        ("ஐயாயிரம்", 5000),
        ("ஆறாயிரம்", 6000),
        ("ஏழாயிரம்", 7000),
        ("எட்டாயிரம்", 8000),
        ("ஒன்பதாயிரம்", 9000),
        ("பத்தாயிரம்", 10000),
        ("லட்சம்", 100000),
        ("இலட்சம்", 100000),
        ("பதிமூன்று", 13),
        ("ஒம்பது", 9),
        ("நாப்பது", 40),
        ("அம்பது", 50),
        ("அறுவது", 60),
        ("எழுவது", 70),
        ("எம்பது", 80),
        ("தொன்னூறு", 90),
        ("10000000", 10_000_000),
    ],
)
def test_valid_numbers(text: str, expected: int) -> None:
    tokens = tokenize(text)
    matches = extract_number_matches(tokens)
    assert len(matches) == 1
    assert matches[0].value == expected


@pytest.mark.parametrize(
    "text",
    [
        "0",
        "zero",
        "शून्य",
        "பூஜ்யம்",
        "10000001",
        "20000000",
        "no numbers here",
    ],
)
def test_rejected_or_missing_numbers(text: str) -> None:
    tokens = tokenize(text)
    assert extract_number_matches(tokens) == []


def test_multiple_numbers_prefers_currency_adjacent() -> None:
    tokens = tokenize("9876543210 ramesh 200 rupees")
    # 9876543210 is rejected (> 10,000,000), so 200 is selected cleanly
    match, ambiguous = select_amount(tokens, {"rupees"})
    assert match is not None
    assert match.value == 200
    assert ambiguous is False


def test_multiple_valid_numbers_prefers_currency_adjacent() -> None:
    tokens = tokenize("2 items ramesh 500 rupees")
    match, ambiguous = select_amount(tokens, {"rupees"})
    assert match is not None
    assert match.value == 500
    assert ambiguous is False
