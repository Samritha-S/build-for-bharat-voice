"""Transliteration (9 Indic scripts -> Latin) and script-agnostic phonetic key generation."""

import re

# Devanagari independent vowels, matras, consonants (Hindi + Marathi)
_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ॲ": "e",
}
_DEV_MATRAS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u",
    "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
    "ं": "n", "ँ": "n", "ः": "h",
}
_DEV_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "फ़": "f",
    "ड़": "d", "ढ़": "dh",
}

# Tamil
_TAM_VOWELS = {
    "அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo",
    "எ": "e", "ஏ": "e", "ஐ": "ai", "ஒ": "o", "ஓ": "o", "ஔ": "au",
}
_TAM_MATRAS = {
    "ா": "a", "ி": "i", "ீ": "i", "ு": "u", "ூ": "u",
    "ெ": "e", "ே": "e", "ை": "ai", "ொ": "o", "ோ": "o", "ௌ": "au",
    "ஂ": "m",
}
_TAM_CONSONANTS = {
    "க": "k", "ங": "n", "ச": "s", "ஜ": "j", "ஞ": "n",
    "ட": "t", "ண": "n", "த": "t", "ந": "n", "ன": "n",
    "ப": "p", "ம": "m", "ய": "y", "ர": "r", "ற": "r",
    "ல": "l", "ள": "l", "ழ": "l", "வ": "v",
    "ஷ": "sh", "ஸ": "s", "ஹ": "h",
}

# Bengali
_BEN_VOWELS = {
    "অ": "a", "আ": "aa", "ই": "i", "ঈ": "ee", "উ": "u", "ঊ": "oo",
    "ঋ": "ri", "এ": "e", "ঐ": "ai", "ও": "o", "ঔ": "au",
}
_BEN_MATRAS = {
    "া": "a", "ি": "i", "ী": "i", "ু": "u", "ূ": "u",
    "ৃ": "ri", "ে": "e", "ৈ": "ai", "ো": "o", "ৌ": "au",
    "ং": "n", "ঁ": "n", "ঃ": "h",
}
_BEN_CONSONANTS = {
    "ক": "k", "খ": "kh", "গ": "g", "ঘ": "gh", "ঙ": "n",
    "চ": "ch", "ছ": "chh", "জ": "j", "ঝ": "jh", "ঞ": "n",
    "ট": "t", "ঠ": "th", "ড": "d", "ঢ": "dh", "ণ": "n",
    "ত": "t", "থ": "th", "দ": "d", "ধ": "dh", "ন": "n",
    "প": "p", "ফ": "ph", "ব": "b", "ভ": "bh", "ম": "m",
    "য": "j", "র": "r", "ল": "l", "শ": "sh", "ষ": "sh", "স": "s", "হ": "h",
    "ড়": "r", "ঢ়": "rh", "য়": "y", "ৎ": "t",
}

# Gurmukhi (Punjabi)
_GUR_VOWELS = {
    "ਅ": "a", "ਆ": "aa", "ਇ": "i", "ਈ": "ee", "ਉ": "u", "ਊ": "oo",
    "ਏ": "e", "ਐ": "ai", "ਓ": "o", "ਔ": "au",
}
_GUR_MATRAS = {
    "ਾ": "a", "ਿ": "i", "ੀ": "i", "ੁ": "u", "ੂ": "u",
    "ੇ": "e", "ੈ": "ai", "ੋ": "o", "ੌ": "au",
    "ਂ": "n", "ੰ": "n", "ਃ": "h",
}
_GUR_CONSONANTS = {
    "ਕ": "k", "ਖ": "kh", "ਗ": "g", "ਘ": "gh", "ਙ": "n",
    "ਚ": "ch", "ਛ": "chh", "ਜ": "j", "ਝ": "jh", "ਞ": "n",
    "ਟ": "t", "ਠ": "th", "ਡ": "d", "ਢ": "dh", "ਣ": "n",
    "ਤ": "t", "ਥ": "th", "ਦ": "d", "ਧ": "dh", "ਨ": "n",
    "ਪ": "p", "ਫ": "ph", "ਬ": "b", "ਭ": "bh", "ਮ": "m",
    "ਯ": "y", "ਰ": "r", "ਲ": "l", "ਵ": "v", "ੜ": "r",
    "ਸ਼": "sh", "ਸ": "s", "ਹ": "h", "ਖ਼": "kh", "ਗ਼": "g", "ਜ਼": "z", "ਫ਼": "f", "ਲ਼": "l",
}

