# KHATA — Voice Pipeline, NLU & Multilingual Localisation

> **Authority:** Verified directly against `backend/app/services/voice/*.py`, `backend/app/routes/voice.py`, `backend/app/nlu/*.py`, `frontend/public/js/speech.js`, `frontend/public/js/i18n.js`, `frontend/public/js/language-registry.js`, and `frontend/public/locales/*.json`.

---

## 1. Speech Services Actually Integrated (No Proposed/Placeholder Confusion)

### A. Sarvam AI Speech-to-Text (`saaras:v4`) — **Integrated & Active**
- **Implementation:** `backend/app/services/voice/stt.py` + `POST /api/voice/transcribe` (`routes/voice.py`).
- **Endpoint & Auth:** Multipart `POST` to `https://api.sarvam.ai/speech-to-text` using header `api-subscription-key: <SARVAM_API_KEY>` strictly server-side (`config.py`).
- **Parameters:** `model="saaras:v4"`, `language_code` (`en-IN`, `hi-IN`, `ta-IN`, `unknown`), `mode` (`transcribe` default or `codemix` toggleable via `#stt-mode-btn` in UI; `translate`/`verbatim`/`translit` also accepted by backend), and `keyterms` (JSON array up to 40 shop-scoped customer, supplier, product, and `shop_vocabulary` names — **never balances or amounts**).
- **Audio Validation & Limits:** Enforces non-empty >= `128 B`, max `5 MiB` (`MAX_VOICE_AUDIO_BYTES`), allowed MIME/extension (`webm`, `ogg`, `opus`, `wav`, `mp3`, `mp4`, `m4a`, `aac`, `flac`), and `<= 30.0 s` duration (checked via client `duration_seconds` AND RIFF WAV header frames).
- **Deduplication & Privacy:** Process-local 120s in-memory cache keyed by `(shop_id, client_request_id)`; raw audio bytes are held only in memory for the request and never written to disk or logged.
- **Note on `sarvam-test.mjs`:** Root `sarvam-test.mjs` (and `"sarvamai"` in `package.json`) tests Sarvam's chat completion SDK independently and is **not** used by KHATA.

### B. ElevenLabs Streaming Text-to-Speech — **Integrated & Active**
- **Implementation:** `backend/app/services/voice/tts.py` + `POST /api/voice/speak` (`routes/voice.py`).
- **Endpoint & Auth:** `POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream?output_format=mp3_44100_128` using header `xi-api-key: <ELEVENLABS_API_KEY>` strictly server-side.
- **Configuration:** `ELEVENLABS_MODEL_ID` (default `eleven_multilingual_v2`), `ELEVENLABS_VOICE_EN` / `ELEVENLABS_VOICE_HI` / `ELEVENLABS_VOICE_TA` (defaulting to `ELEVENLABS_DEFAULT_VOICE_ID` = `JBFqnCBsd6RMkjVDRZzb` if language-specific IDs are left unset).
- **Browser Optimization & Fault Isolation:** Streams MP3 via `StreamingResponse` (`audio/mpeg`, `Cache-Control: no-store`). Client caches up to 12 short (`<= 60` char) audio blobs in memory (`ttsAudioCache`), skips cloud TTS when `dataSaverMode` is ON or offline, honors **Spoken replies: off**, falls back to browser `window.speechSynthesis` on failure, and **never** reverts a saved transaction if TTS fails.

---

## 2. Browser Audio Capture & Optional Local Recognition (`speech.js`)

| Mechanism | Role | Priority & Constraints |
|---|---|---|
| `MediaRecorder` (`getUserMedia`) | Primary online & offline audio capture | Auto-selects MIME: `audio/webm;codecs=opus` -> `audio/webm` -> `audio/ogg;codecs=opus` -> `audio/mp4`. Encodes at `24 kbps` (`29.5s` cap) normally, `16 kbps` (`15s` cap) in Data Saver Mode. Stops automatically after `2.1s` post-speech silence (`9s` initial silence). |
| Web Audio `AnalyserNode` DSP | Noise floor calibration, live ring animation & Voice ID | Computes RMS every frame (`+8 dB` / `2.5x` floor gate in browser-ASR mode) and 24-band spectral energy when Voice ID is enrolled. Disabled during shared-mic Android `SpeechRecognition` fallback. |
| Browser `SpeechRecognition` (`processLocally`) | Opt-in offline on-device recognition / legacy fallback | Detects `processLocally in SpeechRecognition.prototype`, `available()`, `install()`. **Only used if user enables Offline-only mode or device is offline AND Chrome/OS reports that language pack is `'available'`.** Online default uses Sarvam `MediaRecorder` when configured! |
| Typed Input (`#prefer-type-btn`) | Universal fallback | Preserved everywhere; queues `offline_typed_text` to IndexedDB when offline. |

---

## 3. Deterministic Rule-Based NLU Architecture (`backend/app/nlu/`)

