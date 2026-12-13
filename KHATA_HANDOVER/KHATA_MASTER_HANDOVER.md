> [!NOTE]
> **Historical Snapshot:** Captured prior to adding the **Inventory** module and switching default voice provider routing to Sarvam-only (`TTS_PROVIDER=sarvam`, `STT_FALLBACK_ENABLED=false`). Refer to [README.md](../README.md) and [KHATA_LANGUAGE_MATRIX.md](../KHATA_LANGUAGE_MATRIX.md) for the latest state.

# KHATA (Current Repo Brand: Voice Khata) — Master Technical & Product Handover

> **Inspection Authority:** Verified directly against source files in `c:\dev\build-for-bharat-voice` on **2026-12-13**. No source files, schemas, or databases were modified during this extraction. Where historical docs (`README.md`, `specs/`, `HACKATHON_*.md`) diverge from current code, the **actual source code** is treated as authoritative.

---

## 1. Executive Summary

KHATA is a **voice-first, multilingual, offline-capable digital business ledger (Bahi-Khata)** built for small Indian retailers (kirana stores). It combines:
1. **Original Khata** — Customer credit (*Udhaar*) and payment (*Jama*) recording, computed running balances, and traceable owner corrections/reversals.
2. **Promise Ledger** — Verbal supplier/customer commitment tracking with calendar dates, event-based deadlines (`"next delivery"`, `"next invoice"`), partial/full fulfilment math, and overdue detection.
3. **Lost Sale Ledger** — Missed customer demand tracking separating customer count vs requested quantity, reason taxonomy, pluralization-aware product normalization, and explainable multi-customer insights.
4. **Aaya Kya?** — Supplier delivery auditing calculating missing, damaged, and excess quantities deterministically and offering one-tap conversion of discrepancies into Promise Ledger commitments.
5. **Business Overview** — Aggregated KPIs + prioritized *Needs Your Attention* action queue + cross-module voice queries.
6. **Multilingual Voice + Parchi Pipeline** — Authenticated server-proxied Sarvam AI (`saaras:v4`) STT + browser `MediaRecorder` / optional local `SpeechRecognition` + ElevenLabs streaming TTS + deterministic rule-based EN/HI/TA (+ code-mixed Hinglish/Tanglish) NLU (`backend/app/nlu/`) feeding a confirmation *Parchi* slip.
7. **Security, Owner Lock, Voice ID & Tamper-Evident Audit** — Multi-shop isolation (`shop_id`), Argon2id passwords, opaque `HttpOnly` sessions, CSRF tokens, RBAC (`owner`/`admin`/`staff`/`readonly`), WebAuthn/PIN/Password Owner Lock step-up, optional 24-band encrypted Voice ID attribution, and hash-chained `audit_events` + HMAC checkpoints.
8. **Offline-First PWA Architecture** — Service Worker shell cache (`sw.js`), 5-store IndexedDB (`offline-db.js`), optional Web Crypto AES-GCM local PIN lock, conflict-aware `sync-engine.js` (`409 sync_conflict`), Data Saver Mode, and per-shop custom vocabulary.

---

## 2. Complete Product & Feature Inventory (Verified Status)

Classification legend:
- **Implemented & Verified**: Implemented end-to-end (frontend + backend + DB) and verified by passing automated tests and/or live browser E2E runs.
- **Implemented (Simulated / Mocked / Partial Env)**: Implemented in code, but external/field verification is simulated, device-dependent, or requires host config.
- **Partially Implemented / Architectural Gap**: Works in one environment/flow with explicit gaps elsewhere.
- **Standalone / Unused Artifact**: Exists in repo without integration into active runtime.

