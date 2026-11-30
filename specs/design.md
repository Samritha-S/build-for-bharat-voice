# Voice Khata: Design

Companion to `requirements.md`. Requirement IDs (R1, R2 ...) are referenced throughout.

## 1. Design principles

1. **One flow, done properly.** Speak, confirm, save, ask. Nothing else gets built until this feels solid.
2. **Never save what you did not confirm.** Speech recognition is imperfect, so a human confirms every entry (R3).
3. **Deterministic first.** Interpretation is rule-based and testable. An LLM is an optional add-on, never a dependency (R14, R15).
4. **Work in the shopkeeper's language.** Language is a first-class setting that changes listening, speaking and reading together (R9).
5. **Look like the thing it replaces.** The interface is a bahi-khata, the red-bound ledger every Indian shopkeeper knows, so it is understood in seconds.

## 2. Architecture

```
 Browser (Chrome)                                         Docker host
┌──────────────────────────────────┐        ┌───────────────────────────────────────┐
│ Static UI (HTML, CSS, ES modules)│        │ nginx :80  (published as APP_PORT)    │
│                                  │ HTTP   │   /        -> static files            │
│  Mic ──> Web Speech API (STT) ───┼───────>│   /api/*   -> proxy to backend:8000   │
│  Speaker <── speechSynthesis     │        │   /health  -> proxy to backend:8000   │
│  state machine, i18n, ledger UI  │        │                 │                     │
└──────────────────────────────────┘        │                 v                     │
                                            │ FastAPI (uvicorn, 1 worker)           │
                                            │   routes -> nlu/  (parse, numbers,    │
                                            │             names, lexicons)          │
                                            │          -> services/ledger.py        │
                                            │          -> SQLite  /data/khata.db    │
                                            │                 ^                     │
                                            │        named volume: khata_data       │
                                            └───────────────────────────────────────┘
```

- Speech recognition and speech synthesis happen **in the browser**. The server only receives text. That is what keeps the app key-free.
- The frontend owns the conversation state. The backend is stateless apart from the database.
- The backend is a pure function from `(text, language, context)` to an interpretation, plus a ledger service. That is why the parser can be unit tested without a browser.

## 3. Repository layout

```
build-for-bharat-voice/
├── README.md
├── docker-compose.yml
├── .env.example
├── .gitignore
├── specs/                      requirements.md, design.md, tasks.md
├── scripts/
│   └── smoke_test.py           end-to-end check against running containers
├── .github/workflows/ci.yml    pytest + docker build (S)
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt        runtime: fastapi, uvicorn, tzdata
│   ├── requirements-dev.txt    pytest, httpx, ruff
│   ├── app/
│   │   ├── main.py             app factory, routers, error handlers
│   │   ├── config.py           settings from env (no secrets required)
│   │   ├── db.py               sqlite3 connection, schema, migrations
│   │   ├── schemas.py          pydantic request/response models
│   │   ├── routes/             voice.py, entries.py, customers.py, demo.py
│   │   ├── services/
│   │   │   ├── ledger.py       balances, summaries, void, idempotent insert
│   │   │   ├── customers.py    find or create, aliases
│   │   │   └── seed.py         sample khata
│   │   └── nlu/
│   │       ├── normalize.py    unicode, digits, punctuation, tokenising
│   │       ├── numbers.py      number words and digits to an integer
│   │       ├── lexicon/        en.json, hi.json, ta.json (words, not code)
│   │       ├── parser.py       intent and slot extraction
│   │       ├── translit.py     Devanagari and Tamil to Latin
│   │       └── names.py        phonetic key, matching, honorifics
│   └── tests/
│       ├── test_numbers.py
│       ├── test_parser.py      table-driven, 45+ cases
│       ├── test_names.py
│       ├── test_ledger.py
│       └── test_api.py
└── frontend/
    ├── Dockerfile
    ├── nginx.conf
    └── public/
        ├── index.html
        ├── fonts/              self-hosted woff2 (OFL licence files included)
        ├── locales/            en.json, hi.json, ta.json
        ├── css/                tokens.css, base.css, cover.css, ledger.css,
        │                       slip.css, motion.css
        └── js/                 app.js, state.js, speech.js, api.js, i18n.js,
                                format.js, ui/ (seal.js, writing-line.js,
                                slip.js, ledger.js, stamp.js)
```

## 4. Data model (SQLite)

Amounts are whole rupees stored as integers. Timestamps are UTC ISO-8601. "Today" is computed in `Asia/Kolkata`.

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE customers (
  id            INTEGER PRIMARY KEY,
  display_name  TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60),
  created_at    TEXT NOT NULL
);

-- every spelling we have heard for a customer, in any script
CREATE TABLE customer_aliases (
  id            INTEGER PRIMARY KEY,
  customer_id   INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  alias         TEXT NOT NULL,          -- normalised spoken form
  phonetic_key  TEXT NOT NULL,          -- see section 6.5
  UNIQUE (customer_id, alias)
);
CREATE INDEX idx_alias_key ON customer_aliases(phonetic_key);

