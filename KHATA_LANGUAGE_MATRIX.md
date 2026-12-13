# KHATA Extensible Indian Language Capability Matrix

This document reports the actual capability matrix for **KHATA** after replacing the previous 3-language (`en-IN`, `hi-IN`, `ta-IN`) hardcoding with a unified capability-based architecture across [backend/app/languages.py](backend/app/languages.py) and [frontend/public/js/language-registry.js](frontend/public/js/language-registry.js).

## Architecture Summary

- **Single Authoritative Registry**: `backend/app/languages.py` defines all 23 languages (11 Phase 1 + 12 Phase 2) with independent readiness statuses across `ui`, `stt`, `tts`, `nlu`, and `offline_stt`.
- **Secret-Free Capability Catalogue**: `GET /api/languages` and `GET /api/voice/providers` expose live provider/speaker/capability metadata to the frontend without leaking API credentials.
- **Endpoint Code Mapping (Odia `od-IN` / `or-IN`)**: KHATA uses canonical `od-IN` internally and for Sarvam REST STT (`saaras:v4`) and TTS (`bulbul:v4-flash`), while `resolve_provider_language_code` and `getBrowserLocale()` map Odia to `or-IN` for Sarvam Realtime/WebSocket and browser `Intl` / Web Speech APIs, and `html[lang="or"]` in the DOM.
- **Dynamic UI Localisation & Caching**: [frontend/public/js/i18n.js](frontend/public/js/i18n.js) loads only the active locale on startup and fetches other locales on demand into memory, IndexedDB (`khata_offline_db`), and Service Worker cache (`khata-locales-v18`), preserving unsaved Parchi / drafts across live language switches without page refresh.
- **Extensible NLU & Code-Mixing**: [backend/app/nlu/parser.py](backend/app/nlu/parser.py), [backend/app/nlu/business_parser.py](backend/app/nlu/business_parser.py), [backend/app/nlu/inventory_parser.py](backend/app/nlu/inventory_parser.py), [backend/app/nlu/normalize.py](backend/app/nlu/normalize.py), [backend/app/nlu/translit.py](backend/app/nlu/translit.py), and [backend/app/nlu/names.py](backend/app/nlu/names.py) normalize all 9 Indic scripts + numerals, load language lexicons dynamically, strip regional postpositions cleanly, and support English-regional code-mixing across 9 language pairs (with Inventory deterministic patterns currently focused on English, Hindi, and Hinglish/code-mixed utterances).

---

## Phase 1 Languages (11 Active Localised Languages)

| Language | Native Name | Canonical Code | Browser / HTML | UI Status | STT (`saaras:v4`) | TTS (`bulbul:v4-flash`) | Speaker / Voice ID | NLU Status | Offline STT |
|---|---|---|---|---|---|---|---|---|---|
| English (India) | English | `en-IN` | `en-IN` / `en` | `verified` | `verified` (live + mocked) | `verified` (live + mocked) | `simran_en_customer` (+ ElevenLabs if set) | `verified` | `requires_testing` (Chrome OS/Android pack) |
| Hindi | हिन्दी | `hi-IN` | `hi-IN` / `hi` | `verified` | `verified` (live + mocked) | `verified` (live + mocked) | `kavya_hi_conversational` (+ ElevenLabs if set) | `verified` | `requires_testing` (Chrome OS/Android pack) |
| Tamil | தமிழ் | `ta-IN` | `ta-IN` / `ta` | `verified` | `verified` (live + mocked) | `verified` (live + mocked) | `gokul_ta_narration` (+ ElevenLabs if set) | `verified` | `requires_testing` (Chrome OS/Android pack) |
| Bengali | বাংলা | `bn-IN` | `bn-IN` / `bn` | `beta` | `verified` (live + mocked) | `verified` (live + mocked) | `roopa_bn_conversational` | `beta` | `unsupported` |
| Gujarati | ગુજરાતી | `gu-IN` | `gu-IN` / `gu` | `beta` | `verified` (live + mocked) | `verified` (live + mocked) | `pooja_gu_conversational` | `beta` | `unsupported` |
| Kannada | ಕನ್ನಡ | `kn-IN` | `kn-IN` / `kn` | `beta` | `verified` (live + mocked) | `verified` (live + mocked) | `chaitra_kn_conversation` | `beta` | `unsupported` |
| Malayalam | മലയാളം | `ml-IN` | `ml-IN` / `ml` | `beta` | `verified` (live + mocked) | `beta` (live + mocked) | `kavya_hi_conversational` *(compatible persona; no dedicated `ml` persona yet)* | `beta` | `unsupported` |
| Marathi | मराठी | `mr-IN` | `mr-IN` / `mr` | `beta` | `verified` (live + mocked) | `verified` (live + mocked) | `ishita_mr_conversational` | `beta` | `unsupported` |
| Odia | ଓଡ଼ିଆ | `od-IN` | `or-IN` / `or` | `beta` | `verified` (live + mocked) | `beta` (live + mocked) | `roopa_bn_conversational` *(compatible persona; no dedicated `od` persona yet)* | `beta` | `unsupported` |
| Punjabi | ਪੰਜਾਬੀ | `pa-IN` | `pa-IN` / `pa` | `beta` | `verified` (live + mocked) | `verified` (live + mocked) | `anand_pa_customer` | `beta` | `unsupported` |
| Telugu | తెలుగు | `te-IN` | `te-IN` / `te` | `beta` | `verified` (live + mocked) | `verified` (live + mocked) | `kavitha_te_conversation` | `beta` | `unsupported` |

