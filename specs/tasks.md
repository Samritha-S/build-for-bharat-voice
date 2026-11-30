# Voice Khata: Tasks

Companion to `requirements.md` (what) and `design.md` (how). Requirement IDs (R1 ...) point back to the requirements.

**Budget:** about 10 hours of work, in the order below. **Deadline:** 30 Nov 2026, 11:59 pm. Aim to submit with 2 hours spare.

## How to work with Antigravity

1. Put these three files in `specs/` in the repo and commit them.
2. Give Antigravity **one phase per prompt**, using this template:
   ```
   Read specs/requirements.md, specs/design.md and specs/tasks.md first.
   Implement Phase N of tasks.md only. Follow design.md exactly, including
   the design rules in section 8 for any UI work. Do not add features outside
   the requirements. Run the tests listed for this phase and show the output.
   If you cannot run Docker in your sandbox, say so plainly and do not claim
   it was verified. List the files you changed when done.
   ```
3. After each phase: run the tests yourself, commit, push, and tick the boxes here.
4. **Docker is verified by you**, on a fresh clone, at the end of Phases 2, 5 and 9. Antigravity's sandbox may not run it.
5. If you are behind schedule, cut in this order: R15 (LLM assist), CI workflow, R10 (undo), live link, near-match asking (keep exact matching). Never cut: confirm-before-save, three languages, persistence, the no-keys Docker start, the demo video, the deck.

---

## Phase 0. Prepare (about 15 min)

- [ ] 0.1 Create `specs/` in the repo and add `requirements.md`, `design.md`, `tasks.md`.
- [ ] 0.2 Confirm the existing skeleton still starts with `docker compose up --build` (it did on the fresh clone).
- [ ] 0.3 Add the `APP_PORT` mapping (`"${APP_PORT:-3000}:80"`) and the README troubleshooting line for a busy port. (R14.2)
- [ ] 0.4 Commit and push: `chore: add specs and port override`.

**Done when:** specs are in the repo and the skeleton still runs.

---

## Phase 1. Language understanding (about 1.5 h)

Backend only. No database, no UI. Everything is testable with pytest.

- [ ] 1.1 `nlu/normalize.py`: Unicode NFC, lowercase Latin, convert Devanagari and Tamil digits, strip punctuation and thousands commas, tokenise. (R1.3)
- [ ] 1.2 `nlu/lexicon/en.json`, `hi.json`, `ta.json` with the keys in design 6.2, and a loader. (R9.4)
- [ ] 1.3 `nlu/numbers.py`: digits, native digits, number words, the accumulator algorithm, fractional words, rejection of 0 and over 10,000,000. (R1.3)
- [ ] 1.4 `nlu/parser.py`: intent rules and tie-breaks from design 6.4, slot extraction, missing slots, confidence, trying `alternatives`. (R1, R2, R4, R6, R7, R10)
- [ ] 1.5 `nlu/translit.py` and `nlu/names.py`: Devanagari and Tamil to Latin, phonetic key, honorifics, Tamil suffix stripping, matching tiers as pure functions that take a list of candidate keys. (R5)
- [ ] 1.6 Tests: `test_numbers.py`, `test_parser.py` (the table in design 12, expanded to **45 or more** rows), `test_names.py`. Include the Ramesh versus Rakesh case.
- [ ] 1.7 Add `requirements-dev.txt` (pytest, httpx, ruff). Run `ruff check` clean.

**Done when:** `pytest` passes locally with 95% or more of the parser table, and a manual run of the parser on 10 sentences you type looks right.

---

## Phase 2. Database, ledger service and API (about 1.25 h)