CREATE TABLE entries (
  id                INTEGER PRIMARY KEY,
  customer_id       INTEGER NOT NULL REFERENCES customers(id),
  type              TEXT NOT NULL CHECK (type IN ('credit','payment')),
  amount            INTEGER NOT NULL CHECK (amount BETWEEN 1 AND 10000000),
  language          TEXT NOT NULL,      -- en-IN | hi-IN | ta-IN
  spoken_text       TEXT,               -- what was heard, for audit and debugging
  client_request_id TEXT UNIQUE,        -- makes double-submits safe
  created_at        TEXT NOT NULL,
  voided_at         TEXT                -- NULL means active
);
CREATE INDEX idx_entries_customer ON entries(customer_id, created_at);
CREATE INDEX idx_entries_created  ON entries(created_at);
```

**Balance** for a customer is `SUM(amount) WHERE type='credit' AND voided_at IS NULL` minus the same for `payment`. A positive balance means the customer owes the shopkeeper. The balance is always computed from entries, never stored, so it cannot drift.

## 5. API contract

JSON everywhere. Errors use one shape: `{"error": {"code": "invalid_amount", "message": "Amount must be between 1 and 10,000,000"}}`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | `{"status":"ok"}` |
| POST | `/api/voice/interpret` | Text in, structured interpretation out (R1 to R7, R10) |
| POST | `/api/entries` | Save a confirmed entry (R3) |
| POST | `/api/entries/{id}/void` | Undo (R10) |
| GET | `/api/customers` | All customers with balances, largest first (R8) |
| GET | `/api/customers/{id}` | One customer, balance, entries with running balance |
| GET | `/api/summary/today` | Today's totals (R7) |
| POST | `/api/demo/seed` | Load sample khata (R11). `?reset=true` wipes first when `ALLOW_DEMO_RESET=true` |

### POST /api/voice/interpret

Request:
```json
{
  "text": "रमेश को 200 रुपये उधार",
  "alternatives": ["रमेश को दो सौ रुपये उधार"],
  "language": "hi-IN",
  "expecting": "command",
  "pending": null
}
```
- `alternatives` are the other hypotheses the browser returned. The parser tries `text` first, then each alternative, and keeps the first with the highest confidence.
- `expecting` is one of `command` | `confirm` | `slot`.
- `pending` carries the partly filled entry when `expecting` is `slot`: `{"type":"credit","amount":null,"name":"Ramesh"}`.

Response:
```json
{
  "intent": "ADD_CREDIT",
  "slots": { "type": "credit", "amount": 200, "name": "रमेश" },
  "missing": [],
  "customer": {
    "status": "existing",
    "id": 3,
    "display_name": "Ramesh",
    "candidates": []
  },
  "result": null,
  "confidence": 0.93,
  "normalized_text": "रमेश को 200 रुपये उधार"
}
```

`intent` values: `ADD_CREDIT`, `ADD_PAYMENT`, `QUERY_BALANCE`, `QUERY_TODAY`, `UNDO`, `YES`, `NO`, `FILL_SLOT`, `UNKNOWN`.

`customer.status` values: `existing` (sound match), `near` (ask "did you mean"; candidates listed), `new`, `none` (no name heard).

For queries the answer is returned inline in `result`, so there is one round trip:
- `QUERY_BALANCE`: `{"customer_id":3,"display_name":"Ramesh","balance":300,"last_entry_at":"..."}`
- `QUERY_TODAY`: `{"credit_total":1450,"payment_total":600,"entries":7}`
- `UNDO`: `{"entry":{ "id":41,"customer":"Ramesh","type":"credit","amount":200 }}`

### POST /api/entries

```json
{
  "customer_id": 3,
  "customer_name": "रमेश",
  "type": "credit",
  "amount": 200,
  "language": "hi-IN",
  "spoken_text": "रमेश को 200 रुपये उधार",
  "client_request_id": "b2f1c9e0-..."
}
```
- When `customer_id` is null, a customer is created from `customer_name`.
- When `customer_id` is set and `customer_name` differs from known aliases, it is stored as a new alias (R5.4).
- A repeated `client_request_id` returns the original result with status 200 and does not insert again.
- Returns 201 with `{"entry": {...}, "customer": {"id":3,"display_name":"Ramesh","balance":500}}`.

## 6. Language understanding (the `nlu/` package)

### 6.1 Pipeline

```
raw text
  -> normalize     unicode NFC, lowercase Latin, Devanagari/Tamil digits -> 0-9,
                   strip punctuation, remove thousands commas inside numbers, split to tokens
  -> numbers       find the amount (digits first, then number words)
  -> classify      intent from lexicon keywords and particles
  -> extract name  tokens left over after removing known words
  -> match name    against customers (section 6.5)
  -> respond       slots + missing + customer + confidence