### A. Original Khata
| Capability | Implementation | Status |
|---|---|---|
| Customer management & alias resolution | `customers` + `customer_aliases` with phonetic keys (`translit.py`, `customers.py`) | **Implemented & Verified** (`test_names.py`, `test_ledger.py`) |
| Credit & payment transactions (voice & manual) | `POST /api/entries`, Parchi confirm, guarded 3s Quick Save (`<= ₹5,000`, conf `>= 0.85`), offline manual drawer (`ledger.js`) | **Implemented & Verified** (`test_api.py`, E2E) |
| Outstanding balances & ledger history | Computed SQL sum `(credit - payment)` excluding `voided_at` & unapproved rows; 5-col ledger table + `"The write"` animation | **Implemented & Verified** (`test_ledger.py`) |
| Reversal (`void`) & traceable correction | `POST /api/entries/{id}/void` & `/correct` preserve original rows (`DELETE` returns `403 history_immutable`); requires Owner Lock step-up | **Implemented & Verified** (`test_owner_security.py`) |
| Voice queries | `QUERY_BALANCE`, `QUERY_TODAY`, `QUERY_TOP_OWED`, `QUERY_TOTAL_OWED`, `SHOW_CUSTOMER` | **Implemented & Verified** (`test_parser.py`, `test_api.py`) |

### B. Promise Ledger
| Capability | Implementation | Status |
|---|---|---|
| Commitment creation (voice & manual) | `POST /api/promises`, `ADD_PROMISE` NLU (`business_parser.py`), offline queue (`create_promise`) | **Implemented & Verified** (`test_business_pillars.py`) |
| 9 Commitment categories | `product_delivery`, `damaged_replacement`, `missing_replacement`, `monetary_adjustment`, `refund`, `outstanding_payment`, `customer_repayment`, `product_return`, `other` | **Implemented & Verified** |
| Supplier & customer linking | `party_kind` resolves/creates `suppliers` or matches `customers` via phonetic key | **Implemented & Verified** |
| Calendar & event-based deadlines | Stores `due_date` (ISO date) and/or `due_condition` (`"next delivery"`, `"next invoice"`, `"next bill"`) without inventing dates | **Implemented & Verified** |
| Deterministic partial & full fulfilment | `POST /api/promises/{id}/fulfil` recalculates `remaining_quantity`/`remaining_amount`, appends `commitment_events` | **Implemented & Verified** (`test_business_pillars.py`, `test_offline_sync.py`) |
| Overdue detection | `_effective_status()` flags `pending`/`partially_fulfilled` with `due_date < today (IST)` as `overdue` | **Implemented & Verified** |
| Ambiguity handling & voice queries | `UPDATE_PROMISE` returns all matching open commitments for user choice; `QUERY_PROMISES` answers pending/overdue/party queries | **Implemented & Verified** |
| Owner step-up on sensitive transitions | Marking `cancelled` or `disputed` enforces Owner Lock step-up (`promises.py:490`) | **Implemented & Verified** (`test_owner_security.py`) |

### C. Lost Sale Ledger
| Capability | Implementation | Status |
|---|---|---|
| Missed-demand capture (voice & manual) | `POST /api/lost-sales`, `ADD_LOST_SALE` parser, offline queue (`create_lost_sale`) | **Implemented & Verified** (`test_business_pillars.py`) |
| Customer count vs requested qty separation | Distinct DB columns `customer_count` and `requested_quantity` + `unit`; editable on Parchi | **Implemented & Verified** |
| 7 Missed-sale reasons & updates | `out_of_stock`, `not_stocked`, `brand_unavailable`, `quantity_unavailable`, `supplier_unavailable`, `price_rejection`, `other` + `PATCH /{id}/reason` | **Implemented & Verified** |
| Product normalization & aggregation | `normalize_product_key()` (whitespace/case/singularization) aggregates `requests`, `customers`, `total_requested_quantity`, `main_reason` | **Implemented & Verified** |
| Date filters, insights & voice queries | Filters: `today`, `7d`, `30d`, `custom` (`start_date`/`end_date`); explainable stock recommendations only above thresholds (`>= 3` customers for unstocked, `>= 2` repeat shortages); `QUERY_LOST_SALES` | **Implemented & Verified** (`lost_sales.py:255-356`) |

