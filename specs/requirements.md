# Voice Khata: Requirements

> Tagline: **Speak. It gets written.** (हिन्दी: बोलिए, लिख जाएगा। / தமிழ்: பேசுங்கள், எழுதிவிடும்.)

## 1. Problem

Millions of small shopkeepers in India (kirana stores, tea stalls, tailors, vegetable sellers) run on **udhaar**: goods given on credit, repaid later in small amounts. Most of them track it in a paper khata, because phone apps ask them to type, tap through forms, and read English menus.

Paper khatas fail in predictable ways: pages get lost, entries are disputed, and the owner cannot answer "how much does Ramesh owe me?" while serving a queue. The shopkeeper's hands are busy, their phone is cheap, and their strongest language is not English.

**Voice Khata** lets the shopkeeper say the entry out loud, in their own language, and have it written down correctly.

## 2. Users

| Who | Context | What they need |
|---|---|---|
| **Primary: the shopkeeper** (Suresh, 45, runs a kirana store in Salem) | Behind the counter, hands full, customers waiting, speaks Tamil or Hindi, limited English, mid-range Android phone | Add an entry in under 10 seconds without typing. Ask a balance without searching a list. |
| **Secondary: the shopkeeper's helper or family member** | Same phone, mixed language | Same flow, with no setup or login. |

**Theme:** Livelihoods and small business.
**Brief fit:** the task (record-keeping) is normally done by typing and filling forms. Here it is done entirely by speaking.

## 3. Scope

### In scope (the one core flow)
Speak an entry, confirm it, save it, then ask a question by voice and hear the answer. Across English, Hindi and Tamil.

### Out of scope (say this in the pitch deck, do not build it)
Login or accounts, multiple shops, payments or UPI integration, SMS or WhatsApp reminders, GST or invoices, cloud sync, editing old entries (only undo of the last entry), paise or decimal amounts, offline speech recognition.

## 4. Glossary

| Term | Meaning |
|---|---|
| **Khata** | The ledger book. |
| **Udhaar** (Tamil: கடன்) | Goods given on credit. The customer now owes the shopkeeper. Increases the customer's balance. |
| **Jama** (Tamil: வரவு) | A payment received from the customer. Decreases the balance. |
| **Baaki** (Tamil: பாக்கி) | The balance still owed. `baaki = total udhaar − total jama`. |
| **Parchi** | The small slip shown for confirmation before an entry is saved. |
| **Entry** | One udhaar or jama record. |

## 5. Functional requirements

Each requirement uses the form **WHEN** (trigger) **THE SYSTEM SHALL** (behaviour). IDs are referenced by `tasks.md`.

Priority: **M** = must have, **S** = should have, **C** = could have.

### R1. Add an udhaar entry by voice (M)
**User story:** As a shopkeeper, I say "Ramesh ko 200 rupaye udhaar" so that Ramesh's balance goes up by ₹200.

1. WHEN the user speaks a sentence containing a customer name, an amount and an udhaar keyword, THE SYSTEM SHALL interpret it as an udhaar entry with that name and amount.
2. THE SYSTEM SHALL accept the words in any order ("200 udhaar Ramesh" and "Ramesh ko 200 udhaar" are the same).
3. THE SYSTEM SHALL accept amounts as digits (`200`), Indian digit grouping (`1,500`), native digits (`२००`, `௨௦௦`) or number words in the selected language ("do sau", "இருநூறு", "two hundred").
4. THE SYSTEM SHALL ignore currency words (rupees, rupaye, रुपये, ரூபாய், ₹, Rs).
5. THE SYSTEM SHALL treat the same sentence differently by speaker perspective where the language marks it. "I gave Ramesh 100" (Tamil: கொடுத்தேன், Hindi: "को दिए") is udhaar.

### R2. Add a jama (payment) entry by voice (M)
1. WHEN the user speaks a sentence with a name, an amount and a payment keyword ("Ramesh ne 100 diye", "Ramesh paid 100", "ரமேஷ் 100 கொடுத்தார்"), THE SYSTEM SHALL interpret it as a payment entry.
2. WHEN the sentence says the customer gave money (Hindi "ने … दिए", Tamil கொடுத்தார் / கொடுத்தான்), THE SYSTEM SHALL treat it as jama.

