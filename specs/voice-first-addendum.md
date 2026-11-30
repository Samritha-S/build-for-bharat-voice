# Voice Khata: Voice-first addendum

Adds to `requirements.md`, `design.md` and `tasks.md`. Where this file disagrees with them, **this file wins**. It changes R3.5, R4 and R12 and adds R16 to R23.

## 1. Why

The brief says the main task must be done by speaking. Until now, several steps needed a tap or typing: choosing udhaar or jama, fixing a name or amount, picking between two customers, confirming a large amount, opening a ledger.

**Rule from now on: every step of the core flow must be completable by voice alone.** Buttons and typing stay, but only as a quiet fallback. A judge must be able to run a full session (add, correct, confirm, ask, open a ledger, switch language, stop) without touching anything after the first tap.

**One honest limit:** browsers will not open the microphone or play speech until the user has interacted with the page once. So the session starts with **one tap on the seal** (or pressing Space). After that it is hands-free. Say this plainly in the README and in the video.

## 2. New and changed requirements

### R16. Hands-free session (M)
1. WHEN the user taps the seal once, THE SYSTEM SHALL start a session: speak a short greeting, then listen.
2. WHEN an action finishes (saved, cancelled, answered, language changed), THE SYSTEM SHALL return to listening for the next command without another tap, after the spoken reply ends plus 400 ms.
3. WHEN the user says a stop word (bas, band karo, done, stop, போதும், நிறுத்து), THE SYSTEM SHALL say a short goodbye and end the session.
4. WHEN nothing is heard for 20 seconds, THE SYSTEM SHALL pause the session (no speech, seal shows paused). Any tap or Space resumes it.
5. WHEN recognition fails 3 times in a row without any result, THE SYSTEM SHALL pause instead of looping, and say "Tap the seal to continue".
6. The session SHALL never listen while the app is speaking.

### R17. Every question can be answered by voice (M) (replaces R4)
1. WHEN the type is missing, THE SYSTEM SHALL ask with words recognisers handle well and give number shortcuts: "Credit or payment? Say one for credit, two for payment."
2. THE SYSTEM SHALL accept as credit: udhaar, udhar, credit, "one", ek, ஒன்று, pehla, first. As payment: jama, payment, paid, received, "two", do, இரண்டு, doosra, second.
3. WHEN the amount is missing, THE SYSTEM SHALL ask "How much?" and accept a number, a number word, or "two hundred rupees".
4. WHEN the name is missing, THE SYSTEM SHALL ask "Whose entry?" and accept a name.
5. WHEN a follow-up is not understood, THE SYSTEM SHALL say what it expects once more with an example, keep the pending entry, and listen again. After two failures it shows the buttons and pauses the session.

### R18. Correct by voice at the confirm step (M)
1. WHEN the parchi is read back, THE SYSTEM SHALL accept: "no, 300" or "nahi 300" (amount becomes 300), "no, Rakesh" (name becomes Rakesh), "change amount to 300", "naam Rakesh", "credit nahi, payment" (type changes). It SHALL then read the corrected parchi back.
2. A bare "no" or "nahi" with nothing after it SHALL cancel the entry.
3. A bare "yes" SHALL save it.

### R19. Choose between customers by voice (M)
1. WHEN several customers match, THE SYSTEM SHALL speak them numbered with balances: "Which Ramesh? One, Ramesh, 300 rupees. Two, Ramesh, 500 rupees."
2. THE SYSTEM SHALL accept the number, "first/second", or the balance. For a single near match ("Did you mean Rakesh?") it SHALL accept yes or no.

### R20. Voice confirmation of large amounts (M) (replaces R3.5)
1. WHEN an amount is above ₹1,00,000, THE SYSTEM SHALL say the amount and ask the user to say "confirm" (pakka, உறுதி). A plain "yes" SHALL NOT save it. The Save button remains an alternative.

### R21. Voice navigation and extra questions (M)
1. "Show Ramesh's khata" / "Ramesh ka khata dikhao" / "ரமேஷ் கணக்கு காட்டு": THE SYSTEM SHALL open that customer's ledger and speak the balance and the last three entries.
2. "Who owes the most" / "sabse zyada baaki kiska" / "யாருக்கு அதிக பாக்கி": THE SYSTEM SHALL speak the top three balances.
3. "Total baaki" / "total owed" / "மொத்த பாக்கி": THE SYSTEM SHALL speak the total.
4. "Back" / "wapas" / "பின்னால்": THE SYSTEM SHALL return to the customer list.

### R22. Switch language by voice (M)
1. "Hindi" / "हिन्दी" / "Tamil" / "தமிழ்" / "English" said at any time (including in the other two languages) SHALL switch the session language and the greeting SHALL be spoken in the new language.

### R23. Everything is spoken (M)
1. THE SYSTEM SHALL speak every prompt, answer, error and confirmation when a voice exists for the language, and show the same text on screen.
2. Touch and typing controls SHALL be visually secondary: the typed box sits behind a small text link, and the clarify buttons appear below the spoken question in a quieter style. None of them SHALL be required.

## 3. Design changes

### 3.1 Session layer in `state.js`

Add a `session` object: `{ active, paused, failures, lastHeardAt }`. The existing phase machine stays. Two new rules:

```
after SAVED, ANSWERING, cancel, switch language
   -> wait until speech ends + 400 ms -> LISTENING        (if session.active and not paused)

LISTENING ends with:
   a result          -> INTERPRETING, failures = 0
   no-speech / empty -> failures += 1;  restart if failures < 3 else pause
   20 s since lastHeardAt -> pause
```