### D. Aaya Kya? (Delivery Auditor)
| Capability | Implementation | Status |
|---|---|---|
| Delivery creation & supplier linking | `POST /api/deliveries`, links/creates `suppliers` row, supports `items[]` per delivery | **Implemented & Verified** (`test_business_pillars.py`) |
| Deterministic discrepancy math | `compute_item_discrepancy()` separates `missing = max(exp - rec, 0)`, `excess = max(rec - exp, 0)`, and `damaged` cleanly | **Implemented & Verified** (`test_business_pillars.py`) |
| Discrepancy approval & Promise integration | `POST /api/deliveries/{id}/commitments` links `source_delivery_id` & `source_delivery_item_id` with duplicate prevention; `POST /{id}/approve` (owner step-up) resolves discrepancy | **Implemented & Verified** (`test_business_pillars.py`, `test_owner_security.py`) |
| Voice auditing & queries | `AUDIT_DELIVERY` & `QUERY_DELIVERIES` NLU handlers + Parchi edit/confirm workflow | **Implemented & Verified** |

### E. Business Overview
| Capability | Implementation | Status |
|---|---|---|
| Unified metrics & Needs Your Attention | `GET /api/overview` aggregates Khata today/total baaki, Promise pending/overdue/fulfilled, Lost Sales week summary, Delivery discrepancy counts, top 8 attention items | **Implemented & Verified** (`intelligence.py`, `modules.js`) |
| Localized overview summaries | Structured fields localized on frontend via `formatAttentionItem()` in `modules.js` | **Implemented & Verified** |

### F. Voice Interface & External Providers
| Capability | Implementation | Status |
|---|---|---|
| Sarvam AI Saaras v4 REST STT | `POST /api/voice/transcribe` (`stt.py`), 30s/5 MiB cap, shop keyterms, 120s cache, EN/HI/TA + `transcribe`/`codemix` | **Implemented & Verified** (409 pytest + live Sarvam 8-utterance benchmark in prior run) |
| ElevenLabs Streaming TTS | `POST /api/voice/speak` (`tts.py`), `eleven_multilingual_v2`, MP3 stream + browser LRU cache + `speechSynthesis` fallback | **Implemented & Verified** (pytest + live browser E2E) |
| Offline MediaRecorder audio queue | Captures compressed Opus blobs into IndexedDB `offline_audio` (`16 kbps` Data Saver / `24 kbps` normal) when offline | **Implemented & Verified** (Chromium Playwright offline E2E) |
| Browser `SpeechRecognition` + `processLocally` | Supported as online fallback & opt-in on-device mode where Chrome exposes `available()`/`install()` | **Implemented (Browser/OS Pack Dependent)** |
| Wake-word Shop Mode & proximity gate | "Khata" wake gate (`wake_required`), Web Audio RMS calibration (`+8 dB`), echo rejection | **Implemented & Verified** (`speech.js`, `parser.py`) |
| Multilingual NLU (EN/HI/TA/Hinglish/Tanglish) | Pure-Python normalizer, transliterator, number word parser, phonetic customer matcher, JSON lexicons | **Implemented & Verified** (`test_parser.py`: 268 tests, `test_numbers.py`: 65 tests) |

### G. Security, Owner Identity & Offline-First PWA
| Capability | Implementation | Status |
|---|---|---|
| Auth, Sessions, CSRF, Multi-shop isolation | Argon2id, SHA-256 hashed opaque cookies, `X-CSRF-Token`, `shop_id` enforcement on all queries | **Implemented & Verified** (`test_security.py`, `test_owner_security.py`) |
| Owner Lock RBAC & Step-Up (Password/PIN/Passkey) | `owner`/`admin`/`staff`/`readonly` roles, WebAuthn ECDSA P-256 verification, 6–12 digit PIN, staff approval queue | **Implemented & Verified** (`owner_lock.py`, `test_owner_security.py`) |
| KHATA Voice ID | Opt-in consent, 24-band client spectral vector encrypted via AES-256-GCM; non-authoritative attribution only | **Implemented (No presentation/replay attack hardware test)** |
| Tamper-evident hash chain & HMAC checkpoints | `audit_events` + SQLite `BEFORE UPDATE`/`DELETE` abort triggers + HMAC-SHA256 `audit_checkpoints` | **Implemented & Verified** (`audit.py`, `test_owner_security.py`) |
| PWA Shell, IndexedDB, Local PIN Lock, Sync Engine | `sw.js`, `manifest.webmanifest`, `offline-db.js`, `local-crypto.js`, `sync-engine.js` with `409 sync_conflict` | **Implemented & Verified** (Chromium CDP tests; untested on physical Android 2G/Safari) |
| Production Docker & Vercel edge alignment | `vercel.json` / `api/index.py` use `/tmp/khata.db` (non-persistent); `frontend/nginx.conf` has stale 64k limit & CSP | **Partially Implemented / Production Gap** |