### R3. Confirm before saving (M)
**Reason:** speech recognition is imperfect and money is involved.
1. WHEN an entry is interpreted, THE SYSTEM SHALL NOT save it. It SHALL show a parchi with customer, amount, type, and whether the customer is new or existing.
2. THE SYSTEM SHALL read the parchi aloud in the selected language ("Ramesh, ₹200, udhaar. Save?").
3. WHEN the user says yes (haan / yes / ஆம்), THE SYSTEM SHALL save the entry. WHEN the user says no (nahi / no / இல்லை), THE SYSTEM SHALL discard it.
4. THE SYSTEM SHALL always offer Save and Cancel buttons and editable name and amount fields as an alternative to voice.
5. WHEN an amount is above ₹1,00,000, THE SYSTEM SHALL add an extra warning line on the parchi and require a button press (voice "yes" alone is not enough).

### R4. Ask for what is missing (M)
1. WHEN the amount is missing, THE SYSTEM SHALL ask "How much?" and listen again.
2. WHEN the name is missing, THE SYSTEM SHALL ask "Whose entry?" and listen again.
3. WHEN the type is missing (name and amount only), THE SYSTEM SHALL ask "Udhaar or jama?" and listen again.
4. WHEN the user's follow-up is only a number, only a name, or only a type word, THE SYSTEM SHALL merge it into the pending entry.
5. WHEN nothing is understood twice in a row, THE SYSTEM SHALL show example phrases for the selected language.

### R5. Recognise the same customer across scripts (M)
**Reason:** speech recognition may return "Ramesh", "रमेश" or "ரமேஷ்" for the same person.
1. WHEN a spoken name matches an existing customer by sound (after transliteration), THE SYSTEM SHALL select that customer and show it as existing.
2. WHEN a spoken name is close but not identical in sound (for example Ramesh and Rakesh), THE SYSTEM SHALL ask "Did you mean Rakesh?" and SHALL NOT auto-select.
3. WHEN no customer matches, THE SYSTEM SHALL show the parchi as a new customer and create one on save.
4. WHEN the user confirms a match, THE SYSTEM SHALL remember the spoken spelling as an alias for that customer.
5. THE SYSTEM SHALL strip honorifics (bhai, ji, anna, akka, sir, uncle and similar) from names.

### R6. Ask a balance by voice (M)
1. WHEN the user asks "Ramesh ka kitna baaki hai", "How much does Ramesh owe" or "ரமேஷ் எவ்வளவு பாக்கி", THE SYSTEM SHALL show and speak Ramesh's balance.
2. WHEN the balance is zero, THE SYSTEM SHALL say the account is clear.
3. WHEN the balance is negative (customer paid ahead), THE SYSTEM SHALL say the shopkeeper owes the customer.
4. WHEN the customer is not found, THE SYSTEM SHALL say so and offer the nearest matches.

### R7. Ask for today's total by voice (M)
1. WHEN the user says "Aaj ka total", "Today's total" or "இன்றைய மொத்தம்", THE SYSTEM SHALL show and speak today's udhaar given, payments received and the number of entries.
2. "Today" SHALL be the calendar day in Asia/Kolkata.

### R8. Ledger screen (M)
1. THE SYSTEM SHALL list every customer with their current balance, largest balance first.
2. WHEN a customer is selected, THE SYSTEM SHALL show their entries as a ledger with date, udhaar column, jama column and running balance.
3. THE SYSTEM SHALL show the total owed to the shopkeeper across all customers.
4. THE SYSTEM SHALL work on a 360 px wide phone screen and on a desktop.

### R9. Three languages (M)
1. THE SYSTEM SHALL support English (en-IN), Hindi (hi-IN) and Tamil (ta-IN).
2. WHEN the language is switched, THE SYSTEM SHALL change speech recognition language, spoken replies, and all interface text at once, without a page reload.
3. THE SYSTEM SHALL remember the last language on this device.
4. THE SYSTEM SHALL still understand common English words inside Hindi or Tamil speech (rupees, credit, total, balance).

### R10. Undo the last entry (S)
1. WHEN the user says "undo", "pichli entry hata do" or "கடைசி பதிவை நீக்கு", THE SYSTEM SHALL show the last entry on a parchi and ask to remove it.
2. WHEN confirmed, THE SYSTEM SHALL mark it voided (kept in the database, excluded from balances).

### R11. Demo data (M)
1. THE SYSTEM SHALL provide a "Load sample khata" action that creates five customers with a week of entries.
2. WHEN the database already has data, THE SYSTEM SHALL NOT overwrite it unless the user explicitly resets.
3. Judges SHALL be able to see a populated ledger within 5 seconds of opening the app.