# Gujarati
_GUJ_VOWELS = {
    "અ": "a", "આ": "aa", "ઇ": "i", "ઈ": "ee", "ઉ": "u", "ઊ": "oo",
    "ઋ": "ri", "એ": "e", "ઐ": "ai", "ઓ": "o", "ઔ": "au", "ઑ": "o", "ઍ": "e",
}
_GUJ_MATRAS = {
    "ા": "a", "િ": "i", "ી": "i", "ુ": "u", "ૂ": "u",
    "ૃ": "ri", "ે": "e", "ૈ": "ai", "ો": "o", "ૌ": "au", "ૉ": "o", "ૅ": "e",
    "ં": "n", "ઁ": "n", "ઃ": "h",
}
_GUJ_CONSONANTS = {
    "ક": "k", "ખ": "kh", "ગ": "g", "ઘ": "gh", "ઙ": "n",
    "ચ": "ch", "છ": "chh", "જ": "j", "ઝ": "jh", "ઞ": "n",
    "ટ": "t", "ઠ": "th", "ડ": "d", "ઢ": "dh", "ણ": "n",
    "ત": "t", "થ": "th", "દ": "d", "ધ": "dh", "ન": "n",
    "પ": "p", "ફ": "ph", "બ": "b", "ભ": "bh", "મ": "m",
    "ય": "y", "ર": "r", "લ": "l", "ળ": "l", "વ": "v",
    "શ": "sh", "ષ": "sh", "સ": "s", "હ": "h",
}

# Odia
_ODI_VOWELS = {
    "ଅ": "a", "ଆ": "aa", "ଇ": "i", "ଈ": "ee", "ଉ": "u", "ଊ": "oo",
    "ଋ": "ri", "ଏ": "e", "ଐ": "ai", "ଓ": "o", "ଔ": "au",
}
_ODI_MATRAS = {
    "ା": "a", "ି": "i", "ୀ": "i", "ୁ": "u", "ୂ": "u",
    "ୃ": "ri", "େ": "e", "ୈ": "ai", "ୋ": "o", "ୌ": "au",
    "ଂ": "n", "ଁ": "n", "ଃ": "h",
}
_ODI_CONSONANTS = {
    "କ": "k", "ଖ": "kh", "ଗ": "g", "ଘ": "gh", "ଙ": "n",
    "ଚ": "ch", "ଛ": "chh", "ଜ": "j", "ଝ": "jh", "ଞ": "n",
    "ଟ": "t", "ଠ": "th", "ଡ": "d", "ଢ": "dh", "ଣ": "n",
    "ତ": "t", "ଥ": "th", "ଦ": "d", "ଧ": "dh", "ନ": "n",
    "ପ": "p", "ଫ": "ph", "ବ": "b", "ଭ": "bh", "ମ": "m",
    "ଯ": "y", "ୟ": "y", "ର": "r", "ଲ": "l", "ଳ": "l", "ଵ": "v", "ୱ": "v",
    "ଶ": "sh", "ଷ": "sh", "ସ": "s", "ହ": "h", "ଡ଼": "d", "ଢ଼": "dh",
}

