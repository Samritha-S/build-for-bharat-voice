# Voice Khata — Voice-First Digital Bahi-Khata

> **Speak. It gets written.** (हिन्दी: बोलिए, लिख जाएगा। / தமிழ்: பேசுங்கள், எழுதிவிடும்.)

Voice Khata is a zero-secret, voice-first ledger for Indian shopkeepers supporting **English (`en-IN`)**, **Hindi (`hi-IN`)**, and **Tamil (`ta-IN`)** using browser speech recognition (`SpeechRecognition`), spoken read-backs (`speechSynthesis`), a deterministic rule-based NLU engine, and SQLite.

## Quick Start

```bash
cp .env.example .env   # optional — runs without .env or any API keys
docker compose up --build
```

Open **http://localhost:3000** in your browser.

> **Port 3000 busy?** Override the host port with `APP_PORT=3100 docker compose up --build` (or `$env:APP_PORT=3100; docker compose up --build` in PowerShell) and open `http://localhost:3100`.

> **Mic & Browser Note:** Use **Google Chrome** (or a Chromium-based browser) and open the app via **`http://localhost:3000`** (not a LAN IP over HTTP), as browsers require a secure context (`localhost` or HTTPS) for microphone access and Web Speech API support.

## One-Tap Start & Hands-Free Session

Browsers do not allow web pages to open the microphone or play speech audio until the user interacts with the page once.

1. **Tap the brass seal once** (or press `Space`). Voice Khata greets you (`"Ready. Tell me an entry or ask a balance."`) and opens the microphone.
2. **Stay hands-free:** After every completed action (saving an entry, answering a balance or top-owed query, correcting a parchi, opening a customer's ledger, or switching languages by saying `"Hindi"`, `"Tamil"`, or `"English"`), Voice Khata automatically listens for your next command 600 ms after finishing its spoken reply.
3. **Every step works by voice:**
   - **Add & confirm:** `"Ramesh 200 credit"` -> hear the parchi read-back -> say `"Yes"`, or say a trailing confirm word in one breath (`"Ramesh 200 credit yes"` / `"save"` / `"सेव"` / `"சரி"`).
   - **Guarded quick save with a 3-second veto:** Enabled by default under `Settings`. On a first-utterance complete entry (exact match to an existing customer, confidence >= 0.85, amount <= ₹5,000, and no correction), Voice Khata speaks the read-back ending in `"Saving."` and opens a 3-second veto window with a shrinking rule and Cancel button — saying `"No"`, `"Cancel"`, `"Stop"`, or `"Change ..."` cancels or corrects it, while silence or `"Yes"` saves it. New customers, near matches, clarified entries, amounts above ₹5,000, and lower-confidence parses always wait for explicit confirmation.
   - **Correct at confirm step:** `"No, 300"`, `"No, Rakesh"`, `"Change amount to 300"`, or `"Credit nahi, payment"`.
   - **Answer missing slots:** `"One"` / `"Credit"` or `"Two"` / `"Payment"`.
   - **Choose between matching customers:** `"One"`, `"Two"`, `"First"`, `"Second"`, or the customer's balance.
   - **Confirm large amounts (> ₹1,00,000):** Say `"Confirm"` / `"पक्का"` / `"உறுதி"`.
   - **Navigate & query:** `"How much does Ramesh owe?"`, `"Who owes the most?"`, `"Total baaki"`, `"Show Sunita's khata"`, `"Back"`.
   - **End or pause:** Say `"Stop"` / `"Bas"` / `"போதும்"` to end the session.

## Shop Mode, Auto Language & Settings

Expand **`Settings`** beneath the brass seal to toggle **Shop mode**, **Auto language**, and **Quick save** (all **ON by default** and remembered in `localStorage`):

1. **Attention window & wake word (`"Khata"`):**
   - Before a session starts, Voice Khata reminds you: `"Tap the seal once to start. Then say Khata."`
   - Once started, tapping the brass seal, pressing `Space`, or saying **`"Khata"`** (`"खाता"`, `"खाते"`, `"बही"`, `"कथा"`, `"काटा"`, `"கணக்கு"`, `"கதா"`, `"காதா"`, `"காட்டா"`, `"Hey Khata"`, `"Hello Khata"`, `"OK Khata"`) opens the attention window.
   - The window stays open for **12 seconds** after every accepted command, answer, save, or spoken reply ends, and for **30 seconds** while a confirmation or clarifying question is waiting for an answer.
   - When the window closes, Voice Khata keeps listening quietly (`"Say Khata, or tap"`) and ignores anything that does not begin with a wake word.
2. **Auto language:**
   - Parses utterances across English, Hindi, and Tamil lexicons (including Romanised Hindi/Tamil in English mode), probes alternative recognizer languages after 2 consecutive unrecognised utterances, and respects a 120-second lock after manual tab clicks or spoken language switches.
3. **Proximity loudness gate & result filters:**
   - Calibrates ambient shop noise over the first 1.5 s and continuously tracks a 10 s non-speech noise floor, rejecting distant speech below `+8 dB` (`2.5×` floor), clips shorter than `400 ms`, echoes of the app's own spoken replies, and low-confidence fragments. Automatically steps aside if Web Audio microphone sharing is unavailable on a device.
4. **Silent on unknown speech & `?debug=1` panel:**
   - Unrecognised background speech never triggers spoken error loops or increments slip failure counters; it appears faintly on the writing strip for 1.5 s and clears.
   - Append **`?debug=1`** to the URL (`http://localhost:3000/?debug=1`) to view the live noise-floor meter and millisecond event log (including wake-word match attempts, auto-language probes/locks, and quick-save events).

## Project Structure

- `frontend/` — Static HTML, CSS, and ES modules served by Nginx (with CSP headers and `/api/` proxy)
- `backend/` — FastAPI + SQLite service with deterministic multilingual NLU (`app/nlu/`) and ledger services (`app/services/`)
- `specs/` — Requirements, design, tasks, and voice-first addendum
- `scripts/` — `try_parser.py` and stdlib-only `smoke_test.py`