```

### 6.2 Lexicons are data

Each of `lexicon/en.json`, `hi.json`, `ta.json` has the same keys, so adding a language means adding one file.

```json
{
  "credit_words":   ["udhaar", "उधार", "उधारी", "credit", "கடன்", "kadan"],
  "payment_words":  ["jama", "जमा", "diye", "दिए", "दिये", "paid", "received", "வரவு", "கொடுத்தார்"],
  "balance_words":  ["baaki", "बाकी", "balance", "owe", "owes", "பாக்கி", "நிலுவை", "எவ்வளவு"],
  "today_words":    ["aaj", "आज", "today", "இன்று", "இன்றைய"],
  "total_words":    ["total", "कुल", "मोटा", "மொத்தம்"],
  "undo_words":     ["undo", "हटाओ", "हटा", "कैंसिल", "நீக்கு", "நீக்கிவிடு"],
  "yes_words":      ["yes", "yeah", "haan", "हाँ", "हां", "ji", "ठीक", "ஆம்", "சரி", "aam"],
  "no_words":       ["no", "nahi", "नहीं", "நோ", "இல்லை", "illai"],
  "currency_words": ["rupees", "rupee", "rupaye", "rupaiye", "रुपये", "रुपए", "रुपया", "ரூபாய்", "rs", "₹"],
  "stop_words":     ["ko", "ne", "ka", "ki", "se", "me", "को", "ने", "का", "की", "से", "में", "add", "for", "to", "from", "please", "i", "main", "मैं", "நான்"],
  "honorifics":     ["bhai", "bhaiya", "ji", "anna", "akka", "sir", "madam", "uncle", "aunty", "mama", "chacha", "भाई", "जी", "அண்ணா", "அக்கா"],
  "particles_giver_is_customer": ["ने", "ne", "கொடுத்தார்", "கொடுத்தான்", "paid"],
  "particles_giver_is_shop":     ["को", "ko", "கொடுத்தேன்"]
}
```

Notes: "ji" and "जी" are honorifics in a command but mean "yes" when `expecting=confirm`, so the parser checks `expecting` first. English "gave" is ambiguous ("I gave Ramesh 100" is udhaar, "Ramesh gave 100" is jama), so it is left out of the lists and handled by word order: a name before "gave" means jama, after means udhaar.

These are starting lists. Antigravity must extend them with the common spoken variants during testing, and must log every unrecognised utterance in demo mode to help.

### 6.3 Number parsing (`numbers.py`)

1. **Digits first.** After normalisation, `200`, `1,500`, `₹200`, `२००` and `௨௦௦` are all integers. Pattern like `2 सौ` or `2 hundred` multiplies.
2. **Number words** for each language are loaded from lexicon tables:
   - English: standard words, including "hundred", "thousand", "lakh", and "one fifty" (150) as a common shopkeeper pattern.
   - Hindi: every word for 0 to 100 (Devanagari and Roman), plus सौ, हज़ार, लाख, and the fractional words सवा (1.25), डेढ़ (1.5), ढाई (2.5), साढ़े (N + 0.5).
   - Tamil: units, tens, the hundred forms (நூறு, இருநூறு, முந்நூறு, நானூறு, ஐநூறு, அறுநூறு, எழுநூறு, எண்ணூறு, தொள்ளாயிரம்), ஆயிரம், and the joining forms (நூற்று, இருநூற்று ...) so "இருநூற்று ஐம்பது" is 250.
3. **Accumulator algorithm** (Indian system):
   ```
   total = 0; current = 0
   for each number token n:           current += n
   for a "hundred" multiplier:        current = max(current, 1) * 100
   for a "thousand"/"lakh" multiplier: total += max(current, 1) * m; current = 0
   for a fractional word (dedh, dhai, sava): apply to the next multiplier
   result = total + current
   ```
   Checks: "सवा सौ" = 125, "डेढ़ सौ" = 150, "ढाई हज़ार" = 2500, "do hazaar paanch sau" = 2500, "one lakh" = 100000.
4. If several numbers appear (a phone number, a quantity), pick the one adjacent to a currency or type word. Otherwise pick the largest and lower the confidence.
5. Reject 0 and values above 10,000,000.

Recognised text from Chrome is usually digits already. The word tables are the safety net. Keep both paths tested.

### 6.4 Intent rules (`parser.py`)

Order-insensitive. Compute from the token set:

| Condition | Intent |
|---|---|
| `expecting=confirm` and token in yes_words / no_words | `YES` / `NO` |
| any undo word | `UNDO` |
| today word AND total word, no name needed | `QUERY_TODAY` |
| balance word AND a name AND no amount | `QUERY_BALANCE` |
| amount AND giver-is-customer particle or payment word | `ADD_PAYMENT` |
| amount AND giver-is-shop particle or credit word | `ADD_CREDIT` |
| amount and name, but no type word | `ADD_*` with `missing=["type"]` |
| `expecting=slot` and the text is only a number, name or type | `FILL_SLOT` |
| nothing matches | `UNKNOWN` |

Tie-breaks: "owes" with an amount is credit ("Ramesh owes 500"), "owes" without an amount is a balance question ("how much does Ramesh owe"). "ने ... दिए" is payment. "को ... दिए" is credit. Tamil கொடுத்தார் / கொடுத்தான் is payment, கொடுத்தேன் is credit.

**Confidence**: 0.5 base, plus 0.2 for an unambiguous type keyword, 0.15 for an amount next to a currency word, 0.15 for a name match. Below 0.6 the frontend still shows the parchi but highlights what to check.

### 6.5 Names and matching (`names.py`, `translit.py`)

**Name extraction:** tokens remaining after removing numbers, currency words, stop words, type words and honorifics. Strip Tamil case suffixes from the end of a token (ுக்கு, க்கு, இடம், ஐ, ஆல்). After stripping ுக்கு, the stem ends in the vowel sign ு (u), so drop that sign and add the pulli ் to restore the consonant: ரமேஷுக்கு becomes ரமேஷ். (ரமேஷ்க்கு becomes ரமேஷ் with க்கு alone.) Keep at most three tokens. Latin names are title-cased for display.

**Phonetic key**, so Ramesh, रमेश and ரமேஷ் compare equal:
1. Transliterate Devanagari and Tamil to Latin with small hand-written tables (approximate is fine). Treat the Devanagari schwa simply: the inherent "a" is dropped at the end of a word.
2. Lowercase. Replace `sh`, `ch`, `z` with `s`; drop an `h` that follows a consonant (`th`, `dh`, `kh`).
3. Remove all vowels except a leading one. Collapse consonant classes: `k g q c` -> `K`, `t d` -> `T`, `p b f` -> `P`, `v w` -> `V`. Collapse repeated letters.

| Spoken | Key |
|---|---|
| Ramesh, रमेश, ரமேஷ் | `RMS` |
| Karthik, कार्तिक, கார்த்திக் | `KRTK` |
| Sunita, सुनीता, சுனிதா | `SNT` |
| Abdul, अब्दुल, அப்துல் | `APTL` |

**Matching tiers** against `customer_aliases.phonetic_key`:
1. **Exact key** (one customer): status `existing`.
2. **Exact key, several customers**: status `near` with all as candidates, ask which.
3. **Edit distance 1** on keys of length 3 or more, no exact key: status `near`, ask "Did you mean ...?" Ramesh (`RMS`) and Rakesh (`RKS`) land here and are never auto-selected.
4. Otherwise status `new`. No name at all is `none`.

Every path still ends at the parchi, so a wrong match is caught before saving.

## 7. Voice interaction design

### 7.1 State machine (frontend `state.js`)

```
                tap seal / Space
   IDLE ──────────────────────────────> LISTENING
    ^                                       │ final transcript (or 8 s silence -> IDLE + message)
    │                                       v
    │                                  INTERPRETING ── error ──> IDLE (message)
    │                                       │
    │            ┌──────────────────────────┼───────────────────────────┬──────────────┐
    │            v                          v                           v              v
    │       CLARIFYING                 CONFIRMING                   ANSWERING        UNKNOWN
    │   (ask missing slot,        (parchi shown, spoken,        (show + speak     (examples,
    │    listen again)             listen for yes / no)          the answer)       back to IDLE)
    │            │                          │ yes / Save                │
    │            └──> INTERPRETING          v                           │
    │                                   SAVING ── fail ──> CONFIRMING   │
    │                                       v                           │
    └────────────── (stamp, "Saved") ──── SAVED <───────────────────────┘
