# KHATA

A voice-first digital bahi-khata for Indian shopkeepers.

**Your shop's memory, in your language.** (हिन्दी: आपकी दुकान की याददाश्त, आपकी भाषा में। / தமிழ்: உங்கள் கடையின் நினைவு, உங்கள் மொழியில்.)

## Run it in 2 commands

No API keys and no `.env` file needed.

```bash
git clone https://github.com/Samritha-S/build-for-bharat-voice.git && cd build-for-bharat-voice
docker compose up --build
```

Open **http://localhost:3000** in **Google Chrome**.

If port `3000` is busy, override `APP_PORT`:

- **bash:**
  ```bash
  APP_PORT=3100 docker compose up --build
  ```
- **PowerShell:**
  ```powershell
  $env:APP_PORT=3100; docker compose up --build
  ```

Then open **http://localhost:3100** in Chrome.

## Try it

Browsers require one user interaction before opening the microphone or playing speech audio. **Tap the brass seal once** (or press `Space`) to start a hands-free session. After that, every step works by voice.

On an empty ledger, click **Load sample khata** to populate five sample customers (`Ramesh`, `Sunita`, `Karthik`, `Abdul`, `Meena`) with entries across English, Hindi, and Tamil.

| Action | English (`en-IN`) | हिन्दी (`hi-IN`) | தமிழ் (`ta-IN`) |
|---|---|---|---|
| Add udhaar (credit) | `"Ramesh 200 credit"` | `"रमेश को 200 रुपये उधार"` | `"ரமேஷுக்கு 200 ரூபாய் கடன்"` |
| Add payment (jama) | `"Ramesh paid 100"` | `"रमेश ने 100 दिए"` | `"ரமேஷ் 100 ரூபாய் கொடுத்தார்"` |
| Correct at confirm | `"No, 300"` | `"नहीं 300"` | `"இல்லை 300"` |
| Ask a balance | `"How much does Ramesh owe?"` | `"रमेश का कितना बाकी है"` | `"ரமேஷ் எவ்வளவு பாக்கி"` |
| Today's total | `"Today's total"` | `"आज का कुल"` | `"இன்றைய மொத்தம்"` |
| Who owes the most | `"Who owes the most?"` | `"सबसे ज़्यादा बाकी किसका"` | `"யாருக்கு அதிக பாக்கி"` |
| Show a customer | `"Show Sunita's khata"` | `"सुनीता का खाता दिखाओ"` | `"சுனிதா கணக்கு காட்டு"` |
| Switch language | `"Hindi"` / `"Tamil"` | `"English"` / `"தமிழ்"` | `"English"` / `"हिन्दी"` |
| Stop session | `"Stop"` | `"बस"` | `"போதும்"` |

## How it handles a noisy shop

- **Shop mode (default ON):** After the first tap on the seal, an attention window stays open for **12 seconds** after every accepted command or spoken reply (and **30 seconds** while a confirmation or clarifying question is pending). When it closes, KHATA listens quietly for the wake word (`"Khata"`, `"खाता"`, `"खाते"`, `"बही"`, `"कथा"`, `"काटा"`, `"கணக்கு"`, `"கதா"`, `"காதா"`, `"காட்டா"`, `"Hey Khata"`, `"Hello Khata"`).
- **Proximity loudness gate:** Calibrates ambient noise for 1.5 s and tracks a rolling 10 s noise floor, rejecting distant chatter below `+8 dB` (`2.5×` floor), clips under `400 ms`, and echoes of the app's own spoken replies.
- **Silent unknown handling:** Unrecognised background sounds never trigger spoken error loops or slip failure counters; they appear faintly on the writing line for 1.5 s and clear.
- **Honest limit:** It does not identify individual speakers; anyone speaking loudly near the microphone while the attention window is open (or starting with `"Khata"`) can issue a command.

## Language