# Telugu
_TEL_VOWELS = {
    "అ": "a", "ఆ": "aa", "ఇ": "i", "ఈ": "ee", "ఉ": "u", "ఊ": "oo",
    "ఋ": "ri", "ఎ": "e", "ఏ": "e", "ఐ": "ai", "ఒ": "o", "ఓ": "o", "ఔ": "au",
}
_TEL_MATRAS = {
    "ా": "a", "ి": "i", "ీ": "i", "ు": "u", "ూ": "u",
    "ృ": "ri", "ె": "e", "ే": "e", "ై": "ai", "ొ": "o", "ో": "o", "ౌ": "au",
    "ం": "n", "ఁ": "n", "ః": "h",
}
_TEL_CONSONANTS = {
    "క": "k", "ఖ": "kh", "గ": "g", "ఘ": "gh", "ఙ": "n",
    "చ": "ch", "ఛ": "chh", "జ": "j", "ఝ": "jh", "ఞ": "n",
    "ట": "t", "ఠ": "th", "డ": "d", "ఢ": "dh", "ణ": "n",
    "త": "t", "థ": "th", "ద": "d", "ధ": "dh", "న": "n",
    "ప": "p", "ఫ": "ph", "బ": "b", "భ": "bh", "మ": "m",
    "య": "y", "ర": "r", "ఱ": "r", "ల": "l", "ళ": "l", "వ": "v",
    "శ": "sh", "ష": "sh", "స": "s", "హ": "h",
}

# Kannada
_KAN_VOWELS = {
    "ಅ": "a", "ಆ": "aa", "ಇ": "i", "ಈ": "ee", "ಉ": "u", "ಊ": "oo",
    "ಋ": "ri", "ಎ": "e", "ಏ": "e", "ಐ": "ai", "ಒ": "o", "ಓ": "o", "ಔ": "au",
}
_KAN_MATRAS = {
    "ಾ": "a", "ಿ": "i", "ೀ": "i", "ು": "u", "ೂ": "u",
    "ೃ": "ri", "ೆ": "e", "ೇ": "e", "ೈ": "ai", "ೊ": "o", "ೋ": "o", "ೌ": "au",
    "ಂ": "n", "ಃ": "h",
}
_KAN_CONSONANTS = {
    "ಕ": "k", "ಖ": "kh", "ಗ": "g", "ಘ": "gh", "ಙ": "n",
    "ಚ": "ch", "ಛ": "chh", "ಜ": "j", "ಝ": "jh", "ಞ": "n",
    "ಟ": "t", "ಠ": "th", "ಡ": "d", "ಢ": "dh", "ಣ": "n",
    "ತ": "t", "ಥ": "th", "ದ": "d", "ಧ": "dh", "ನ": "n",
    "ಪ": "p", "ಫ": "ph", "ಬ": "b", "ಭ": "bh", "ಮ": "m",
    "ಯ": "y", "ರ": "r", "ಱ": "r", "ಲ": "l", "ಳ": "l", "ವ": "v",
    "ಶ": "sh", "ಷ": "sh", "ಸ": "s", "ಹ": "h",
}

# Malayalam
_MAL_VOWELS = {
    "അ": "a", "ആ": "aa", "ഇ": "i", "ഈ": "ee", "ഉ": "u", "ഊ": "oo",
    "ഋ": "ri", "എ": "e", "ഏ": "e", "ഐ": "ai", "ഒ": "o", "ഓ": "o", "ഔ": "au",
}
_MAL_MATRAS = {
    "ാ": "a", "ി": "i", "ീ": "i", "ു": "u", "ൂ": "u",
    "ൃ": "ri", "െ": "e", "േ": "e", "ൈ": "ai", "ൊ": "o", "ോ": "o", "ൌ": "au", "ൗ": "au",
    "ം": "m", "ഃ": "h",
}
_MAL_CONSONANTS = {
    "ക": "k", "ഖ": "kh", "ഗ": "g", "ഘ": "gh", "ങ": "n",
    "ച": "ch", "ഛ": "chh", "ജ": "j", "ഝ": "jh", "ഞ": "n",
    "ട": "t", "ഠ": "th", "ഡ": "d", "ഢ": "dh", "ണ": "n",
    "ത": "t", "ഥ": "th", "ദ": "d", "ധ": "dh", "ന": "n", "ഩ": "n",
    "പ": "p", "ഫ": "ph", "ബ": "b", "ഭ": "bh", "മ": "m",
    "യ": "y", "ര": "r", "റ": "r", "ല": "l", "ള": "l", "ഴ": "l", "വ": "v",
    "ശ": "sh", "ഷ": "sh", "സ": "s", "ഹ": "h",
    "ൺ": "n", "ൻ": "n", "ർ": "r", "ൽ": "l", "ൾ": "l", "ൿ": "k",
}