```

Rules:
- Only `LISTENING` has the microphone open.
- Moving into `CONFIRMING` or `CLARIFYING`: speak the prompt first, then start listening on the utterance's `end` event, after 250 ms. This stops the mic from hearing the speaker.
- Tap during speaking: cancel speech and start listening (barge-in).
- Buttons and voice always work in parallel on the parchi. Whichever comes first wins.
- A confirmed save uses a `client_request_id` generated when the parchi appears, so a double tap cannot save twice.

### 7.2 Speech module (`speech.js`)

- `SpeechRecognition` (or `webkitSpeechRecognition`): `lang` from the selected language, `interimResults=true`, `maxAlternatives=3`, `continuous=false`.
- Interim results feed the writing line (section 8.4). The final result and its alternatives go to `/api/voice/interpret`.
- Errors map to user messages: `not-allowed` (mic blocked), `no-speech`, `audio-capture` (no mic), `network` (offline), `language-not-supported`.
- **Voice selection for speech output:** pick a voice whose `lang` equals the selected language, else one with the same primary subtag (`ta`, `hi`, `en`). If none exists, run in text-only reply mode and show a single notice (R12.3). Re-check voices on the `voiceschanged` event, since Chrome loads them late.
- Optional audio level for the seal animation: open `getUserMedia` with an `AnalyserNode` as a progressive enhancement. If it fails or conflicts with recognition, fall back to a CSS-only pulse. It must never block listening.

### 7.3 Spoken sentences

Templates live in `locales/*.json`, with the amount spoken as "200 rupees" and not "₹200". Examples are in section 8.10.

## 8. UI design

### 8.1 Concept: the bahi-khata

Every Indian shopkeeper recognises the **bahi-khata**: a long ledger bound in dark red cloth, with yellowed paper ruled in red ink, double red margins, and entries written in blue-black ink. The app is that book. The mic is a **brass seal** pressed into the cover. A new entry appears first on a small **parchi** (slip), then is written into the ledger in ink and stamped.

This comes from the subject, not from a theme: it tells a shopkeeper what the app is before they read a word. It also gives real structural reasons for each UI part (columns, rules, running balance, double underline for a closing total) instead of decoration.

### 8.2 Design plan

**Colour** (six named values; derived tints may be added with the same hue):

| Token | Hex | Role |
|---|---|---|
| `--cloth` | `#4E1812` | Cover and spine. The surface behind the voice desk. |
| `--paper` | `#EAE0B5` | Ledger page. Yellowed khata paper. |
| `--slip` | `#F7F1D8` | The parchi. Slightly brighter than the page so it reads as lying on top. |
| `--ink` | `#14284B` | Everything written: names, amounts, body text. Blue-black fountain pen. |
| `--rule` | `#B4372B` | Ruled lines and margins only (not text). |
| `--udhaar` | `#A62F24` | Udhaar amounts (text-safe red). |
| `--jama` | `#2D6A4F` | Jama amounts (text-safe green). |
| `--brass` | `#C9962B` | The seal, the active language underline, focus rings on cloth. |

Contrast (verify with a checker, target AA): ink on paper is well above 10:1, `--udhaar` on paper about 5.2:1, `--jama` on paper about 4.8:1, brass on cloth about 5.4:1.

**Type** (two clearly distinct families, self-hosted woff2, `font-display: swap`):

| Role | Family | Why |
|---|---|---|
| Names, amounts, headings | **Tiro Devanagari Hindi** (for `en` and `hi`), **Tiro Tamil** (for `ta`) | Bookish serifs designed for these scripts. Both include Latin, so a Tamil sentence with an English name sets cleanly. |
| Interface text, buttons, notes | **Hind** (for `en` and `hi`), **Hind Madurai** (for `ta`) | Humanist sans designed alongside Indic scripts. Legible at small sizes on cheap screens. |

Select per language with `html[lang="hi"]`, `html[lang="ta"]`. Get the woff2 files from the `@fontsource/*` npm packages, copy them into `frontend/public/fonts/`, and commit them (with their OFL licence text) so the Docker build needs no network. Confirm the **₹** glyph renders; if a font lacks it, set the symbol in the Hind face.

Scale (1.25 ratio, base 18 px because the audience reads on small screens): 14, 18, 22, 28, 35, and 56 for the one big balance figure. Body line height 1.5, serif 1.6. Line length under 60 characters. Use `font-variant-numeric: tabular-nums` for money columns.

**Layout concept:** a single open ledger. On desktop, the left side is the dark cloth cover holding the voice desk (seal, writing line, parchi). The right side is the ledger page. On a phone, the same two areas are two tabs of one book.

**Principles:**
1. **One memorable thing.** Saving an entry (section 8.6). Everything else stays calm and quiet.
2. **Structure is information.** Rules, columns and the double underline exist because ledgers have them.
3. **Material honesty.** Cloth, paper, ink, brass. No glass, no glow, no gradient.
4. **Big and plain.** Large text, large targets, plain verbs, sentence case.

### 8.3 Layout

**Desktop (1024 px and wider)**

```
┌──────────────────────────────────────────────────────────────────────────┐
│ ▓ Voice Khata  खाता          English   हिन्दी   தமிழ்          (spine) ▓ │  cloth band, wordmark left,
│ ▓                              ▔▔▔▔▔▔▔                                 ▓ │  language tabs right
├───────────────────────────────┬──────────────────────────────────────────┤
│  CLOTH (voice desk)           │ PAPER (ledger page, red rules)           │
│                               │                                          │
│        ┌───────┐              │  Total baaki                  ₹ 12,450   │
│        │ brass │              │  ═══════════════════════════════════════ │
│        │ seal  │              │  Ramesh                         ₹   300  │
│        └───────┘              │  ───────────────────────────────────────│
│  ─ ─ ─ writing line ─ ─ ─     │  Sunita                         ₹ 1,200  │
│  रमेश को 200 रुपये उधार       │  Karthik                        ₹   850  │
│                               │  Abdul                          ₹    0   │
│  ┌ parchi ─────────────┐      │  Meena                          ₹ 2,100  │
│  │ Ramesh   (existing) │      │                                          │
│  │ ₹ 200    Udhaar     │      │                                          │
│  │ [Save]  [Cancel]    │      │                                          │
│  └─vvvvvvvvvvvvvvvvvvvvv┘      │                                          │
│                               │                                          │
│  Try saying                   │                                          │
│  “Ramesh ko 200 udhaar”       │                                          │
└───────────────────────────────┴──────────────────────────────────────────┘
```

**Customer ledger (after selecting a name, the page turns)**

```
│  ‹ All customers      Ramesh                       baaki ₹ 300         │
│ ┃ Date   ┃ Details        ┃ Udhaar ┃  Jama  ┃ Baaki ┃               │  red double margins
│ ┃ 24 Nov ┃                ┃    500 ┃        ┃   500 ┃               │
│ ┃ 26 Nov ┃                ┃        ┃    200 ┃   300 ┃               │
│ ┃ 29 Nov ┃                ┃    200 ┃        ┃   500 ┃  <- new row writes itself
│ ┃        ┃ Total          ┃    700 ┃    200 ┃   500 ┃  (double underline)
```

**Phone (360 to 600 px)**

```
┌────────────────────────┐
│ Voice Khata   EN हि த  │  cloth band
├────────────────────────┤
│        (cloth)         │
│        [ seal ]        │
│   writing line         │
│   ┌ parchi ─────────┐  │
│   └─────────────────┘  │
│  Today  given ₹1,450   │
│         received ₹600  │
├────────────────────────┤
│  Bolo        │   Khata │  tab bar on cloth, brass underline on active
└────────────────────────┘
```

The seal sits in the thumb zone. The "Khata" tab shows the paper ledger as a full page.

### 8.4 Components

**Brass seal (mic).** 112 px circle (96 px on phones), brass fill, a cloth-coloured microphone glyph drawn as inline SVG, a 4 px darker brass rim. It looks pressed into the cloth: a 2 px inner offset shadow, no blur.
- *Idle:* still, with a slow 4 s "breath" (scale 1 to 1.03). This is the only ambient motion in the app.
- *Listening:* three brass rings expand and fade behind it. If audio level is available, ring size follows the voice; otherwise a steady CSS pulse. The label under it changes from "Tap and speak" to "Listening…".
- *Busy (interpreting, saving):* the glyph is replaced by a small brass spinner ring; the button is disabled.
- *Unsupported or mic blocked:* the seal is dimmed and the typed input appears under it.

**Writing line.** A single ruled line on a paper strip under the seal. What the browser hears is "written" in ink: each new word reveals left to right over 120 ms. Interim words are at 55% ink opacity and become full ink when final. Reserved height for two lines so nothing jumps.

**Parchi (confirmation slip).** `--slip` colour, 2 px corner radius, a torn zigzag bottom edge (CSS `clip-path: polygon(...)`), stepped solid paper-edge shadow. Holds:
- the customer name in Tiro, 28 px, with a plain-text note under it: "Existing customer", "New customer", or "Did you mean Rakesh?" with a small text button for each candidate;
- the amount at 56 px with tabular figures;
- the type word "Udhaar" (red) or "Jama" (green), written, with a red or green rule left of the amount as a second signal;
- two large rectangular buttons, 3 px radius, 56 px tall: **Save** (ink background, slip text) and **Cancel** (outlined);
- name and amount are tappable to edit in place. Edit mode shows a real input.
It enters by dropping 12 px with a slight 1 degree rotation that settles to 0 over 220 ms. No bounce.

**Language tabs.** Three plain text buttons in their own script ("English", "हिन्दी", "தமிழ்"). The active one has a 3 px brass underline. No pills, no segmented control.

**Customer rows.** 56 px tall, a name on the left in Tiro, the balance right-aligned with tabular numerals, a red rule between rows. Balance colour is `--udhaar` when positive, `--jama` when the shopkeeper owes the customer, `--ink` at zero. Zero shows "Clear" in words as well. Colour is never the only signal.

**Ledger table.** Real `<table>` markup for accessibility. Five columns (date, details, udhaar, jama, baaki) separated by double red vertical margins, as on a physical khata. The footer row is a closing total with a **double underline** (two 1 px rules, 2 px apart), the accountant's convention.

**Stamp.** A rectangular double-bordered stamp in `--rule` red, rotated -6 degrees, with the word "Saved" / "दर्ज हुआ" / "பதிவானது" in Tiro. `mix-blend-mode: multiply` so the paper texture shows through. Not a pill, not a badge: a rectangle with 2 px radius and the border drawn twice.

**Notes ("Try saying").** Three example phrases in the selected language, set in the sans at 70% ink as pencilled notes. Static, not animated.

**Sample data action.** A text button "Load sample khata" on the empty ledger page. Not shown once data exists.

### 8.5 Texture and surfaces

- **Cloth:** an inline SVG pattern (a fine woven crosshatch at 6% opacity over `--cloth`). Not a CSS gradient. Stored as a small file in `public/img/`.
- **Paper:** `--paper` with a very faint SVG grain at 4% opacity. Keep it subtle, and never let it reduce text contrast.
- **Edges:** pages and the parchi get a stepped hard shadow (`1px 1px 0`, `2px 2px 0`, `3px 3px 0` in a slightly darker paper tone) to suggest stacked sheets. No blurred soft grey shadows.
- Radii are intentional: 2 px on paper pieces, 3 px on buttons, a full circle on the seal. Different things are shaped differently on purpose.

### 8.6 The signature moment: "the write"

When Save is pressed (or "yes" is heard), in order:

| Time | What happens |
|---|---|
| 0 ms | Buttons lock. `navigator.vibrate(30)` on phones. |
| 0 to 220 ms | The parchi slides toward the ledger and shrinks into the top of the page. |
| 220 to 620 ms | In the customer's row, the amount **writes itself** in ink: a left-to-right reveal (`clip-path`), 400 ms. |
| 620 to 820 ms | The new running balance writes in. The old balance is struck with one thin line. A double underline draws under the customer's total. |
| 820 ms | The stamp lands: scale 1.35 to 1, opacity 0 to 1, over 140 ms, then holds 700 ms and fades over 300 ms. The spoken "Saved" starts here. |

On desktop, this happens in the ledger on the right while the voice desk on the left resets to idle. On phones it plays on the Bolo tab as a short ledger strip with the same sequence.

**Reduced motion:** skip the slide and reveal. Show the finished row and the stamp for 1 s with no transform.

### 8.7 Motion rules

- Non-user-triggered motion is limited to the seal's idle breath. Everything else answers a user action.
- Durations 120 to 400 ms, `cubic-bezier(.2,.7,.2,1)`. No bounce, no parallax, no scroll effects.
- No hover-lift on rows. Hover on desktop darkens the row's background by 4%.
- Respect `prefers-reduced-motion: reduce` globally in `motion.css`.

### 8.8 Balance answer

When the user asks "How much does Ramesh owe?", the answer fills the parchi area as a ledger closing line: the name, then the figure at 56 px, then a double underline. The same sentence is spoken ("Ramesh owes 300 rupees."). A text link "Open Ramesh's ledger" turns the page.

### 8.9 Accessibility details

- Seal is a real `<button>` with an accessible name that changes with state. Space toggles it anywhere outside text inputs.
- `aria-live="polite"` region mirrors: heard text, prompts, results, errors.
- Visible focus ring: 3 px brass on cloth, 3 px ink on paper, offset 2 px.
- Targets at least 48 px. Money columns right-aligned, readable at 200% zoom without horizontal scroll on the customer list.
- The language tabs use `role="tablist"` semantics, the Bolo/Khata tabs too.

### 8.10 Copy (interface and speech)

Plain verbs, sentence case, names for things users know. Same word for the same action throughout: the button says **Save**, the stamp says **Saved**.

| Key | English | हिन्दी | தமிழ் |
|---|---|---|---|
| tagline | Speak. It gets written. | बोलिए, लिख जाएगा। | பேசுங்கள், எழுதிவிடும். |
| seal idle | Tap and speak | दबाइए और बोलिए | தட்டிப் பேசுங்கள் |
| seal listening | Listening… | सुन रहे हैं… | கேட்கிறேன்… |
| udhaar / jama / baaki | Udhaar / Jama / Baaki | उधार / जमा / बाकी | கடன் / வரவு / பாக்கி |
| confirm (spoken) | {name}, {amount} rupees, {type}. Save? | {name}, {amount} रुपये, {type}। सेव करें? | {name}, {amount} ரூபாய், {type}. சேமிக்கவா? |
| Save / Cancel | Save / Cancel | सेव करें / रद्द करें | சேமி / ரத்து |
| stamp | Saved | दर्ज हुआ | பதிவானது |
| ask amount | How much? | कितने रुपये? | எவ்வளவு ரூபாய்? |
| ask name | Whose entry? | किसका खाता? | யாருடைய கணக்கு? |
| ask type | Udhaar or jama? | उधार या जमा? | கடனா வரவா? |
| balance answer | {name} owes {amount} rupees. | {name} का {amount} रुपये बाकी है। | {name} {amount} ரூபாய் தர வேண்டும். |
| account clear | {name}'s account is clear. | {name} का हिसाब साफ़ है। | {name} கணக்கு தீர்ந்தது. |
| not understood | Didn't catch that. Try: "Ramesh 200 udhaar". | समझ नहीं आया। कहिए: "रमेश 200 उधार"। | புரியவில்லை. இப்படிச் சொல்லுங்கள்: "ரமேஷ் 200 கடன்". |
| mic blocked | Allow the microphone in your browser, then tap the seal. | ब्राउज़र में माइक्रोफ़ोन की अनुमति दें, फिर दबाइए। | உலாவியில் மைக்கை அனுமதித்து, மீண்டும் தட்டுங்கள். |
| no Chrome | Voice needs Chrome. You can type the entry instead. | आवाज़ के लिए Chrome चाहिए। आप टाइप कर सकते हैं। | குரலுக்கு Chrome தேவை. தட்டச்சும் செய்யலாம். |
| no voice installed | Spoken replies are not available for this language on this device. Replies show on screen. | इस भाषा में बोलकर जवाब इस डिवाइस पर उपलब्ध नहीं। जवाब स्क्रीन पर दिखेंगे। | இந்த மொழியில் குரல் பதில் இந்தச் சாதனத்தில் இல்லை. பதில்கள் திரையில் தெரியும். |
| empty ledger | No entries yet. Tap the seal and say: "Ramesh ko 200 udhaar". | अभी कोई एंट्री नहीं। दबाइए और कहिए: "रमेश को 200 उधार"। | பதிவுகள் இல்லை. தட்டிச் சொல்லுங்கள்: "ரமேஷ்க்கு 200 கடன்". |

Hindi and Tamil strings must be reviewed by a native reader before the demo (Samritha for Tamil; ask a Hindi speaker for Hindi).

### 8.11 What this design avoids, on purpose

Checked against common generated-UI defaults:
- No cream background with a terracotta accent. The page is yellowed khata paper on dark red cloth, with blue ink and brass.
- No identical rounded cards in a grid. The parchi, the page, the seal and the stamp are four different objects.
- No gradients, no soft grey drop shadows, no glass.
- No pill or badge status boxes, no emoji, no purple.
- No all-caps eyebrow labels, no numbered markers, no middle-dot meta strings, no monospace labels, no arrows on buttons, no single-word accent in headings.
- No scroll-triggered fades. One orchestrated moment, the write.

## 9. Frontend architecture

- **No build step.** Static HTML, CSS and native ES modules. Keeps Docker simple and the code readable by judges.
- **`state.js`:** a tiny store with the state machine in section 7.1. UI modules subscribe, never reach into each other.
- **`i18n.js`:** `t(key, params)` reads the selected locale JSON. The language is stored in `localStorage` (guarded with try/catch).
- **`format.js`:** `Intl.NumberFormat('en-IN')` for rupees (`₹1,00,000`), `Intl.DateTimeFormat` for dates in the active locale, "Today" and "Yesterday" words from locale files.
- **`api.js`:** the only place that calls `fetch`. Same-origin paths. A 10 s timeout. Errors turned into the standard message keys.
- **Rendering:** build DOM with `document.createElement` and `textContent`. No `innerHTML` with any data from users or the server.
- **CSP-friendly:** no inline scripts, no inline `style=""` attributes. Dynamic values go through CSS custom properties set via `element.style.setProperty` and class toggles.

## 10. Security

| Concern | Control |
|---|---|
| SQL injection | Parameterized queries only. Never format SQL with strings. |
| Input abuse | Pydantic limits: text up to 300 chars, name up to 60, amount 1 to 10,000,000, language in a fixed set. |
| XSS | `textContent` only. CSP: `default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; font-src 'self'; connect-src 'self'; frame-ancestors 'none'`. Also `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. |
| Secrets | None required. `.env` is git-ignored. `.env.example` has placeholders only. Run `git log -p` and a secrets grep before submitting. |
| Containers | Non-root users, pinned base images, `.dockerignore`, read-only frontend files. |
| Demo reset | `?reset=true` only works when `ALLOW_DEMO_RESET=true` (default true for the hackathon, documented). |
| Double submit | `client_request_id` uniqueness. |

## 11. Error handling

| Situation | What the user sees | Where handled |
|---|---|---|
| Browser lacks speech recognition | "Voice needs Chrome" plus typed input | `speech.js` |
| Mic permission denied | Instruction message plus typed input | `speech.js` |
| 8 s with no speech | "Didn't hear anything. Tap and try again." | `speech.js` |
| Recognition network error | "Voice needs an internet connection." | `speech.js` |
| Nothing understood | Examples for this language | `state.js` |
| Server unreachable | "Can't reach the khata. Check that the app is running." Parchi stays so nothing is lost. | `api.js` |
| Validation error (400) | The server message in the active language by code | `api.js` |
| Save fails | Parchi returns to CONFIRMING with the error | `state.js` |
| No voice for language | One-time notice, replies shown as text | `speech.js` |

## 12. Testing strategy

**Unit tests (pytest, run in CI and locally)**
- `test_numbers.py`: digits, native digits, Indian grouping, English, Hindi and Tamil words, fractional words, rejection cases.
- `test_parser.py`: table-driven, 45+ rows (below).
- `test_names.py`: phonetic keys equal across scripts, near-match tiers, honorific stripping, Rakesh-versus-Ramesh stays `near`.
- `test_ledger.py`: balances, voided entries excluded, negative balance, today in Asia/Kolkata at midnight edges, idempotent insert.
- `test_api.py`: each endpoint with a temporary database, error shapes, validation limits, seed idempotency.

**Parser table (starting set; expand to 45+ with variants)**

| Language | Input | Intent | Name | Amount |
|---|---|---|---|---|
| en | add 200 credit for Ramesh | ADD_CREDIT | Ramesh | 200 |
| en | Ramesh owes 500 rupees | ADD_CREDIT | Ramesh | 500 |
| en | Ramesh paid 100 | ADD_PAYMENT | Ramesh | 100 |
| en | received 250 from Sunita | ADD_PAYMENT | Sunita | 250 |
| en | two hundred credit Ramesh | ADD_CREDIT | Ramesh | 200 |
| en | one thousand five hundred credit Meena | ADD_CREDIT | Meena | 1500 |
| en | how much does Ramesh owe | QUERY_BALANCE | Ramesh | none |
| en | Sunita balance | QUERY_BALANCE | Sunita | none |
| en | today's total | QUERY_TODAY | none | none |
| en | undo last entry | UNDO | none | none |
| en | Ramesh 200 | ADD_*, missing type | Ramesh | 200 |
| en | hello there | UNKNOWN | none | none |
| hi | रमेश को 200 रुपये उधार | ADD_CREDIT | रमेश | 200 |
| hi | रमेश को दो सौ रुपये उधार | ADD_CREDIT | रमेश | 200 |
| hi | ढाई हज़ार उधार अब्दुल को | ADD_CREDIT | अब्दुल | 2500 |
| hi | रमेश ने 100 दिए | ADD_PAYMENT | रमेश | 100 |
| hi | सुनीता ने डेढ़ सौ रुपये दिए | ADD_PAYMENT | सुनीता | 150 |
| hi | रमेश का कितना बाकी है | QUERY_BALANCE | रमेश | none |
| hi | आज का कुल | QUERY_TODAY | none | none |
| hi | पिछली एंट्री हटाओ | UNDO | none | none |
| hi (roman) | Ramesh ko 200 rupaye udhaar | ADD_CREDIT | Ramesh | 200 |
| hi (roman) | Ramesh ne sau rupaye diye | ADD_PAYMENT | Ramesh | 100 |
| hi | हाँ | YES (when expecting=confirm) | none | none |
| ta | ரமேஷ்க்கு 200 ரூபாய் கடன் | ADD_CREDIT | ரமேஷ் | 200 |
| ta | இருநூறு ரூபாய் கடன் சுனிதா | ADD_CREDIT | சுனிதா | 200 |
| ta | ரமேஷ் 100 ரூபாய் கொடுத்தார் | ADD_PAYMENT | ரமேஷ் | 100 |
| ta | நான் ரமேஷுக்கு 100 கொடுத்தேன் | ADD_CREDIT | ரமேஷ் | 100 |
| ta | ரமேஷ் எவ்வளவு பாக்கி | QUERY_BALANCE | ரமேஷ் | none |
| ta | இன்றைய மொத்தம் | QUERY_TODAY | none | none |
| ta | ஆம் | YES (when expecting=confirm) | none | none |

**Smoke test (`scripts/smoke_test.py`)** against `http://localhost:${APP_PORT:-3000}`: `/health`, seed, interpret an udhaar sentence, save, check balance, void it, check balance again. Uses only the Python standard library.

**Manual voice matrix** (Phase 6 in `tasks.md`): 3 languages × 5 commands, on desktop Chrome and on a phone. Record real transcripts and feed any failures back into the lexicons and tests.

## 13. Docker and operations

- **Compose:** `backend`, `frontend`, and a named volume `khata_data` mounted at `/data` in the backend. Frontend published as `"${APP_PORT:-3000}:80"`. Backend not published. Healthchecks on both. `frontend` waits for `backend` healthy.
- **Backend image:** `python:3.12-slim`, multi-stage, non-root, one uvicorn worker (SQLite and a single writer).
- **Frontend image:** `nginx:1.27-alpine` serving static files with the security headers and the `/api` proxy.
- **Config via env, all optional:** `APP_PORT`, `DB_PATH=/data/khata.db`, `ALLOW_DEMO_RESET`, `LLM_API_KEY`, `LOG_LEVEL`.
- **Windows and OneDrive:** keep the repo outside OneDrive (`C:\dev`). Use a named volume, not a bind mount, for data.
- **Demo mode logging:** log each interpreted utterance (text, intent, confidence) at INFO, to help tune lexicons. Never log anything else personal.

## 14. Risks and mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Tamil or Hindi recognition mishears names or numbers | High | Confirmation parchi, multiple alternatives, phonetic matching, typed correction. |
| No Tamil or Hindi voice installed on the demo laptop | Medium | Text-only reply mode, test on Android, record the demo on the device that speaks all three. |
| Chrome speech needs internet | Medium | State in README and demo. Do the recording on a stable connection. |
| Mic blocked or wrong device in the demo | Medium | Rehearse. Typed fallback exists. Have a second take. |
| Port 3000 busy on a judge's machine | Medium | `APP_PORT` override, documented. |
| Scope creep | High | Out-of-scope list in `requirements.md`. Only the R-numbered flow is built. |
| Antigravity says "done" without running Docker | High | Verify yourself on a fresh clone after every phase. |
| UI polish eats the time | Medium | Build function first (Phases 1 to 3), then design (Phase 4), with a fixed time box. |