---

## 3. Technical Architecture

```mermaid
flowchart TD
  subgraph Client["Browser PWA (HTML/CSS/ES Modules - CSP 'self')"]
    UI["UI Layer: ledger.js, modules.js, slip.js, seal.js, security.js, offline.js"]
    State["State Store (state.js) & i18n (i18n.js + en/hi/ta JSON)"]
    VoiceCap["MediaRecorder / SpeechRecognition / AudioContext Analyser (speech.js)"]
    LocalStore["IndexedDB 5 Stores (offline-db.js) + Web Crypto AES-GCM PIN (local-crypto.js)"]
    Sync["Sync Engine (sync-engine.js) + Background Sync"]
    SW["Service Worker (sw.js) & Cache Storage (Static Shell Only)"]
    API["HTTP Client (api.js - fetch + X-CSRF-Token + timeouts)"]
    UI --> State
    VoiceCap --> State
    State --> LocalStore
    State --> Sync
    Sync --> API
    State --> API
    SW -. caches static assets .-> UI
  end

  subgraph Server["FastAPI Backend (backend/app/)"]
    MW["Middleware: TrustedHost -> CORS -> SecurityHeadersAndLimits"]
    Auth["Security Layer: Argon2id + Opaque Sessions + CSRF + RBAC (security.py)"]
    Routes["11 Routers (auth, voice, entries, customers, promises, lost_sales, deliveries, overview, security, audit, demo)"]
    NLU["Deterministic Rule NLU (parser.py, business_parser.py, names.py, numbers.py, lexicon/*.json)"]
    Services["Domain Services (ledger, promises, lost_sales, deliveries, intelligence, owner_lock, voice_id, audit)"]
    VoiceSvc["Voice Proxy Services (voice/stt.py, voice/tts.py, voice/provider_config.py)"]
    DB["SQLite WAL + Schema/Triggers (db.py)"]
    MW --> Auth --> Routes
    Routes --> NLU
    Routes --> Services
    Routes --> VoiceSvc
    NLU --> Services
    Services --> DB
    VoiceSvc --> DB
  end

  subgraph External["External Providers (Server-Side Keys Only)"]
    Sarvam["Sarvam AI REST API (saaras:v4 STT)"]
    Eleven["ElevenLabs Streaming API (eleven_multilingual_v2 TTS)"]
  end

  API -- "HTTPS/Same-Origin REST" --> MW
  VoiceSvc -- "api-subscription-key + keyterms" --> Sarvam
  VoiceSvc -- "xi-api-key + confirmation text" --> Eleven
```

### Runtime Architecture Highlights
- **Frontend**: Vanilla ES modules (`frontend/public/js/`), zero third-party JS build step or CDN scripts, strict CSP (`script-src 'self'; style-src 'self'`). All DOM nodes created cleanly via `document.createElement` + `textContent` (no `innerHTML`). Reactive single store (`state.js`) notifies UI subscribers.
- **Backend**: Python 3.14 / FastAPI (`backend/app/main.py`) with 3 middleware layers, centralized `AppError` JSON error envelope (`{"error": {"code", "message", "details?"}}`), and SQLite (`WAL` + `foreign_keys = ON`) in `db.py`.
- **Deployment Targets**:
  1. **Docker Compose** (`docker-compose.yml`): Nginx container (`frontend/nginx.conf`, port 3000 -> 80) proxies `/api/*` & `/health` to FastAPI (`backend:8000`) backed by persistent named Docker volume `khata_data:/data/khata.db`.
  2. **Vercel Serverless** (`vercel.json` + `api/index.py`): Single FastAPI ASGI entrypoint mounting `frontend/public/` via `StaticFiles` and defaulting SQLite to ephemeral `/tmp/khata.db`.