> [!NOTE]
> `bn-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `od-IN`, `pa-IN`, and `te-IN` have complete **682-key** UI dictionaries and Khata/business NLU lexicons tested across automated parity, script-purity, and business-command suites, but are marked `beta` for `ui` and `nlu` pending native regional human copy review (and dedicated Inventory NLU patterns currently focus on English, Hindi, and Hinglish/code-mixed utterances). Live Sarvam STT (`saaras:v4` REST) and Bulbul TTS (`bulbul:v4-flash`) HTTP 200 responses with real audio bytes and native transcripts were verified for all 11 Phase 1 codes. Active routing defaults to **Sarvam-only** (`TTS_PROVIDER=sarvam`, `STT_FALLBACK_ENABLED=false`); ElevenLabs (`scribe_v2` STT and `eleven_multilingual_v2` TTS) remains optional and inactive unless explicitly enabled by environment configuration (`TTS_PROVIDER=auto` / `STT_FALLBACK_ENABLED=true` and `ELEVENLABS_VOICE_*`).

---

## Code-Mixed Support Matrix (Automated NLU Tested)

- **Hinglish** (`hi-IN`), **Tanglish** (`ta-IN`), **Kanglish** (`kn-IN`), **Tenglish** (`te-IN`), **Malayalam-English** (`ml-IN`), **Bengali-English** (`bn-IN`), **Marathi-English** (`mr-IN`), **Gujarati-English** (`gu-IN`), **Punjabi-English** (`pa-IN`) — all verified with `mode="codemix"` support in STT and code-mixed credit/product utterances in [backend/tests/test_multilingual_nlu.py](backend/tests/test_multilingual_nlu.py).

---

## Phase 2 Languages (12 Candidate Entries — Not Enabled for Transactions)

| Language | Native Name | Code | Script / Direction | UI | STT (`saaras:v4`) | TTS | NLU | Remaining Work |
|---|---|---|---|---|---|---|---|---|
| Assamese | অসমীয়া | `as-IN` | Bengali-Assamese / LTR | `unsupported` | `candidate` | `unsupported` *(live probe returned beta access required)* | `unsupported` | UI locale, Assamese lexicon, TTS beta enablement & speaker validation |
| Urdu | اردو | `ur-IN` | Perso-Arabic / RTL | `unsupported` | `candidate` | `unsupported` | `unsupported` | Full RTL layout/ruling audit, Nastaliq/Naskh fonts, UI locale, NLU lexicon, TTS |
| Nepali | नेपाली | `ne-IN` | Devanagari / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | UI locale, Nepali NLU lexicon, TTS availability check |
| Konkani | कोंकणी | `kok-IN` | Devanagari / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | UI locale, Konkani NLU lexicon, TTS availability check |
| Kashmiri | کٲشُر | `ks-IN` | Perso-Arabic / RTL | `unsupported` | `candidate` | `unsupported` | `unsupported` | RTL layout, Perso-Arabic shaping, UI locale, NLU lexicon, TTS |
| Sindhi | سنڌي | `sd-IN` | Perso-Arabic / RTL | `unsupported` | `candidate` | `unsupported` | `unsupported` | RTL layout, Sindhi font support, UI locale, NLU lexicon, TTS |
| Sanskrit | संस्कृतम् | `sa-IN` | Devanagari / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | UI locale, Sanskrit NLU lexicon, TTS |
| Santali | ᱥᱟᱱᱛᱟᱲᱤ | `sat-IN` | Ol Chiki / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | Ol Chiki font bundling, UI locale, NLU lexicon, TTS |
| Manipuri | ꯃꯩꯇꯩꯂꯣꯟ | `mni-IN` | Meetei Mayek / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | Meetei Mayek font bundling, UI locale, NLU lexicon, TTS |
| Bodo | बड़ो | `brx-IN` | Devanagari / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | UI locale, Bodo NLU lexicon, TTS |
| Maithili | मैथिली | `mai-IN` | Devanagari / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | UI locale, Maithili NLU lexicon, TTS |
| Dogri | डोगरी | `doi-IN` | Devanagari / LTR | `unsupported` | `candidate` | `unsupported` | `unsupported` | UI locale, Dogri NLU lexicon, TTS |

---

## How to Add Another Language (Extensible 6-Step Checklist)

1. Add or promote the language entry in `backend/app/languages.py` and mirror its entry in `frontend/public/js/language-registry.js` with accurate independent capability flags (`ui`, `stt`, `tts`, `nlu`, `offline_stt`).
2. Add `<stem>.json` under `frontend/public/locales/` matching every key and `{placeholder}` in `en.json` with native script (no English leakage or untranslated strings).
3. Configure STT code mappings (`stt_rest_code`, `stt_realtime_code`, `stt_default_mode`) and verify against live Sarvam `saaras:v4`.
4. Configure TTS speaker / optional ElevenLabs env key (`tts_speaker_env`, `tts_default_speaker`, `elevenlabs_voice_env`) and verify audio generation without silent success reporting on error.
5. Add `<stem>.json` under `backend/app/nlu/lexicon/` plus regional business cues/digits/postpositions if introducing a new script family, and add reviewed utterance cases to `backend/tests/test_multilingual_nlu.py`.
6. Run the automated suites: `pytest backend/tests`, `node --test scripts/test_frontend_languages.mjs`, and `python scripts/check_secrets.py`.