- **Auto language (default ON):** Parses utterances across English, Hindi, and Tamil lexicons (including Romanised Hindi and Tamil in English mode). After two consecutive unrecognised utterances inside an open window, it silently probes the other recognizer languages (up to 3 probes per episode, respecting a 20 s cooldown and a 120 s lock after manual tab clicks or spoken language switches).
- **Voice switching:** Saying `"English"`, `"Hindi"` (`"हिन्दी"`), or `"Tamil"` (`"தமிழ்"`) switches listening, UI copy, and spoken replies together.
- **Recognition safety:** Chrome's `SpeechRecognition` accuracy for Hindi and Tamil varies by accent and mic. Every entry is read back on a **parchi** for confirmation — or uses **guarded quick save with a 3-second veto** (default ON for exact existing-customer matches up to ₹5,000 at confidence >= 0.85, where saying `"No"`, `"Cancel"`, `"Stop"`, or `"Change ..."` cancels or edits before saving).

## Architecture

- **Browser (Chrome):** Static HTML, CSS, and native ES modules (`frontend/public/`) using Web Speech API (`SpeechRecognition` / `speechSynthesis`) and Web Audio API.
- **Nginx (`frontend`):** Serves static assets with CSP headers (`style-src 'self'`, `script-src 'self'`) and proxies `/api/*` and `/health` to `backend:8000`.
- **FastAPI (`backend`):** Single-worker Python service handling `/api/voice/interpret`, `/api/entries`, `/api/customers`, `/api/summary/today`, and `/api/demo/seed`.
- **Rule-based NLU (`backend/app/nlu/`):** Normalizer, Indian-system number parser, data-driven lexicons (`en.json`, `hi.json`, `ta.json`, `numbers.json`), Tamil case-suffix stripper, phonetic name matcher (`RMS`, `KRTK`, `SNT`, `APTL`), and deterministic parser.
- **SQLite (`/data/khata.db`):** Persistent named Docker volume (`khata_data`) storing `customers`, `customer_aliases`, and append-only `entries` (voided via `voided_at`, balances computed from entries).

## Tests

- **Backend unit & API tests (376 tests):**
  ```bash
  cd backend && python -m pytest
  ```
- **Linter:**
  ```bash
  python -m ruff check backend scripts
  ```
- **Parser & full-interpret checks:**
  - `python scripts/try_parser.py` — runs 10 sample utterances through `parse_utterance`.
  - `python scripts/try_sentences.py` — runs 25 English, Hindi, and Tamil sentences through `interpret_voice` against seeded customers.
- **End-to-end container smoke test:**
  ```bash
  python scripts/smoke_test.py --base-url http://localhost:3000
  ```

## Known limits

- **Browser & network:** Requires Google Chrome (or Chromium with Web Speech API) and an active internet connection for `SpeechRecognition`.
- **Device TTS voices:** Available `speechSynthesis` voices depend on the OS (for example, a Tamil voice may not be installed on desktop Windows; replies fall back to text on screen).
- **Whole rupees only:** Amounts are integers from `1` to `10,000,000` (no paise/decimals).
- **One customer per phonetic key:** Two distinct customers whose names produce the same phonetic key without distinguishing aliases are matched together (near-match disambiguation prompts when multiple aliases share a key).
- **Single-shop prototype:** No user login, authentication, or multi-shop separation.
- **No speaker identification:** Uses proximity loudness and the `"Khata"` wake word rather than voice biometrics.

## Credits and licences

Self-hosted fonts in `frontend/public/fonts/` (no external font requests):

- **Tiro Devanagari Hindi** (weight 400) — SIL Open Font License 1.1 (`frontend/public/fonts/OFL-tiro-devanagari-hindi.txt`)
- **Tiro Tamil** (weight 400) — SIL Open Font License 1.1 (`frontend/public/fonts/OFL-tiro-tamil.txt`)
- **Hind** (weights 400, 700) — SIL Open Font License 1.1 (`frontend/public/fonts/OFL-hind.txt`)
- **Hind Madurai** (weights 400, 700) — SIL Open Font License 1.1 (`frontend/public/fonts/OFL-hind-madurai.txt`)

Application source code is released under the [MIT License](LICENSE).

## Screenshots

Placeholders for demo screenshots (see `docs/screenshots/README.txt`):

- `docs/screenshots/desktop.png` — Two-page bahi-khata desktop spread
- `docs/screenshots/phone.png` — Mobile Bolo / Khata tabbed view
- `docs/screenshots/parchi.png` — Confirmation parchi with torn bottom edge
- `docs/screenshots/ledger.png` — Customer ledger table with double red margins
