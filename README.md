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
2. **Stay hands-free:** After every completed action (saving an entry, answering a balance or top-owed query, correcting a parchi, opening a customer's ledger, or switching languages by saying `"Hindi"`, `"Tamil"`, or `"English"`), Voice Khata automatically listens for your next command 400 ms after finishing its spoken reply.
3. **Every step works by voice:**
   - **Add & confirm:** `"Ramesh 200 credit"` -> hear the parchi read-back -> say `"Yes"`.
   - **Correct at confirm step:** `"No, 300"`, `"No, Rakesh"`, `"Change amount to 300"`, or `"Credit nahi, payment"`.
   - **Answer missing slots:** `"One"` / `"Credit"` or `"Two"` / `"Payment"`.
   - **Choose between matching customers:** `"One"`, `"Two"`, `"First"`, `"Second"`, or the customer's balance.
   - **Confirm large amounts (> ₹1,00,000):** Say `"Confirm"` / `"पक्का"` / `"உறுதி"`.
   - **Navigate & query:** `"How much does Ramesh owe?"`, `"Who owes the most?"`, `"Total baaki"`, `"Show Sunita's khata"`, `"Back"`.
   - **End or pause:** Say `"Stop"` / `"Bas"` / `"போதும்"` to end the session. The session also pauses automatically after 20 seconds of silence or 3 empty recognition turns; tap the seal or press `Space` to resume.

## Project Structure

- `frontend/` — Static HTML, CSS, and ES modules served by Nginx (with CSP headers and `/api/` proxy)
- `backend/` — FastAPI + SQLite service with deterministic multilingual NLU (`app/nlu/`) and ledger services (`app/services/`)
- `specs/` — Requirements, design, tasks, and voice-first addendum
- `scripts/` — `try_parser.py` and stdlib-only `smoke_test.py`