_ALL_VOWELS: dict[str, str] = {}
_ALL_MATRAS: dict[str, str] = {}
_ALL_CONSONANTS: dict[str, str] = {}
for _v in (_DEV_VOWELS, _TAM_VOWELS, _BEN_VOWELS, _GUR_VOWELS, _GUJ_VOWELS, _ODI_VOWELS, _TEL_VOWELS, _KAN_VOWELS, _MAL_VOWELS):
    _ALL_VOWELS.update(_v)
for _m in (_DEV_MATRAS, _TAM_MATRAS, _BEN_MATRAS, _GUR_MATRAS, _GUJ_MATRAS, _ODI_MATRAS, _TEL_MATRAS, _KAN_MATRAS, _MAL_MATRAS):
    _ALL_MATRAS.update(_m)
for _c in (_DEV_CONSONANTS, _TAM_CONSONANTS, _BEN_CONSONANTS, _GUR_CONSONANTS, _GUJ_CONSONANTS, _ODI_CONSONANTS, _TEL_CONSONANTS, _KAN_CONSONANTS, _MAL_CONSONANTS):
    _ALL_CONSONANTS.update(_c)

_VIRAMAS = {"्", "்", "্", "੍", "્", "୍", "్", "್", "്"}
_NUKTAS = {"़", "়", "਼", "઼", "଼"}
_GUR_ADDAK = "ੱ"


def transliterate_to_latin(text: str) -> str:
    """Transliterate Indic scripts (Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam) to approximate Latin."""
    if not text:
        return ""

    out: list[str] = []
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]

        if ch == _GUR_ADDAK:
            i += 1
            continue

        # Handle consonant + nukta combinations (e.g., ज़, फ़, ড়, ਖ਼)
        if i + 1 < n and text[i + 1] in _NUKTAS and (ch + text[i + 1]) in _ALL_CONSONANTS:
            cons = _ALL_CONSONANTS[ch + text[i + 1]]
            i += 2
            if i < n and text[i] in _VIRAMAS:
                out.append(cons)
                i += 1
            elif i < n and text[i] in _ALL_MATRAS:
                out.append(cons)
            elif i < n and not text[i].isspace():
                out.append(cons + "a")
            else:
                out.append(cons)
            continue

        if ch in _ALL_VOWELS:
            out.append(_ALL_VOWELS[ch])
            i += 1
        elif ch in _ALL_MATRAS:
            out.append(_ALL_MATRAS[ch])
            i += 1
        elif ch in _ALL_CONSONANTS:
            cons = _ALL_CONSONANTS[ch]
            i += 1
            if i < n and text[i] in _VIRAMAS:
                out.append(cons)
                i += 1
            elif i < n and text[i] in _ALL_MATRAS:
                out.append(cons)
            elif i < n and not text[i].isspace():
                out.append(cons + "a")
            else:
                # Drop inherent schwa 'a' at end of word
                out.append(cons)
        elif ch in _NUKTAS or ch in _VIRAMAS:
            i += 1
        else:
            out.append(ch)
            i += 1

    return "".join(out)


def phonetic_key(name: str) -> str:
    """Compute a script-agnostic phonetic key for a customer or supplier name.

    Works consistently across Latin and all 9 Phase 1 Indic scripts.
    """
    if not name or not name.strip():
        return ""

    latin = transliterate_to_latin(name).lower()
    latin = re.sub(r"[^a-z]", "", latin)
    if not latin:
        return ""

    # Map Latin 'zh' (Tamil ழ / Malayalam ഴ transliteration) to 'l' before 'z' -> 's'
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