- [ ] 2.1 `config.py`, `db.py`: schema from design 4, WAL mode, foreign keys, created on startup if missing. Path from `DB_PATH` (default `/data/khata.db`; tests use a temp file). (R13)
- [ ] 2.2 `services/customers.py`: find by phonetic key, create, add alias. (R5)
- [ ] 2.3 `services/ledger.py`: idempotent insert by `client_request_id`, balances, per-customer entries with running balance, today's summary in Asia/Kolkata, void. (R3, R6, R7, R8, R10)
- [ ] 2.4 `schemas.py` with limits from design 10, and routes: `/health`, `/api/voice/interpret`, `/api/entries`, `/api/entries/{id}/void`, `/api/customers`, `/api/customers/{id}`, `/api/summary/today`. One error shape everywhere.
- [ ] 2.5 `services/seed.py` and `POST /api/demo/seed`: 5 customers (Ramesh, Sunita, Karthik, Abdul, Meena) with about 2 to 4 entries each across the last 7 days, aliases in Latin, Devanagari and Tamil for at least three of them. Does nothing if data exists. `?reset=true` only when `ALLOW_DEMO_RESET=true`. (R11)
- [ ] 2.6 Add `tzdata` to runtime requirements.
- [ ] 2.7 Update compose: named volume `khata_data` at `/data`, backend healthcheck on `/health`.
- [ ] 2.8 Tests: `test_ledger.py`, `test_api.py`. Cover idempotency, voiding, negative balance, midnight edge for "today", validation errors.
- [ ] 2.9 `scripts/smoke_test.py` (stdlib only): health, seed, interpret, save, balance, void, balance.

**Done when:** pytest passes, and **you** run on a fresh clone: `docker compose up --build`, then `python scripts/smoke_test.py`, then `docker compose down` and `up` again to see the data survived. (R13, R14)

---

## Phase 3. Voice flow, functional UI (about 2 h)

Make it work end to end first, with plain but clean styling. Visual design comes in Phase 4.

- [ ] 3.1 Replace the skeleton `index.html` and `app.js` with the module layout in design 3 and 9. No inline scripts or `style=""` attributes. (CSP)
- [ ] 3.2 `i18n.js` plus `locales/en.json`, `hi.json`, `ta.json` using the copy table in design 8.10. Language tabs switch recognition language, spoken language and UI text with no reload; remember the choice. (R9)
- [ ] 3.3 `speech.js`: recognition with interim results and 3 alternatives, error mapping, 8 s silence timeout, voice selection with fallback, `voiceschanged` handling, TTS with `cancel()` before speaking. (R12)
- [ ] 3.4 `state.js`: the state machine from design 7.1. Speak the prompt, then listen after the utterance ends. Barge-in on tap. Buttons and voice both work on the parchi. (R3, R4)
- [ ] 3.5 `api.js`: the only fetch caller, 10 s timeout, error key mapping.
- [ ] 3.6 Parchi functionality: name and amount editable in place, Save and Cancel, "Existing customer", "New customer", "Did you mean ...?" with candidate buttons, large-amount warning above ₹1,00,000 requiring a button. (R3, R5)
- [ ] 3.7 Answers: balance, today's total, undo confirmation. (R6, R7, R10)
- [ ] 3.8 Ledger: customer list sorted by balance, total baaki, customer detail table with running balance, "Load sample khata" when empty. (R8, R11)
- [ ] 3.9 Typed fallback input that feeds the same parchi when speech is unavailable or blocked. (R12)
- [ ] 3.10 Render everything with `textContent`. Add the nginx CSP and security headers. (N4)

**Done when:** in desktop Chrome with the stack running, you can do the full flow in English: add udhaar by voice, confirm by voice, see it in the ledger, ask a balance, ask today's total. Try Hindi and Tamil too, even if recognition is rough.

---

## Phase 4. UI design pass (about 1.5 h, fixed time box)

Read `design.md` section 8 in full before starting. Apply it. This phase changes how things look and move, not how they work.

- [ ] 4.1 Fonts: install `@fontsource` packages for Tiro Devanagari Hindi, Tiro Tamil, Hind, Hind Madurai, copy the woff2 files and OFL licences into `frontend/public/fonts/`, commit them. `@font-face` with `font-display: swap`, selected by `html[lang]`. Check that ₹ renders.
- [ ] 4.2 `css/tokens.css`: the colour tokens, type scale, spacing, radii, stepped-shadow tokens from design 8.2 and 8.5.
- [ ] 4.3 Cloth and paper surfaces from SVG patterns (not CSS gradients). Spine band with wordmark and language tabs (text tabs with a brass underline). (8.3, 8.5)
- [ ] 4.4 Brass seal with idle, listening, busy and disabled states. Add the audio-level ring animation as a progressive enhancement with a CSS pulse fallback. (8.4)
- [ ] 4.5 Writing line with word-by-word ink reveal, interim at 55% opacity. (8.4)
- [ ] 4.6 Parchi: torn edge via `clip-path`, stepped shadow, enter animation, large type for name and amount, red or green rule for the type. (8.4)
- [ ] 4.7 Ledger page: red ruled lines, double red margins, tabular numerals, double-underline closing total, page-turn between list and customer view. (8.3, 8.4)
- [ ] 4.8 **The write**: the sequence in design 8.6 (slide, ink reveal, balance strike, double underline, stamp) with vibration on phones. (8.6)
- [ ] 4.9 Phone layout with the Bolo and Khata tabs; seal in the thumb zone; test at 360 px. (8.3)
- [ ] 4.10 `motion.css` with the `prefers-reduced-motion` path. Focus rings. `aria-live` region. Contrast check on every colour pair. (8.7, 8.9)
- [ ] 4.11 Review against design 8.11: no gradients, pills, badges, emoji, purple, soft grey shadows, all-caps labels, identical card grids.
- [ ] 4.12 Take screenshots (desktop and phone) for the README and the deck.