- Guard against loops: never call `start()` while recognition is already running. Wait for its `end` event first.
- **Speech watchdog:** Chrome sometimes never fires the utterance `end` event for long text. Start a timer (about 80 ms per character, max 8 s) when speaking, and treat its expiry as the end of speech.
- Seal states: idle (not started), listening, speaking, thinking, paused. A tap while speaking cancels speech and starts listening. A tap while listening pauses the session.

### 3.2 New parser contexts and intents

`expecting` becomes one of: `command`, `confirm`, `slot_type`, `slot_amount`, `slot_name`, `choose`, `large_confirm`.

New intents returned by `/api/voice/interpret`:

| Intent | Example | Slots |
|---|---|---|
| `CORRECT` | "no, 300", "nahi Rakesh", "change amount to 300" | `amount` and/or `name` and/or `type` |
| `CHOOSE` | "two", "doosra", "இரண்டாவது" | `index` |
| `CONFIRM_LARGE` | "confirm", "pakka", "உறுதி" | none |
| `SHOW_CUSTOMER` | "Show Ramesh's khata" | `name` |
| `QUERY_TOP_OWED` | "who owes the most" | none |
| `QUERY_TOTAL_OWED` | "total baaki" | none |
| `SWITCH_LANGUAGE` | "Tamil" | `language` |
| `STOP` | "bas", "stop" | none |
| `BACK` | "back", "wapas" | none |

Lexicon additions (each in en, hi, ta): `stop_words_session`, `choose_words`, `ordinal_words`, `large_confirm_words`, `language_names`, `show_words`, `top_owed_words`, `total_owed_words`, `back_words`, `correction_words` ("change", "badlo", "naam", "amount", "மாற்று").

Priority when `expecting=confirm`: STOP and language names first, then CORRECT, then YES or NO. "no" followed by content is a correction, not a cancel.

### 3.3 Spoken copy (starting point; native readers must review)

| Moment | English | हिन्दी | தமிழ் |
|---|---|---|---|
| Session start | Ready. Tell me an entry or ask a balance. | तैयार हूँ। एंट्री बोलिए या बाकी पूछिए। | தயார். பதிவைச் சொல்லுங்கள் அல்லது பாக்கி கேளுங்கள். |
| Ask type | Credit or payment? Say one for credit, two for payment. | उधार या पेमेंट? उधार के लिए एक, पेमेंट के लिए दो बोलिए। | கடனா, பணம் வந்ததா? கடனுக்கு ஒன்று, பணத்துக்கு இரண்டு என்று சொல்லுங்கள். |
| Large amount | That is {amount} rupees. Say confirm to save. | यह {amount} रुपये है। सेव करने के लिए "पक्का" बोलिए। | இது {amount} ரூபாய். சேமிக்க "உறுதி" என்று சொல்லுங்கள். |
| Corrected | Changed. {name}, {amount} rupees, {type}. Save? | बदल दिया। {name}, {amount} रुपये, {type}। सेव करें? | மாற்றினேன். {name}, {amount} ரூபாய், {type}. சேமிக்கவா? |
| Saved | Saved. Next? | सेव हो गया। अगला? | சேமித்தேன். அடுத்தது? |
| Goodbye | Okay. Tap the seal to start again. | ठीक है। फिर शुरू करने के लिए दबाइए। | சரி. மீண்டும் தொடங்க தட்டுங்கள். |
| Paused | Tap the seal to continue. | जारी रखने के लिए दबाइए। | தொடர தட்டுங்கள். |

"Saved. Next?" keeps the session flowing without long speech.

### 3.4 UI notes (for the design pass)
- The seal is the status display of the session: a steady ring while listening, a different mark while speaking, a calm still state when paused. Do not rely on colour alone.
- A small plain-text line under the seal shows the session state in words ("Listening", "Speaking", "Paused. Tap to continue").
- Tap and typing controls use the quiet style from `design.md` 8.4, below the spoken question. The typed box lives behind a text link "Prefer to type?".

## 4. Tasks (new Phase 3C, about 1.5 h, before the design pass)

- [ ] 3C.1 Backend: new intents, contexts and lexicon keys from section 3.2, with 25 or more new parser test rows across the three languages (corrections, choose, large confirm, navigation, language switch, stop).
- [ ] 3C.2 Backend: `QUERY_TOP_OWED`, `QUERY_TOTAL_OWED`, `SHOW_CUSTOMER` results (top three, total, last three entries) in the interpret response, with tests.
- [ ] 3C.3 Frontend `state.js`: the session layer, auto-listen loop with guards, 20 s pause, 3-failure pause, speech watchdog, stop word, language switch by voice.
- [ ] 3C.4 Frontend: voice flows for clarify (number shortcuts), correct, choose, large-amount confirm, navigation. Spoken prompts from section 3.3 in `locales/*.json`.
- [ ] 3C.5 Frontend: make touch and typing visually secondary (section 3.4) without removing them.
- [ ] 3C.6 README: explain the one-tap start and the hands-free session.

**Done when** this runs with no touching after the first tap, in English at least and in Hindi and Tamil as far as recognition allows:

1. Tap the seal. Hear the greeting.
2. "Ramesh 200 credit". Hear the read-back.
3. "No, 300". Hear the corrected read-back.
4. "Yes". Hear "Saved. Next?"
5. "How much does Ramesh owe?" Hear the answer.
6. "Who owes the most?" Hear the top three.
7. "Show Sunita's khata". The ledger opens and is read out.
8. "Tamil". Hear the Tamil greeting.
9. "Stop". Hear the goodbye.

## 5. Updated priorities

1. Phase 3C (this file), because the brief depends on it.
2. Quick voice retest with `?debug=1`.
3. Design pass 4A and 4B. The seal's session states are part of it.
4. Phase 6 real-voice tuning.
5. README, demo video (record the nine-step flow above without touching anything), deck, submit.