---

## 4. Actual Request Lifecycles (6 Core Workflows)

### Workflow 1: Online Voice Transaction (`Ramesh 200 credit`)
1. User taps golden brass seal (`#seal-btn`) -> `handleSealTap()` in `state.js` -> checks `resolveRecognitionStrategy()` -> `sarvam` mode launches `MediaRecorder` (`speech.js`, `24 kbps` or `16 kbps` in Data Saver).
2. Recording stops on tap or `2.1s` post-speech silence (`29.5s` hard cap) -> `finishSarvamRecording()` calls `POST /api/voice/transcribe` (`api.js` multipart upload + `X-CSRF-Token`).
3. Backend validates audio size/MIME/duration, reads `shop_id` keyterms (excluding balances), posts to Sarvam `saaras:v4`, returns `{transcript, detected_language, ...}` without saving raw audio.
4. Frontend calls `processTranscript()` -> `POST /api/voice/interpret` -> `parse_utterance_multilang()` extracts intent `ADD_CREDIT`, `amount=200`, `name="Ramesh"` -> `resolve_spoken_customer()` matches `customers` via phonetic key + Levenshtein distance.
5. Frontend renders cream **Parchi** (`slip.js`). Unless guarded Quick Save conditions hold (`existing` customer, amount `<= 5000`, conf `>= 0.85`, Quick Save ON -> 3s veto window), the user explicitly confirms Save.
6. `confirmCurrentParchi()` calls `POST /api/entries` (with `client_request_id` and `expected_customer_balance`) -> `ledger.create_entry()` inserts row idempotently, appends hash-chained `audit_events` row -> returns `201`.
7. Frontend plays `"The write"` ledger animation + calls `POST /api/voice/speak` for concise ElevenLabs MP3 confirmation (falling back gracefully on TTS error).

### Workflow 2: Creating a Promise (Voice or Manual)
1. Spoken `"Mohan Traders promised to replace two damaged oil bottles in next delivery"` -> `/api/voice/interpret` detects no Khata transaction verb, delegates to `parse_business_utterance()` (`business_parser.py`).
2. `business_parser.py` normalizes number words (`two` -> `2`), classifies `ADD_PROMISE`, `party_name="Mohan Traders"`, `commitment_type="damaged_replacement"`, `due_condition="next delivery"` (`due_date=None`).
3. Frontend enters `businessDraft` (`slip.js`) allowing shopkeeper to edit party, description, quantity, unit, ₹ amount, or deadline before clicking Save.
4. `confirmBusinessDraft()` calls `POST /api/promises` -> `promises.create_commitment()` creates/links `suppliers` row, inserts `commitments` + initial `commitment_events` (`created`) + `audit_events` -> returns `201`.

### Workflow 3: Recording a Lost Sale
1. Spoken `"Three customers asked for Aavin butter today, but I didn't have any"` -> `/api/voice/interpret` -> `parse_business_utterance()` classifies `ADD_LOST_SALE`, extracting `customer_count=3` independently from `requested_quantity`, `product_name="Aavin butter"`, `reason="out_of_stock"`.
2. Shopkeeper reviews/edits on `businessDraft` Parchi -> Save -> `POST /api/lost-sales` (or queues offline in IndexedDB `sync_queue`).
3. `lost_sales.create_missed_demand_event()` normalizes `product_key="aavin butter"`, stores event idempotently by `client_request_id`, logs `audit_events`, and recomputes 7d/30d aggregations on next refresh.