**Done when:** a stranger can tell what the app is in 3 seconds, the write moment feels satisfying, and the phone layout is usable one-handed. **Stop at the time box** even if you have more ideas.

---

## Phase 5. Integration, Docker, docs (about 45 min)

- [ ] 5.1 Frontend Dockerfile copies fonts and locales; confirm no network is needed at build time except base images and pip.
- [ ] 5.2 README: what it is, screenshots, quick start (two commands), `APP_PORT` note, example phrases in all three languages, architecture in under 15 lines, honest limits (Chrome, internet for speech, voices, whole rupees), how to run tests, repo layout, credits and font licences. (N8)
- [ ] 5.3 `.env.example` with only optional variables. `.gitignore` covers `.env`, `__pycache__`, `.venv`, `*.log`, `node_modules`.
- [ ] 5.4 `.github/workflows/ci.yml`: run pytest and `docker compose build`. (S)
- [ ] 5.5 Secrets check: `git grep -nEi "api[_-]?key|secret|token|password"` and `git log -p | grep -Ei "api[_-]?key=.{8,}"` return nothing real.

**Done when:** the fresh-clone checklist below passes.

### Fresh-clone checklist (repeat before submitting)
```
cd C:\dev
Remove-Item -Recurse -Force test-clone -ErrorAction SilentlyContinue
git clone https://github.com/Samritha-S/build-for-bharat-voice.git test-clone
cd test-clone
docker compose up --build
```
- [ ] No `.env` file exists, and it starts anyway.
- [ ] `http://localhost:3000/health` returns `{"status":"ok"}`.
- [ ] Page loads, "Load sample khata" fills the ledger.
- [ ] `python scripts/smoke_test.py` passes.
- [ ] `docker compose down` then `up` again: data is still there.
- [ ] `APP_PORT=3100` variant works.

---

## Phase 6. Real voice testing and tuning (about 1 h)

Use real speech, not typed text. Use desktop Chrome, then a phone if you can.

- [ ] 6.1 Run this matrix. Each cell is pass or fail, with the transcript Chrome returned.

| Command | English | Hindi | Tamil |
|---|---|---|---|
| Add udhaar ("Ramesh, 200") | | | |
| Add jama ("Ramesh paid 100") | | | |
| Ask a balance | | | |
| Ask today's total | | | |
| Say yes and no at the confirm step | | | |

- [ ] 6.2 For every failure, add the real transcript to the parser test table first, then fix the lexicon or rule. This is the highest-value hour of the project.
- [ ] 6.3 Test name matching: say the same customer in two scripts, and Ramesh then Rakesh.
- [ ] 6.4 Test the failure paths: block the mic, speak nothing for 8 s, mumble, stop the backend and press Save.
- [ ] 6.5 Check which languages speak replies on the machine you will record on. If Tamil has no voice, record the demo on the Android phone or screen-record the phone.
- [ ] 6.6 Have a Tamil reader and a Hindi reader check the interface strings.

**Done when:** every **M** requirement has a pass in at least one language, and each language has at least the add-udhaar and balance flows working reliably.

---

## Phase 7. Demo video (about 45 min)

Up to 3 minutes. Public or unlisted on YouTube. Show the product working. Aim for 2:45. Record on the machine that speaks all three languages; use the sample khata so nothing is empty.

**Script**

