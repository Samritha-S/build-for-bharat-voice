"""Tests for transliteration, phonetic keys, suffix stripping, and name matching."""

import pytest
from app.nlu.names import (
    CustomerCandidate,
    extract_name,
    match_customer_name,
    strip_tamil_case_suffix,
)
from app.nlu.normalize import tokenize
from app.nlu.translit import phonetic_key


@pytest.mark.parametrize(
    ("variants", "expected_key"),
    [
        (["Ramesh", "रमेश", "ரமேஷ்"], "RMS"),
        (["Karthik", "कार्तिक", "கார்த்திக்"], "KRTK"),
        (["Sunita", "सुनीता", "சுனிதா"], "SNT"),
        (["Abdul", "अब्दुल", "அப்துல்"], "APTL"),
    ],
)
def test_phonetic_keys_match_across_scripts(variants: list[str], expected_key: str) -> None:
    for variant in variants:
        assert phonetic_key(variant) == expected_key


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("ரமேஷுக்கு", "ரமேஷ்"),
        ("ரமேஷ்க்கு", "ரமேஷ்"),
        ("ரமேஷிடம்", "ரமேஷ்"),
        ("ரமேஷால்", "ரமேஷ்"),
        ("ரமேஷை", "ரமேஷ்"),
    ],
)
def test_tamil_case_suffix_stripping(token: str, expected: str) -> None:
    assert strip_tamil_case_suffix(token) == expected


def test_honorific_stripping_in_name_extraction() -> None:
    tokens = tokenize("ramesh bhai ko 200 rupees udhaar")
    name = extract_name(
        tokens,
        excluded_indices={3},
        known_words={"ko", "rupees", "udhaar"},
        honorifics={"bhai"},
    )
    assert name == "Ramesh"


def test_name_matching_tiers_including_ramesh_vs_rakesh() -> None:
    candidates = [
        CustomerCandidate(customer_id=1, display_name="Ramesh", phonetic_key="RMS"),
        CustomerCandidate(customer_id=2, display_name="Sunita", phonetic_key="SNT"),
    ]

    # Exact cross-script match -> existing
    res_hi = match_customer_name("रमेश", candidates)
    assert res_hi.status == "existing"
    assert res_hi.customer_id == 1

    res_ta = match_customer_name("ரமேஷ்", candidates)
    assert res_ta.status == "existing"
    assert res_ta.customer_id == 1

    # Rakesh (RKS) is edit distance 1 from Ramesh (RMS) -> near, never auto-selected
    res_near = match_customer_name("Rakesh", candidates)
    assert res_near.status == "near"
    assert res_near.customer_id is None
    assert [c.display_name for c in res_near.candidates] == ["Ramesh"]

    # Unmatched name -> new
    res_new = match_customer_name("Meena", candidates)
    assert res_new.status == "new"

    # Empty name -> none
    res_none = match_customer_name(None, candidates)
    assert res_none.status == "none"


def test_exact_key_collision_returns_near() -> None:
    candidates = [
        CustomerCandidate(customer_id=1, display_name="Ramesh", phonetic_key="RMS"),
        CustomerCandidate(customer_id=2, display_name="Ramesha", phonetic_key="RMS"),
    ]
    res = match_customer_name("Ramesh", candidates)
    assert res.status == "near"
    assert len(res.candidates) == 2