### R12. Voice output and graceful fallback (M)
1. WHEN the browser has no speech recognition, THE SYSTEM SHALL show a clear message ("Voice needs Chrome") and still allow typing an entry into the same parchi form.
2. WHEN the microphone is blocked, THE SYSTEM SHALL explain how to allow it and offer typed input.
3. WHEN the device has no voice for the selected language, THE SYSTEM SHALL show the reply as text instead and tell the user once that spoken replies are unavailable for that language.
4. WHEN no speech is heard for 8 seconds, THE SYSTEM SHALL stop listening and say so.

### R13. Persistence (M)
1. THE SYSTEM SHALL store data in SQLite on a Docker volume.
2. WHEN the containers restart, THE SYSTEM SHALL keep all customers and entries.

### R14. Runs anywhere with no setup (M)
1. WHEN a judge runs `git clone` then `docker compose up --build` on a clean machine, THE SYSTEM SHALL start and be usable at `http://localhost:3000` with **no API keys and no `.env` file**.
2. WHEN port 3000 is busy, THE SYSTEM SHALL start on another port set by `APP_PORT`.
3. THE REPOSITORY SHALL contain no secrets, in files or git history.

### R15. Optional language-model assist (C)
1. WHEN `LLM_API_KEY` is set AND the rule-based parser has low confidence, THE SYSTEM MAY ask an LLM to interpret the sentence.
2. THE SYSTEM SHALL fall back to rules on any LLM error or timeout.
3. THE SYSTEM SHALL work fully without this feature. It is off by default.

## 6. Non-functional requirements

| ID | Area | Requirement |
|---|---|---|
| N1 | **Speed** | Interpreting an utterance takes under 300 ms on the server. From end of speech to the parchi appearing is under 1.5 s. |
| N2 | **Accuracy target** | The rule parser passes 95% or more of the test table (45+ sentences across the three languages). |
| N3 | **Accessibility** | Text contrast WCAG AA. All controls at least 48 px touch target. Full keyboard operation (Space toggles the mic). Status changes announced through an `aria-live` region. `prefers-reduced-motion` respected. Never use colour as the only signal. |
| N4 | **Security** | Parameterized SQL only. Pydantic validation with length and range limits. All user text rendered with `textContent`, never `innerHTML`. Content-Security-Policy and security headers on nginx. Containers run as non-root. No secrets in the repo. |
| N5 | **Privacy** | No analytics, no third-party scripts, no external fonts. State plainly in the README that Chrome's speech recognition sends audio to Google's servers and needs an internet connection. |
| N6 | **Code quality** | Typed Python, docstrings, small modules, `ruff` clean. Rule data (words, lexicons) lives in data files and not in logic. One responsibility per file. |
| N7 | **Testing** | pytest for parser, number words, name matching, balance logic and API. A smoke-test script that runs against the live containers. |
| N8 | **Docs** | README explains what it is, quick start, example phrases in three languages, architecture in under 15 lines, known limits. |
| N9 | **Design quality** | The UI follows `design.md`: a distinctive khata-book identity, not a generic app template. This is a stated priority. |
| N10 | **Browser support** | Chrome on Android and desktop is the supported path. Other browsers show the typed fallback. |

## 7. Assumptions and known limits

- The browser's speech recognition (Web Speech API) is the only speech-to-text. It is free and needs no key, but needs internet and works best in Chrome.
- Recognition quality for Tamil and Hindi numbers varies. The product mitigates this with the confirmation step and by reading several recognition alternatives.
- Spoken replies need an installed voice. Android Chrome usually has Hindi and Tamil voices. Windows often has no Tamil voice, in which case replies are shown as text.
- Amounts are whole rupees.

## 8. Hackathon submission requirements

Taken from the Round 2 page. Re-read "See all rules" before submitting, since the screenshot cuts off some text.

| # | Item | Requirement | Status |
|---|---|---|---|
| 1 | Code on GitHub | Public repo. Starts without secret keys. | |
| 2 | YouTube demo | Public or unlisted. Up to 3 minutes. Shows the product working. | |
| 3 | Pitch deck | A PDF covering the problem, your users, what it depends on, and what comes next (confirm the remaining items on the rules page). | |
| 4 | Live link | Optional. A small bonus if it works. | |

**Deadline:** 30 Nov 2026, 11:59 pm. Late submissions are not accepted. Target submitting with at least 2 hours to spare.

## 9. Definition of done for the prototype

- [ ] All **M** requirements pass the manual test matrix in `tasks.md` (Phase 6).
- [ ] `git clone` then `docker compose up --build` works on a fresh clone, with no `.env`.
- [ ] The three-minute demo can be recorded in one clean take from sample data.
- [ ] README, specs, tests and the pitch deck are in place.
