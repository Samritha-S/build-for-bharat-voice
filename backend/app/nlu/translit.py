"""Transliteration (Devanagari & Tamil -> Latin) and phonetic key generation."""

import re

# Devanagari independent vowels
_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
}

# Devanagari vowel matras (dependent signs)
_DEV_MATRAS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u",
    "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ं": "n", "ँ": "n", "ः": "h",
}

# Devanagari consonants (inherent 'a' handled during word scan)
_DEV_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "फ़": "f",
    "ड़": "d", "ढ़": "dh",
}

_DEV_VIRAMA = "्"
_DEV_NUKTA = "़"

# Tamil independent vowels
_TAM_VOWELS = {
    "அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo",
    "எ": "e", "ஏ": "e", "ஐ": "ai", "ஒ": "o", "ஓ": "o", "ஔ": "au",
}

# Tamil vowel signs (dependent)
_TAM_MATRAS = {
    "ா": "a", "ி": "i", "ீ": "i", "ு": "u", "ூ": "u",
    "ெ": "e", "ே": "e", "ை": "ai", "ொ": "o", "ோ": "o", "ௌ": "au",
    "ஂ": "m",
}

# Tamil consonants (inherent 'a' dropped at end of word or before pulli/matra)
_TAM_CONSONANTS = {
    "க": "k", "ங": "n", "ச": "s", "ஜ": "j", "ஞ": "n",
    "ட": "t", "ண": "n", "த": "t", "ந": "n", "ன": "n",
    "ப": "p", "ம": "m", "ய": "y", "ர": "r", "ற": "r",
    "ல": "l", "ள": "l", "ழ": "l", "வ": "v",
    "ஷ": "sh", "ஸ": "s", "ஹ": "h",
}

_TAM_PULLI = "்"


def transliterate_to_latin(text: str) -> str:
    """Transliterate Devanagari and Tamil characters in `text` to approximate Latin."""
    if not text:
        return ""

    out: list[str] = []
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]

        # Handle Devanagari nukta combinations (e.g., ज़, फ़)
        if i + 1 < n and text[i + 1] == _DEV_NUKTA and (ch + _DEV_NUKTA) in _DEV_CONSONANTS:
            cons = _DEV_CONSONANTS[ch + _DEV_NUKTA]
            i += 2
            if i < n and text[i] == _DEV_VIRAMA:
                out.append(cons)
                i += 1
            elif i < n and text[i] in _DEV_MATRAS:
                out.append(cons)
            elif i < n and not text[i].isspace():
                out.append(cons + "a")
            else:
                out.append(cons)
            continue

        if ch in _DEV_VOWELS:
            out.append(_DEV_VOWELS[ch])
            i += 1
        elif ch in _DEV_MATRAS:
            out.append(_DEV_MATRAS[ch])
            i += 1
        elif ch in _DEV_CONSONANTS:
            cons = _DEV_CONSONANTS[ch]
            i += 1
            if i < n and text[i] == _DEV_VIRAMA:
                out.append(cons)
                i += 1
            elif i < n and text[i] in _DEV_MATRAS:
                out.append(cons)
            elif i < n and not text[i].isspace():
                out.append(cons + "a")
            else:
                # Drop inherent schwa 'a' at end of word
                out.append(cons)
        elif ch in _TAM_VOWELS:
            out.append(_TAM_VOWELS[ch])
            i += 1
        elif ch in _TAM_MATRAS:
            out.append(_TAM_MATRAS[ch])
            i += 1
        elif ch in _TAM_CONSONANTS:
            cons = _TAM_CONSONANTS[ch]
            i += 1
            if i < n and text[i] == _TAM_PULLI:
                out.append(cons)
                i += 1
            elif i < n and text[i] in _TAM_MATRAS:
                out.append(cons)
            elif i < n and not text[i].isspace():
                out.append(cons + "a")
            else:
                out.append(cons)
        else:
            out.append(ch)
            i += 1

    return "".join(out)


def phonetic_key(name: str) -> str:
    """Compute a script-agnostic phonetic key for a customer name.

    Rules from design.md 6.5 & tolerance extensions:
    1. Transliterate Devanagari and Tamil to Latin (Tamil ந்/ன் -> n, ழ்/ல்/ள் -> l).
    2. Lowercase; map zh -> l; replace sh, ch, z with s.
    3. Collapse vowel digraphs (oo -> u, aa -> a, ee -> i) and repeated letters (rr, tt, kk).
    4. Drop 'h' after a consonant (th/t/d -> T).
    5. Remove all vowels except a leading one.
    6. Collapse consonant classes: k/g/q/c->K, t/d->T, p/b/f->P (rb/rp -> RP), v/w->V.
    7. Collapse repeated adjacent letters.
    """
    if not name or not name.strip():
        return ""

    latin = transliterate_to_latin(name).lower()
    latin = re.sub(r"[^a-z]", "", latin)
    if not latin:
        return ""

    # Map Latin 'zh' (Tamil ழ transliteration) to 'l' before 'z' -> 's'
    latin = latin.replace("zh", "l")
    latin = latin.replace("sh", "s").replace("ch", "s").replace("z", "s")

    # Collapse long vowel digraphs so leading vowels compare equal (aa/a, ee/i, oo/u)
    latin = latin.replace("oo", "u").replace("aa", "a").replace("ee", "i")

    # Collapse doubled letters (e.g., rr, tt, kk) before and after h-dropping
    latin = re.sub(r"([a-z])\1+", r"\1", latin)
    latin = re.sub(r"([bcdfgjklmnpqrstvwxyz])h", r"\1", latin)
    latin = re.sub(r"([a-z])\1+", r"\1", latin)

    vowels = set("aeiou")
    class_map = {
        "k": "K", "g": "K", "q": "K", "c": "K",
        "t": "T", "d": "T",
        "p": "P", "b": "P", "f": "P",
        "v": "V", "w": "V",
    }

    chars: list[str] = []
    for idx, ch in enumerate(latin):
        if ch in vowels:
            if idx == 0:
                chars.append(ch.upper())
            continue
        mapped = class_map.get(ch, ch.upper())
        if not chars or chars[-1] != mapped:
            chars.append(mapped)

    return "".join(chars)