All NLU runs deterministically on the backend via `POST /api/voice/interpret` (no LLM API calls exist inside NLU):
1. **Normalization (`normalize.py`, `translit.py`):** NFKC Unicode normalization, Indic digits (`०-९`, `௦-௯`) -> ASCII, Tamil pulli/variant folding, Devanagari/Tamil Latin transliteration, consonant phonetic keys.
2. **Core Ledger Parser (`parser.py` + `lexicon/{en,hi,ta}.json`):** Classifies 18 ledger/control intents (`ADD_CREDIT`, `ADD_PAYMENT`, `ADD_PENDING`, `QUERY_BALANCE`, `QUERY_TODAY`, `QUERY_TOP_OWED`, `QUERY_TOTAL_OWED`, `SHOW_CUSTOMER`, `UNDO`, `YES`, `NO`, `FILL_SLOT`, `CORRECT`, `CHOOSE`, `CONFIRM_LARGE`, `SWITCH_LANGUAGE`, `STOP`, `BACK`) plus `UNKNOWN`. Uses `numbers.py` (supports Indian lakhs/crores + English/Hindi/Tamil number words) and `names.py` (strips Tamil suffixes like `-க்கு`/`-ஆல்`, performs phonetic + Levenshtein matching across shop customers returning `existing` / `near` / `new` / `none`).
3. **Business Intelligence Parser (`business_parser.py`):** Intercepts non-ledger domain intents: `ADD_PROMISE`, `UPDATE_PROMISE`, `QUERY_PROMISES`, `ADD_LOST_SALE`, `QUERY_LOST_SALES`, `AUDIT_DELIVERY`, `QUERY_DELIVERIES`, `QUERY_ATTENTION` (total **27 intents** defined in `IntentType`).
4. **Shop Mode Wake Gate (`gate: "wake_required"`):** Accepts wake variants (`khata`, `khate`, `bahi`, `खाता`, `कथा`, `கணக்கு`, `கதா`, etc.) and splits command suffix cleanly.

---

## 4. Multilingual Localisation Architecture (`i18n.js` & `locales/*.json`)

- **Locale Dictionaries:** External JSON catalogs (`en.json`, `hi.json`, `ta.json`) each containing **exactly 625 keys** with verified placeholder parity (`test_locale_key_parity`, `test_locale_placeholder_parity`) and zero stray ASCII `[A-Za-z]` letters in Hindi or Tamil (`test_hindi_and_tamil_scripts_present_without_english_leakage`).
- **Reactivity:** `setLanguage(lang)` in `i18n.js` updates `localStorage("voice_khata_language")`, `<html lang="...">`, `document.documentElement.dataset.locale`, and fires `onLanguageChange`, triggering `state.js` & all subscribed DOM renderers (`app.js`, `seal.js`, `slip.js`, `ledger.js`, `modules.js`, `security.js`, `offline.js`, `writing-line.js`) **without reloading** and preserving unsaved forms/drafts!
- **Known Localisation Caveats / Edge Cases Verified in Code:**
  1. **Backend Overview Strings (`backend/app/services/intelligence.py:51-94`):** Backend still populates English fallback fields (`"Overdue: ..."`, `"Delivery issue: ..."`) inside `/api/overview`, though `frontend/public/js/ui/modules.js` overrides them client-side via `formatAttentionItem()` using `t(...)`. Any external consumer calling `/api/overview` directly receives English text in `title`/`subtitle`/`badge`.
  2. **Backend Promise Creation Fallback Strings (`promises.py` / API `error.message`):** HTTP `AppError.message` strings are English, mapped on the frontend via `ERROR_CODE_TO_KEY` in `api.js`; unknown `err.code` falls back to `t("server_unreachable")` or shows `item.last_error` verbatim in the Sync Drawer when an arbitrary `4xx` error occurs (`offline.js:126` / `163`).
  3. **Browser `<title>` / Static HTML Fallback (`index.html`):** Hardcodes initial English fallback copy (`"Voice Khata"`, `"Sign in"`, etc.) prior to `initI18n()` hydration, which replaces them once JS boots.
  4. **Stored Business Entities Preserved:** Customer names, supplier names, product names, and transcripts remain verbatim in their entered script (never machine-translated).

---

## 5. Honest Language Coverage Matrix

| Language | UI Localization (625 keys) | Speech Recognition (STT) | Speech Synthesis (TTS) | Rule NLU Support |
|---|---|---|---|---|
| **English (`en-IN`)** | **Verified** | Verified (`saaras:v4` + Chrome Web Speech) | Verified (ElevenLabs `eleven_multilingual_v2` + OS voices) | **Verified** (all 27 intents) |
| **Hindi (`hi-IN`)** | **Verified** (pure Devanagari) | Verified (`saaras:v4` + Chrome Web Speech; converts spoken rupees to `₹`) | Verified (ElevenLabs + OS Hindi voices) | **Verified** (Devanagari + transliterated names) |
| **Tamil (`ta-IN`)** | **Verified** (pure Tamil) | Verified (`saaras:v4` + Chrome Web Speech) | Verified (ElevenLabs; Windows desktop OS lacks Tamil `speechSynthesis` voice if ElevenLabs is off/data-saver) | **Verified** (Tamil script, suffixes `-க்கு`, digits/words) |
| **Hinglish (Code-mix)** | Uses `hi-IN` or `en-IN` UI | Verified (`saaras:v4` `codemix` mode preserves EN brand/item words + HI grammar cleanly) | Via `hi-IN`/`en-IN` ElevenLabs voice | **Verified** (`parser.py` & `business_parser.py` accept mixed tokens) |
| **Tanglish (Code-mix)** | Uses `ta-IN` or `en-IN` UI | Verified with minor phonetic spelling variance (e.g. `"aayiram koduthar"` -> `"Aairam KODUTHAR"`; requires Parchi confirmation) | Via `ta-IN`/`en-IN` ElevenLabs voice | **Supported on Khata intents** (`aayiram`, `kadan`, `koduthar`); business parser mostly expects English or Tamil keywords |
| **KN, TE, ML, MR, GU, BN, PA, OR** | **Not Implemented** (`ui_ready: false` in `language-registry.js`) | Marked honestly as `sarvam_candidate` only (untested) | `unverified` | **Not Implemented** |
