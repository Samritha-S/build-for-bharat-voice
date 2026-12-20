"""Authoritative central language and capability registry for Voice Khata.

All backend modules (schemas, config, STT/TTS providers, NLU lexicons/parsers,
and API routes) derive supported languages, provider mappings, and independent
capability readiness from this single source of truth.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

ReadinessStatus = Literal["verified", "beta", "candidate", "unsupported", "requires_testing"]

_UI_READY_STATUSES = {"verified", "beta"}
_NLU_READY_STATUSES = {"verified", "beta"}
_STT_READY_STATUSES = {"verified", "beta", "candidate", "requires_testing"}
_TTS_READY_STATUSES = {"verified", "beta", "requires_testing"}

SARVAM_STT_MODES = ("transcribe", "codemix", "translate", "verbatim", "translit")


@dataclass(frozen=True)
class LanguageEntry:
    """Capability-based metadata for one language supported or planned in KHATA."""

    code: str
    native_name: str
    english_name: str
    html_lang: str
    browser_lang: str
    script: str
    direction: Literal["ltr", "rtl"]
    phase: int
    locale_file: str | None
    lexicon_file: str | None
    stt_provider: str
    stt_model: str
    stt_default_mode: str
    stt_rest_code: str
    stt_realtime_code: str
    tts_provider: str | None
    tts_model: str | None
    tts_speaker_env: str | None
    tts_default_speaker: str | None
    elevenlabs_voice_env: str | None
    capabilities: dict[str, ReadinessStatus]
    verification_status: ReadinessStatus
    notes: str = ""
    aliases: tuple[str, ...] = ()
    elevenlabs_stt_code: str | None = None
    elevenlabs_stt_verified: bool = False


LANGUAGE_REGISTRY: tuple[LanguageEntry, ...] = (
    # ---------------- Phase 1: 11 Fully Supported / Localised Languages ----------------
    LanguageEntry(
        code="en-IN",
        native_name="English",
        english_name="English (India)",
        html_lang="en",
        browser_lang="en-IN",
        script="Latin",
        direction="ltr",
        phase=1,
        locale_file="/locales/en.json?v=19",
        lexicon_file="en.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="en-IN",
        stt_realtime_code="en-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_EN",
        tts_default_speaker="simran_en_customer",
        elevenlabs_voice_env="ELEVENLABS_VOICE_EN",
        capabilities={
            "ui": "verified",
            "stt": "verified",
            "tts": "verified",
            "nlu": "verified",
            "offline_stt": "requires_testing",
        },
        verification_status="verified",
        notes="Reference catalogue; supports English & Indian retail code-mixing.",
        aliases=("en",),
        elevenlabs_stt_code="eng",
        elevenlabs_stt_verified=True,
    ),
    LanguageEntry(
        code="hi-IN",
        native_name="हिन्दी",
        english_name="Hindi",
        html_lang="hi",
        browser_lang="hi-IN",
        script="Devanagari",
        direction="ltr",
        phase=1,
        locale_file="/locales/hi.json?v=19",
        lexicon_file="hi.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="hi-IN",
        stt_realtime_code="hi-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_HI",
        tts_default_speaker="kavya_hi_conversational",
        elevenlabs_voice_env="ELEVENLABS_VOICE_HI",
        capabilities={
            "ui": "verified",
            "stt": "verified",
            "tts": "verified",
            "nlu": "verified",
            "offline_stt": "requires_testing",
        },
        verification_status="verified",
        notes="Devanagari & Hinglish NLU verified.",
        aliases=("hi",),
        elevenlabs_stt_code="hin",
        elevenlabs_stt_verified=True,
    ),
    LanguageEntry(
        code="bn-IN",
        native_name="বাংলা",
        english_name="Bengali",
        html_lang="bn",
        browser_lang="bn-IN",
        script="Bengali",
        direction="ltr",
        phase=1,
        locale_file="/locales/bn.json?v=19",
        lexicon_file="bn.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="bn-IN",
        stt_realtime_code="bn-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_BN",
        tts_default_speaker="roopa_bn_conversational",
        elevenlabs_voice_env="ELEVENLABS_VOICE_BN",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "verified",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="UI & NLU lexicon complete; awaits native reviewer sign-off. Scribe STT spells spelled-out words (e.g. দুইশ) cleanly only with Sarvam digits.",
        aliases=("bn",),
        elevenlabs_stt_code="ben",
        elevenlabs_stt_verified=False,
    ),
    LanguageEntry(
        code="gu-IN",
        native_name="ગુજરાતી",
        english_name="Gujarati",
        html_lang="gu",
        browser_lang="gu-IN",
        script="Gujarati",
        direction="ltr",
        phase=1,
        locale_file="/locales/gu.json?v=19",
        lexicon_file="gu.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="gu-IN",
        stt_realtime_code="gu-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_GU",
        tts_default_speaker="pooja_gu_conversational",
        elevenlabs_voice_env="ELEVENLABS_VOICE_GU",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "verified",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="UI & NLU lexicon complete; awaits native reviewer sign-off. Scribe STT disabled pending spelled number normalisation.",
        aliases=("gu",),
        elevenlabs_stt_code="guj",
        elevenlabs_stt_verified=False,
    ),
    LanguageEntry(
        code="kn-IN",
        native_name="ಕನ್ನಡ",
        english_name="Kannada",
        html_lang="kn",
        browser_lang="kn-IN",
        script="Kannada",
        direction="ltr",
        phase=1,
        locale_file="/locales/kn.json?v=19",
        lexicon_file="kn.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="kn-IN",
        stt_realtime_code="kn-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_KN",
        tts_default_speaker="chaitra_kn_conversation",
        elevenlabs_voice_env="ELEVENLABS_VOICE_KN",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "verified",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="UI & NLU lexicon complete; awaits native reviewer sign-off. ElevenLabs Scribe STT disabled (live test produced wrong Tamil script for kn-IN).",
        aliases=("kn",),
        elevenlabs_stt_code="kan",
        elevenlabs_stt_verified=False,
    ),
    LanguageEntry(
        code="ml-IN",
        native_name="മലയാളം",
        english_name="Malayalam",
        html_lang="ml",
        browser_lang="ml-IN",
        script="Malayalam",
        direction="ltr",
        phase=1,
        locale_file="/locales/ml.json?v=19",
        lexicon_file="ml.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="ml-IN",
        stt_realtime_code="ml-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_ML",
        tts_default_speaker="kavya_hi_conversational",
        elevenlabs_voice_env="ELEVENLABS_VOICE_ML",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "beta",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="UI & NLU lexicon complete; uses verified cross-lingual bulbul:v4-flash compatible persona kavya_hi_conversational.",
        aliases=("ml",),
        elevenlabs_stt_code="mal",
        elevenlabs_stt_verified=False,
    ),
    LanguageEntry(
        code="mr-IN",
        native_name="मराठी",
        english_name="Marathi",
        html_lang="mr",
        browser_lang="mr-IN",
        script="Devanagari",
        direction="ltr",
        phase=1,
        locale_file="/locales/mr.json?v=19",
        lexicon_file="mr.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="mr-IN",
        stt_realtime_code="mr-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_MR",
        tts_default_speaker="ishita_mr_conversational",
        elevenlabs_voice_env="ELEVENLABS_VOICE_MR",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "verified",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="Shares self-hosted Devanagari fonts; awaits native reviewer sign-off.",
        aliases=("mr",),
        elevenlabs_stt_code="mar",
        elevenlabs_stt_verified=True,
    ),
    LanguageEntry(
        code="od-IN",
        native_name="ଓଡ଼ିଆ",
        english_name="Odia",
        html_lang="or",
        browser_lang="or-IN",
        script="Odia",
        direction="ltr",
        phase=1,
        locale_file="/locales/od.json?v=19",
        lexicon_file="od.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="od-IN",
        stt_realtime_code="or-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_OD",
        tts_default_speaker="roopa_bn_conversational",
        elevenlabs_voice_env="ELEVENLABS_VOICE_OD",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "beta",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="Canonical Sarvam REST code od-IN; browser Intl/Speech & realtime map to or-IN; uses verified compatible persona roopa_bn_conversational.",
        aliases=("or-IN", "or", "od"),
        elevenlabs_stt_code="ori",
        elevenlabs_stt_verified=True,
    ),
    LanguageEntry(
        code="pa-IN",
        native_name="ਪੰਜਾਬੀ",
        english_name="Punjabi",
        html_lang="pa",
        browser_lang="pa-IN",
        script="Gurmukhi",
        direction="ltr",
        phase=1,
        locale_file="/locales/pa.json?v=19",
        lexicon_file="pa.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="pa-IN",
        stt_realtime_code="pa-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_PA",
        tts_default_speaker="anand_pa_customer",
        elevenlabs_voice_env="ELEVENLABS_VOICE_PA",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "verified",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="Gurmukhi script UI & NLU lexicon complete; awaits native reviewer sign-off.",
        aliases=("pa",),
        elevenlabs_stt_code="pan",
        elevenlabs_stt_verified=True,
    ),
    LanguageEntry(
        code="ta-IN",
        native_name="தமிழ்",
        english_name="Tamil",
        html_lang="ta",
        browser_lang="ta-IN",
        script="Tamil",
        direction="ltr",
        phase=1,
        locale_file="/locales/ta.json?v=19",
        lexicon_file="ta.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="ta-IN",
        stt_realtime_code="ta-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_TA",
        tts_default_speaker="gokul_ta_narration",
        elevenlabs_voice_env="ELEVENLABS_VOICE_TA",
        capabilities={
            "ui": "verified",
            "stt": "verified",
            "tts": "verified",
            "nlu": "verified",
            "offline_stt": "requires_testing",
        },
        verification_status="verified",
        notes="Tamil & Tanglish NLU with case-suffix stripping verified.",
        aliases=("ta",),
        elevenlabs_stt_code="tam",
        elevenlabs_stt_verified=True,
    ),
    LanguageEntry(
        code="te-IN",
        native_name="తెలుగు",
        english_name="Telugu",
        html_lang="te",
        browser_lang="te-IN",
        script="Telugu",
        direction="ltr",
        phase=1,
        locale_file="/locales/te.json?v=19",
        lexicon_file="te.json",
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="te-IN",
        stt_realtime_code="te-IN",
        tts_provider="sarvam",
        tts_model="bulbul:v4-flash",
        tts_speaker_env="SARVAM_TTS_SPEAKER_TE",
        tts_default_speaker="kavitha_te_conversation",
        elevenlabs_voice_env="ELEVENLABS_VOICE_TE",
        capabilities={
            "ui": "beta",
            "stt": "verified",
            "tts": "verified",
            "nlu": "beta",
            "offline_stt": "unsupported",
        },
        verification_status="beta",
        notes="UI & NLU lexicon complete; awaits native reviewer sign-off.",
        aliases=("te",),
        elevenlabs_stt_code="tel",
        elevenlabs_stt_verified=True,
    ),
    # ---------------- Phase 2: 12 Candidate Saaras v4 Languages ----------------
    LanguageEntry(
        code="as-IN",
        native_name="অসমীয়া",
        english_name="Assamese",
        html_lang="as",
        browser_lang="as-IN",
        script="Bengali-Assamese",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="as-IN",
        stt_realtime_code="as-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Needs Assamese UI locale, NLU lexicon, and TTS support verification.",
        aliases=("as",),
    ),
    LanguageEntry(
        code="ur-IN",
        native_name="اردو",
        english_name="Urdu",
        html_lang="ur",
        browser_lang="ur-IN",
        script="Perso-Arabic",
        direction="rtl",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="ur-IN",
        stt_realtime_code="ur-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Requires RTL layout audit, Nastaliq/Naskh font support, UI locale, NLU lexicon, and TTS verification.",
        aliases=("ur",),
    ),
    LanguageEntry(
        code="ne-IN",
        native_name="नेपाली",
        english_name="Nepali",
        html_lang="ne",
        browser_lang="ne-IN",
        script="Devanagari",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="ne-IN",
        stt_realtime_code="ne-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Devanagari fonts already present; needs Nepali UI locale, NLU lexicon, and TTS.",
        aliases=("ne",),
    ),
    LanguageEntry(
        code="kok-IN",
        native_name="कोंकणी",
        english_name="Konkani",
        html_lang="kok",
        browser_lang="kok-IN",
        script="Devanagari",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="kok-IN",
        stt_realtime_code="kok-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Devanagari fonts already present; needs Konkani UI locale, NLU lexicon, and TTS.",
        aliases=("kok",),
    ),
    LanguageEntry(
        code="ks-IN",
        native_name="کٲشُر",
        english_name="Kashmiri",
        html_lang="ks",
        browser_lang="ks-IN",
        script="Perso-Arabic",
        direction="rtl",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="ks-IN",
        stt_realtime_code="ks-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Requires RTL layout, Perso-Arabic font shaping, UI locale, NLU lexicon, and TTS.",
        aliases=("ks",),
    ),
    LanguageEntry(
        code="sd-IN",
        native_name="سنڌي",
        english_name="Sindhi",
        html_lang="sd",
        browser_lang="sd-IN",
        script="Perso-Arabic",
        direction="rtl",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="sd-IN",
        stt_realtime_code="sd-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Requires RTL layout, Arabic-Sindhi font support, UI locale, NLU lexicon, and TTS.",
        aliases=("sd",),
    ),
    LanguageEntry(
        code="sa-IN",
        native_name="संस्कृतम्",
        english_name="Sanskrit",
        html_lang="sa",
        browser_lang="sa-IN",
        script="Devanagari",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="sa-IN",
        stt_realtime_code="sa-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Devanagari fonts already present; needs Sanskrit UI locale, NLU lexicon, and TTS.",
        aliases=("sa",),
    ),
    LanguageEntry(
        code="sat-IN",
        native_name="ᱥᱟᱱᱛᱟᱲᱤ",
        english_name="Santali",
        html_lang="sat",
        browser_lang="sat-IN",
        script="Ol Chiki",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="sat-IN",
        stt_realtime_code="sat-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Requires Ol Chiki font support, UI locale, NLU lexicon, and TTS.",
        aliases=("sat",),
    ),
    LanguageEntry(
        code="mni-IN",
        native_name="ꯃꯩꯇꯩꯂꯣꯟ",
        english_name="Manipuri",
        html_lang="mni",
        browser_lang="mni-IN",
        script="Meetei Mayek",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="mni-IN",
        stt_realtime_code="mni-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Requires Meetei Mayek font support, UI locale, NLU lexicon, and TTS.",
        aliases=("mni",),
    ),
    LanguageEntry(
        code="brx-IN",
        native_name="बड़ो",
        english_name="Bodo",
        html_lang="brx",
        browser_lang="brx-IN",
        script="Devanagari",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="brx-IN",
        stt_realtime_code="brx-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Devanagari fonts already present; needs Bodo UI locale, NLU lexicon, and TTS.",
        aliases=("brx",),
    ),
    LanguageEntry(
        code="mai-IN",
        native_name="मैथिली",
        english_name="Maithili",
        html_lang="mai",
        browser_lang="mai-IN",
        script="Devanagari",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="mai-IN",
        stt_realtime_code="mai-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Devanagari fonts already present; needs Maithili UI locale, NLU lexicon, and TTS.",
        aliases=("mai",),
    ),
    LanguageEntry(
        code="doi-IN",
        native_name="डोगरी",
        english_name="Dogri",
        html_lang="doi",
        browser_lang="doi-IN",
        script="Devanagari",
        direction="ltr",
        phase=2,
        locale_file=None,
        lexicon_file=None,
        stt_provider="sarvam",
        stt_model="saaras:v4",
        stt_default_mode="transcribe",
        stt_rest_code="doi-IN",
        stt_realtime_code="doi-IN",
        tts_provider=None,
        tts_model=None,
        tts_speaker_env=None,
        tts_default_speaker=None,
        elevenlabs_voice_env=None,
        capabilities={
            "ui": "unsupported",
            "stt": "candidate",
            "tts": "unsupported",
            "nlu": "unsupported",
            "offline_stt": "unsupported",
        },
        verification_status="candidate",
        notes="Devanagari fonts already present; needs Dogri UI locale, NLU lexicon, and TTS.",
        aliases=("doi",),
    ),
)

_BY_CODE: dict[str, LanguageEntry] = {entry.code: entry for entry in LANGUAGE_REGISTRY}
_ALIAS_MAP: dict[str, str] = {}
for _entry in LANGUAGE_REGISTRY:
    _ALIAS_MAP[_entry.code.lower()] = _entry.code
    for _alias in _entry.aliases:
        _ALIAS_MAP[_alias.lower()] = _entry.code


def get_language_entry(code: str | None) -> LanguageEntry | None:
    """Return LanguageEntry for canonical or alias code, or None."""
    if not code or not isinstance(code, str):
        return None
    cleaned = code.strip().replace("_", "-")
    canonical = _ALIAS_MAP.get(cleaned.lower())
    return _BY_CODE.get(canonical) if canonical else None


def normalize_language_code(code: str | None, *, allow_unknown: bool = False) -> str:
    """Normalize a language tag or alias to canonical KHATA code; raise ValueError if invalid."""
    if not code or not isinstance(code, str):
        raise ValueError("Language code must be a non-empty string.")
    cleaned = code.strip().replace("_", "-")
    if allow_unknown and cleaned.lower() == "unknown":
        return "unknown"
    entry = get_language_entry(cleaned)
    if entry is None:
        raise ValueError(f"Unsupported language code: {code!r}")
    return entry.code


def get_phase1_codes() -> tuple[str, ...]:
    """Return all Phase 1 active KHATA language codes."""
    return tuple(e.code for e in LANGUAGE_REGISTRY if e.phase == 1)


def get_all_registered_codes() -> tuple[str, ...]:
    """Return all registered Phase 1 and Phase 2 language codes."""
    return tuple(e.code for e in LANGUAGE_REGISTRY)


def get_ui_enabled_codes() -> tuple[str, ...]:
    """Return language codes with UI localization enabled."""
    return tuple(
        e.code
        for e in LANGUAGE_REGISTRY
        if e.capabilities.get("ui") in _UI_READY_STATUSES and e.locale_file
    )


def get_nlu_supported_codes() -> tuple[str, ...]:
    """Return language codes supported by KHATA NLU lexicons and parsers."""
    return tuple(
        e.code
        for e in LANGUAGE_REGISTRY
        if e.capabilities.get("nlu") in _NLU_READY_STATUSES and e.lexicon_file
    )


def get_stt_supported_codes() -> tuple[str, ...]:
    """Return language codes supported by the configured STT provider."""
    return tuple(
        e.code
        for e in LANGUAGE_REGISTRY
        if e.capabilities.get("stt") in _STT_READY_STATUSES
    )


def get_elevenlabs_stt_code(code: str | None) -> str | None:
    """Return verified ISO-639-3 code for ElevenLabs Scribe STT, or None if unverified."""
    if not code or not isinstance(code, str):
        return None
    entry = get_language_entry(code)
    if entry and entry.elevenlabs_stt_verified and entry.elevenlabs_stt_code:
        return entry.elevenlabs_stt_code
    return None


def get_elevenlabs_stt_supported_codes() -> tuple[str, ...]:
    """Return canonical BCP-47 language codes verified for ElevenLabs Scribe STT fallback."""
    return tuple(
        e.code
        for e in LANGUAGE_REGISTRY
        if e.elevenlabs_stt_verified and e.elevenlabs_stt_code
    )


def map_iso639_3_to_bcp47(iso_code: str | None) -> str | None:
    """Map an ISO-639-3 code returned by ElevenLabs Scribe back to KHATA BCP-47 code."""
    if not iso_code or not isinstance(iso_code, str):
        return None
    cleaned = iso_code.strip().lower()
    for entry in LANGUAGE_REGISTRY:
        if entry.elevenlabs_stt_code and entry.elevenlabs_stt_code.lower() == cleaned:
            return entry.code
    return None


def get_tts_supported_codes(provider: str | None = None) -> tuple[str, ...]:
    """Return language codes supported for TTS (optionally filtered by provider)."""
    if provider == "elevenlabs":
        from app.config import get_elevenlabs_voice_id

        return tuple(
            e.code
            for e in LANGUAGE_REGISTRY
            if e.phase == 1 and bool(get_elevenlabs_voice_id(e.code))
        )
    return tuple(
        e.code
        for e in LANGUAGE_REGISTRY
        if e.tts_provider is not None and e.capabilities.get("tts") in _TTS_READY_STATUSES
    )


def validate_khata_language(code: str) -> str:
    """Validate that `code` is an active Phase 1 KHATA language."""
    canonical = normalize_language_code(code)
    entry = _BY_CODE[canonical]
    if entry.phase != 1 or entry.capabilities.get("ui") not in _UI_READY_STATUSES:
        raise ValueError(
            f"Language {canonical!r} is not yet enabled for KHATA UI/NLU transactions."
        )
    return canonical


def validate_stt_language(code: str) -> str:
    """Validate that `code` is supported by Sarvam Saaras v4 STT (or 'unknown')."""
    canonical = normalize_language_code(code, allow_unknown=True)
    if canonical == "unknown":
        return "unknown"
    entry = _BY_CODE[canonical]
    if entry.capabilities.get("stt") not in _STT_READY_STATUSES:
        raise ValueError(f"STT is not supported for language {canonical!r}.")
    return canonical


def validate_tts_language(code: str, provider: str | None = None) -> str:
    """Validate that `code` is supported by the resolved TTS provider."""
    canonical = normalize_language_code(code)
    entry = _BY_CODE[canonical]
    if entry.tts_provider is None or entry.capabilities.get("tts") not in _TTS_READY_STATUSES:
        raise ValueError(f"TTS is not available for language {canonical!r}.")
    if provider == "elevenlabs":
        from app.config import get_elevenlabs_voice_id

        if not get_elevenlabs_voice_id(canonical):
            raise ValueError(
                f"No ElevenLabs voice ID configured for language {canonical!r}."
            )
    return canonical


def resolve_provider_language_code(
    code: str,
    *,
    provider: str = "sarvam",
    endpoint: str = "rest",
) -> str:
    """Resolve endpoint-specific provider language tag (e.g. Odia od-IN vs or-IN)."""
    canonical = normalize_language_code(code, allow_unknown=True)
    if canonical == "unknown":
        return "unknown"
    entry = _BY_CODE[canonical]
    if provider == "sarvam":
        if endpoint in {"realtime", "ws", "websocket"}:
            return entry.stt_realtime_code
        return entry.stt_rest_code
    if provider == "browser":
        return entry.browser_lang
    return entry.code


def build_language_catalogue() -> list[dict[str, Any]]:
    """Build secret-free language & capability catalogue for the frontend."""
    from app.config import (
        get_elevenlabs_api_key,
        get_elevenlabs_model_id,
        get_elevenlabs_voice_id,
        get_sarvam_api_key,
        get_sarvam_stt_model,
        get_sarvam_tts_model,
        get_sarvam_tts_speaker,
        get_tts_provider,
    )

    sarvam_ready = bool(get_sarvam_api_key())
    eleven_ready = bool(get_elevenlabs_api_key())
    pref_tts = get_tts_provider()
    stt_model = get_sarvam_stt_model()
    sarvam_tts_model = get_sarvam_tts_model()
    eleven_model = get_elevenlabs_model_id()

    catalogue: list[dict[str, Any]] = []
    for entry in LANGUAGE_REGISTRY:
        caps = dict(entry.capabilities)
        ui_ready = caps["ui"] in _UI_READY_STATUSES

        # Determine effective runtime TTS provider without leaking API keys
        eleven_voice_configured = bool(get_elevenlabs_voice_id(entry.code)) if entry.phase == 1 else False
        active_tts_provider: str | None = None
        active_tts_model: str | None = None
        active_speaker: str | None = None

        if entry.phase == 1:
            if pref_tts == "elevenlabs" and eleven_ready and eleven_voice_configured:
                active_tts_provider = "elevenlabs"
                active_tts_model = eleven_model
                active_speaker = "configured"
            elif sarvam_ready and entry.tts_provider == "sarvam":
                active_tts_provider = "sarvam"
                active_tts_model = sarvam_tts_model
                active_speaker = get_sarvam_tts_speaker(entry.code)
            elif eleven_ready and eleven_voice_configured:
                active_tts_provider = "elevenlabs"
                active_tts_model = eleven_model
                active_speaker = "configured"
            elif entry.tts_provider == "sarvam":
                active_tts_provider = "sarvam"
                active_tts_model = sarvam_tts_model
                active_speaker = entry.tts_default_speaker

        catalogue.append(
            {
                "code": entry.code,
                "native_name": entry.native_name,
                "english_name": entry.english_name,
                "name": entry.english_name,
                "html_lang": entry.html_lang,
                "browser_lang": entry.browser_lang,
                "script": entry.script,
                "direction": entry.direction,
                "phase": entry.phase,
                "locale_file": entry.locale_file,
                "stt": {
                    "provider": entry.stt_provider,
                    "model": stt_model,
                    "default_mode": entry.stt_default_mode,
                    "rest_code": entry.stt_rest_code,
                    "realtime_code": entry.stt_realtime_code,
                    "configured": sarvam_ready,
                    "elevenlabs_stt_verified": entry.elevenlabs_stt_verified,
                    "elevenlabs_stt_code": entry.elevenlabs_stt_code,
                },
                "tts": {
                    "provider": active_tts_provider,
                    "model": active_tts_model,
                    "speaker": active_speaker,
                    "configured": bool(
                        (active_tts_provider == "sarvam" and sarvam_ready)
                        or (active_tts_provider == "elevenlabs" and eleven_ready and eleven_voice_configured)
                    ),
                    "elevenlabs_configured": eleven_ready and eleven_voice_configured,
                },
                "capabilities": caps,
                "verification_status": entry.verification_status,
                "notes": entry.notes,
                # Backward-compatible summary fields
                "ui_ready": ui_ready,
                "stt_ready": caps["stt"],
                "tts_ready": caps["tts"],
                "nlu_ready": caps["nlu"],
                "offline_stt_ready": caps["offline_stt"],
                "verified": entry.verification_status == "verified",
            }
        )
    return catalogue