### Workflow 4: Auditing a Delivery (Aaya Kya?)
1. Spoken `"Ten oil cartons were billed, eight arrived, one damaged"` or manual Aaya Kya? drawer -> `business_parser.py` extracts `supplier_name`, `expected_quantity=10`, `received_quantity=8`, `damaged_quantity=1`.
2. Deterministic helper `compute_item_discrepancy()` sets `missing=2`, `excess=0`, `damaged=1` (explicitly keeping damaged physically received items separate from missing items).
3. On Parchi Save -> `POST /api/deliveries` -> `deliveries.create_delivery_audit()` links/creates `suppliers`, sets delivery status `discrepancy_recorded`, flags `approval_status='pending_owner_approval'` if staff + discrepancy, inserts `deliveries` + `delivery_items` + `audit_events`.

### Workflow 5: Creating a Promise from a Delivery Discrepancy
1. When `POST /api/deliveries` returns `has_discrepancy: true`, `confirmBusinessDraft()` transitions directly to `DELIVERY_PROMISE_OFFER` Parchi (*"Would you like me to add these discrepancies to Mohan Traders' pending commitments?"*) instead of auto-creating promises silently. Or from the Aaya Kya? detail view, user clicks *"Add Discrepancies to Promise Ledger"*.
2. Confirming calls `POST /api/deliveries/{delivery_id}/commitments` -> `create_commitments_from_delivery()` queries discrepancies with `missing_quantity > 0` or `damaged_quantity > 0`, checks `commitments` for an existing open link on `(source_delivery_id, source_delivery_item_id)` to prevent duplicates, and calls `create_commitment()` inside the same SQLite transaction.

### Workflow 6: Updating a Commitment via Voice
1. Spoken `"Mohan brought one of the two bottles"` -> `business_parser.py` classifies `UPDATE_PROMISE` with `party_hint="Mohan"`, `fulfilled_quantity_delta=1`.
2. `routes/voice.py` calls `promises.find_matching_open_commitments(conn, shop_id=auth.shop_id, party_name="Mohan")` using substring + phonetic key matching.
3. Frontend presents `UPDATE_PROMISE` Parchi showing matching commitments (pre-selecting if `len == 1`, or requiring radio selection if `len > 1`).
4. Confirming calls `POST /api/promises/{id}/fulfil` -> `apply_fulfilment_update()` deterministically increments `fulfilled_quantity`, caps at total `quantity`, transitions status `pending` -> `partially_fulfilled` or `fulfilled`, writes `commitment_events` + `audit_events`, and supports `409 sync_conflict` check on `expected_updated_at`.

---

## 5. Deterministic Logic vs Speech / External Services Matrix

| Operation | Mechanism Used | Deterministic? | Notes |
|---|---|---|---|
| Audio-to-text transcription | Sarvam AI `saaras:v4` REST API (or Chrome `SpeechRecognition` / `processLocally`) | No (ML STT) | Always displayed to shopkeeper before saving; offline `MediaRecorder` never invents transcripts |
| Intent & slot extraction (all 27 intents) | Pure-Python rules + regex + JSON lexicons (`parser.py`, `business_parser.py`) | **Yes (100% deterministic)** | `LLM_API_KEY` env getter exists in `config.py` & `main.py` logs it, **but no LLM HTTP client is called anywhere in NLU code** |
| Customer / supplier phonetic matching | Custom Indian consonant skeleton (`translit.py`) + Levenshtein (`names.py`) | **Yes** | Prompts disambiguation when multiple candidates or close matches exist |
| Ledger balances, today totals, delivery discrepancies, promise remaining qty/amt, overdue dates, lost-sale insights | Pure Python & SQLite integer/float arithmetic | **Yes (100% deterministic)** | Never delegated to external APIs or LLMs |
| Spoken confirmation generation | ElevenLabs `eleven_multilingual_v2` streaming MP3 + browser `speechSynthesis` fallback | External API + OS TTS | Strictly post-commit; TTS failures never revert or block saved business records |
| Voice ID speaker attribution | In-browser Web Audio 24-band spectral vector + server AES-GCM template + cosine similarity | Algorithmic DSP | Non-authoritative label only (`owner_voice_likely`, etc.); never authorizes sensitive actions |