| Time | Scene | What you say or do |
|---|---|---|
| 0:00 to 0:20 | The problem | One or two sentences: shopkeepers keep a paper khata because typing apps do not fit their hands or their language. Show the app as the answer. |
| 0:20 to 0:35 | Runs anywhere | Terminal: `git clone`, `docker compose up --build`, no keys. Cut to the app. (Pre-recorded, sped up.) |
| 0:35 to 1:15 | Tamil add | Switch to Tamil. Say an udhaar entry. Parchi appears and is read back. Say yes. The write and the stamp. |
| 1:15 to 1:45 | Hindi payment | Switch to Hindi. Say a jama entry for the same customer in Devanagari: the app picks the existing customer. Confirm. |
| 1:45 to 2:15 | Questions | Ask a balance. Ask today's total. Open the customer ledger to show the running balance. |
| 2:15 to 2:35 | Safety net | Say a name close to an existing one: "Did you mean ...?" Correct it. Show that nothing is saved without confirming. |
| 2:35 to 2:50 | Close | Data survives a restart, no keys, three languages, one flow. What comes next in one sentence. |

- [ ] 7.1 Rehearse twice. Do a take with real voice, no cuts in the voice sections.
- [ ] 7.2 Upload to YouTube (public or unlisted), title "Voice Khata: a voice-first digital khata for Indian shopkeepers". Put the GitHub link in the description. Confirm it plays while logged out.
- [ ] 7.3 Check the length is under 3:00.

---

## Phase 8. Pitch deck (about 1 h)

A PDF. Cover the problem, your users, what the product depends on, and what comes next. Check "See all rules" for any other required sections. Use your own screenshots. Keep text short; one idea per slide.

| Slide | Content |
|---|---|
| 1 | Name, tagline, one-line description, your name and college. |
| 2 | **The problem.** The paper khata, with what goes wrong. Cite any statistic you use, and only use ones you have verified from a source you can name. |
| 3 | **The user.** Suresh the shopkeeper: context, language, constraints. A real conversation with a shopkeeper beats a made-up persona, so add a quote if you can get one today. |
| 4 | **The solution.** The one flow: speak, confirm, save, ask. |
| 5 | **See it.** Two or three screenshots (parchi, the ledger, a Tamil screen). |
| 6 | **How it works and what it depends on.** Browser speech recognition, rule-based understanding, SQLite, Docker. No paid keys. Be honest that Chrome speech needs internet. |
| 7 | **Why it is built this way.** Confirm-before-save, multi-script name matching, three languages. |
| 8 | **Limits and risks.** Recognition accuracy, voices on some devices, whole rupees only. Honest is better than polished. |
| 9 | **What comes next.** Reminder messages, UPI payment links, offline recognition, more languages, a hosted version. |

- [ ] 8.1 Build the deck, export to PDF, check it opens and the text is readable.
- [ ] 8.2 Avoid purple in the deck. Match the app's palette (cloth red, paper, ink blue, brass).

---

## Phase 9. Submit (about 30 min, then stop)

- [ ] 9.1 Repo is **public**, latest code pushed to `main`, specs and README present.
- [ ] 9.2 Fresh-clone checklist passes one last time.
- [ ] 9.3 YouTube link plays logged out.
- [ ] 9.4 PDF deck uploaded.
- [ ] 9.5 Optional live link, only if it works without keys (see stretch below).
- [ ] 9.6 Open the submission form, fill every field, **submit**, and screenshot the confirmation.
- [ ] 9.7 After submitting, do not change the repo unless the rules allow it.

---

## Stretch (only if everything above is done)

- [ ] S1. **Live link** (small bonus). Hosting needs HTTPS for the microphone. Add a single-container mode where FastAPI serves the static files, deploy that Dockerfile to a free container host, and test the mic over HTTPS. If it takes more than 45 minutes, drop it.
- [ ] S2. **R15** optional LLM assist, off by default, behind an interface, falling back to rules on any error. Tests mock the client. Never required.
- [ ] S3. Rename a customer, merge two customers.
- [ ] S4. Export a customer's khata as a printable page.

---

## Progress log

Keep one line per finished phase so you can see where you are.

| Phase | Finished at | Notes |
|---|---|---|
| 0 | | |
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
| 5 | | |
| 6 | | |
| 7 | | |
| 8 | | |
| 9 | | |
