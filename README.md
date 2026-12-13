# KHATA

**Your shop’s memory, in your language.**

KHATA is a voice-first operational memory and business ledger (*Bahi-Khata*) for neighbourhood Indian retailers (*kirana* stores). Built for shopkeepers whose hands are busy behind the counter, it turns everyday speech into structured records across customer credit, commitments, missed demand, incoming deliveries, and stock levels—with every write gated behind an explicit confirmation slip (**Parchi**).

> **Why KHATA:** Neighbourhood retailers don’t just lose track of money—they lose track of verbal promises, recurring out-of-stock requests, short supplier deliveries, and loose stock counts. KHATA captures all five in natural shopkeeper speech (including Indian English, Hindi, regional languages, and code-mixing) without barcode scanners, manual catalog forms, or accounting jargon.

---

## Core Modules

KHATA organises shop operations into five connected modules plus an aggregated **Business Overview**:

| Module | What it tracks | How it connects | Source |
|---|---|---|---|
| **Original Khata** | Customer *Udhaar* (credit) & *Jama* (payment) entries, phonetic alias matching, computed running balances, guarded 3s Quick Save (`<= ₹5,000`, confidence `>= 0.85`), and owner-approved void/correction history | Kept financially isolated from Inventory movements; linked by `customers` in Promise Ledger | [`ledger.py`](backend/app/services/ledger.py), [`entries.py`](backend/app/routes/entries.py) |
| **Promise Ledger** | Verbal supplier/customer commitments across 9 categories, calendar `due_date` or event-based `due_condition` (`"next delivery"`, `"next invoice"`), deterministic partial/full fulfilment, and overdue detection | Surfaces `expected_incoming` on Inventory items without counting promised stock as on-hand; receives one-tap commitments from *Aaya Kya?* discrepancies | [`promises.py`](backend/app/services/promises.py), [`promises.py` (route)](backend/app/routes/promises.py) |
| **Lost Sale Ledger** | Missed customer demand (`customer_count` vs. `requested_quantity`), reason taxonomy (`out_of_stock`, `price_issue`, `brand_unavailable`, `size_variant_unavailable`), and explainable insights (`customers >= 3`) | Surfaces read-only `restock_suggestion` hints on matching Inventory items without automatically changing stock or fabricating revenue loss | [`lost_sales.py`](backend/app/services/lost_sales.py), [`lost_sales.py` (route)](backend/app/routes/lost_sales.py) |
| **Aaya Kya?** *(Delivery Audit)* | Supplier deliveries (`billed/expected`, `received`, `damaged`, `missing`, `excess`) using deterministic math and owner discrepancy approval | Confirmed accepted deliveries (`received - damaged`) update Inventory stock idempotently via `client_request_id`; `damaged` & `missing` record `quantity_delta = 0` and can spawn Promise Ledger follow-ups | [`deliveries.py`](backend/app/services/deliveries.py), [`deliveries.py` (route)](backend/app/routes/deliveries.py) |
| **Inventory** | Voice-first product creation (`INVENTORY_CREATE`), receipts/sales (`INVENTORY_RECEIVE`, `INVENTORY_SELL`), stock queries (`INVENTORY_QUERY`, `INVENTORY_LOW_STOCK`), alias/variant disambiguation, purchase-to-base unit conversion (`containing N <unit>`), and auditable `stock_movements` | Receives accepted stock from *Aaya Kya?*, displays Promise `expected_incoming` and Lost Sale `restock_suggestion`, and feeds item product/brand keyterms into Sarvam STT | [`inventory.py`](backend/app/services/inventory.py), [`inventory.py` (route)](backend/app/routes/inventory.py) |
| **Business Overview** | Daily summary metrics, prioritized *Needs Your Attention* queue, and cross-module queries (`QUERY_ATTENTION`, `QUERY_PROMISES`, `QUERY_LOST_SALES`, `QUERY_DELIVERIES`) | Aggregates open commitments, lost-sale alerts, delivery discrepancies, and customer credit | [`intelligence.py`](backend/app/services/intelligence.py), [`overview.py`](backend/app/routes/overview.py) |

**No manual product catalogs or barcodes:** Inventory items are created and adjusted purely by voice + Parchi confirmation (`"We sell Aashirvaad atta, 5 kilo packets. There are 12 packets currently."`).

---

## Voice-First Interaction

### End-to-End Lifecycle

1. **Audio Capture ([`speech.js`](frontend/public/js/speech.js))**: Pressing the golden seal (`Space` or tap) unlocks a persistent `<audio>` playback element (`unlockAudioPlayback()` using a CSP-compliant 46-byte PCM WAV `blob:` URL), opens `getUserMedia` with shop/quiet capture profiles (`shop_balanced` / `raw_quiet`), records via `MediaRecorder`, and converts browser WebM/Opus chunks in-browser to 16 kHz mono PCM WAV (`encodeMonoWav16k`) with an 85 Hz high-pass filter, conservative silence trimming, peak-safe gain, and waveform quality classification (`empty`, `silence`, `faint_or_noisy`, `noisy`, `ok`). A secondary **`Prefer to type?`** fallback is available in the UI.
2. **Speech-to-Text ([`stt.py`](backend/app/services/voice/stt.py))**: Audio uploads via `POST /api/voice/transcribe` (with shop-scoped product/customer `keyterms`—never balances or amounts). Default configuration routes exclusively to **Sarvam Saaras v4** (`saaras:v4`). If Sarvam returns an empty transcript, the router performs a bounded retry with `language="unknown"` + `mode="codemix"` (enhancing low-amplitude/high-silence WAV via `enhance_wav_for_stt` first when needed).
3. **Deterministic NLU ([`nlu/`](backend/app/nlu/))**: `POST /api/voice/interpret` parses multi-module intents (`parse_business_utterance` → `inventory_parser` → Khata `parse_utterance_multilang`) with Indian-system numbers, script/numeral normalisation, phonetic name matching, and ambiguity detection. Empty or unclear transcripts never mutate financial or stock records.
4. **Parchi Confirmation ([`slip.js`](frontend/public/js/ui/slip.js))**: Mutations display on a cream-paper confirmation slip (**Parchi**) allowing field review, candidate selection, or conversion-factor confirmation before `POST`/`PATCH` persistence (except guarded 3s Quick Save on low-risk Khata entries when enabled).
5. **Text-to-Speech & Playback ([`tts.py`](backend/app/services/voice/tts.py), [`speech.js`](frontend/public/js/speech.js))**: Spoken confirmations and query answers call `POST /api/voice/speak` and stream **Sarvam Bulbul v4 Flash** (`bulbul:v4-flash`) MP3 audio into the unlocked shared `<audio>` element (`sharedTtsAudioEl`).

### Active Provider Status & Failure Behaviour

| Role | Default Active Provider | Secondary / Optional Provider | Current Routing State |
|---|---|---|---|
| **STT** | **Sarvam Saaras v4** (`saaras:v4`, REST `/speech-to-text`) | ElevenLabs Scribe (`scribe_v2`) | **Sarvam-only by default** (`STT_FALLBACK_ENABLED=false`). ElevenLabs STT code & verified language mappings remain in place and can be re-enabled by env flag. |
| **TTS** | **Sarvam Bulbul v4 Flash** (`bulbul:v4-flash`, `/text-to-speech/stream`) | ElevenLabs (`eleven_multilingual_v2`) | **Sarvam-only by default** (`TTS_PROVIDER=sarvam`). Auto failover to ElevenLabs is code-complete and disabled unless `TTS_PROVIDER=auto` and per-language `ELEVENLABS_VOICE_*` IDs are configured. |

- **When STT fails**: KHATA surfaces distinct diagnostic notices (`err_empty_audio`, `err_audio_silence`, `err_audio_too_faint`, `err_audio_too_noisy`, `err_stt_empty_transcript`, `err_stt_timeout`, `err_stt_unavailable`) and opens the typed fallback instead of inventing transactions.
- **When TTS fails or autoplay is blocked**: Streams yielding `0` bytes return `502 tts_unavailable` rather than HTTP `200`; the frontend keeps the visible text response/Parchi intact, records playback diagnostics, and does **not** silently replace Cloud TTS with browser `window.speechSynthesis`.

### Multilingual Capabilities

KHATA uses a unified capability registry ([`backend/app/languages.py`](backend/app/languages.py) paired with [`frontend/public/js/language-registry.js`](frontend/public/js/language-registry.js)) tracking `ui`, `stt`, `tts`, `nlu`, and `offline_stt` independently across **11 Phase 1 active languages** (`en-IN`, `hi-IN`, `bn-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `od-IN`, `pa-IN`, `ta-IN`, `te-IN`) plus **12 Phase 2 STT candidates**.

- UI dictionaries (`frontend/public/locales/*.json`, **682 keys** each) load dynamically without page refresh, preserve unsaved Parchi state, and cache offline.
- Endpoint code mapping translates canonical `od-IN` (Sarvam REST) to `or-IN` / `or` for Sarvam Realtime and browser `Intl`/`html[lang]` APIs.
- **Current NLU note**: Original Khata, Promise, Lost Sale, and Delivery NLU cover all 11 Phase 1 lexicons (`backend/app/nlu/lexicon/`), with `en-IN`, `hi-IN`, and `ta-IN` marked `verified` and the remaining 8 marked `beta`; deterministic `inventory_parser.py` rules currently focus on English, Hindi, and Hinglish/code-mixed commands.

See [KHATA_LANGUAGE_MATRIX.md](KHATA_LANGUAGE_MATRIX.md) for the complete per-language capability table.

---

## Architecture

### Frontend ([`frontend/public/`](frontend/public/))
- **Vanilla ES Modules (zero framework/bundler)**: Clean modular separation across [`app.js`](frontend/public/js/app.js), [`state.js`](frontend/public/js/state.js), [`api.js`](frontend/public/js/api.js), [`speech.js`](frontend/public/js/speech.js), [`i18n.js`](frontend/public/js/i18n.js), [`format.js`](frontend/public/js/format.js), and UI renderers (`ui/seal.js`, `ui/slip.js`, `ui/ledger.js`, `ui/modules.js`, `ui/offline.js`, `ui/security.js`, `ui/stamp.js`, `ui/writing-line.js`).
- **CSP-Safe DOM**: Every dynamic node uses `document.createElement` and `textContent` (no `innerHTML` with user data, no inline scripts).
- **Bahi-Khata Visual System**: Burgundy plaid desk, cream ledger paper, double red margins, golden voice seal, and self-hosted WOFF2 fonts (`Tiro Devanagari Hindi`, `Tiro Tamil`, `Hind`, `Hind Madurai`).
- **Offline & PWA (`sw.js`, `offline-db.js`, `sync-engine.js`)**: Service Worker caches shell assets (`SHELL_VERSION = "v18"`) and downloaded locales; IndexedDB (`khata_offline_db`) stores `offline_drafts`, `offline_audio`, `sync_queue`, `sync_metadata`, and `cached_reference_data` partitioned by `shop_id` with optional Web Crypto AES-GCM local PIN encryption (`local-crypto.js`) and `409 sync_conflict` resolution. *(Inventory mutations and live Sarvam voice transcription require online connectivity.)*

### Backend ([`backend/app/`](backend/app/)) & Persistence
- **FastAPI (`create_app()` in [`main.py`](backend/app/main.py))**: CORS, `TrustedHostMiddleware`, security headers, 64 KiB JSON body-size cap (audio uploads enforce `MAX_VOICE_AUDIO_BYTES`, default 5 MiB), and per-shop rate limiting.
- **SQLite ([`db.py`](backend/app/db.py))**: 22 core tables (`shops`, `users`, `sessions`, `shop_security_settings`, `owner_passkeys`, `webauthn_challenges`, `voice_profiles`, `audit_events`, `audit_checkpoints`, `security_notifications`, `customers`, `customer_aliases`, `entries`, `suppliers`, `deliveries`, `delivery_items`, `commitments`, `commitment_events`, `shop_vocabulary`, `missed_demand_events`, `inventory_items`, `stock_balances`, `stock_movements`) initialized automatically on startup via `init_db()` with `shop_id` multi-tenant scoping and `client_request_id` idempotency constraints.
- **Security ([`security.py`](backend/app/security.py), [`owner_lock.py`](backend/app/services/owner_lock.py))**: Argon2id password hashing, opaque `HttpOnly`/`SameSite=Lax` (`__Host-` under HTTPS) server sessions, CSRF header validation, RBAC (`owner`, `admin`, `staff`, `readonly`), Owner Lock step-up verification (PIN, WebAuthn passkeys, or password re-entry), optional encrypted 24-band Voice ID speaker templates, and SHA-256 hash-chained `audit_events` + HMAC checkpoints.

---

## Tech Stack

Verified from [`requirements.txt`](requirements.txt), [`backend/requirements.txt`](backend/requirements.txt), [`backend/requirements-dev.txt`](backend/requirements-dev.txt), [`package.json`](package.json), [`docker-compose.yml`](docker-compose.yml), and [`vercel.json`](vercel.json):

- **Backend**: Python 3, FastAPI `0.115.6`, Uvicorn `0.34.0`, Pydantic v2, `httpx`, `argon2-cffi`, `cryptography`, `python-multipart`, `python-dotenv`, `tzdata`, SQLite3 (stdlib).
- **Frontend**: Vanilla HTML5, CSS3, ES2022+ JavaScript modules, Web Audio API (`MediaRecorder`, `AudioContext`), Web Crypto API, IndexedDB, Service Worker PWA.
- **Voice Providers**: Sarvam AI REST APIs (`saaras:v4` STT, `bulbul:v4-flash` TTS); ElevenLabs REST APIs (`scribe_v2` STT, `eleven_multilingual_v2` TTS — currently inactive unless explicitly enabled).
- **Testing & Tooling**: `pytest` `8.3.4`, `ruff` `0.9.4`, Node.js built-in test runner (`node --test`), Docker Compose (`python` backend + `nginx` frontend), Vercel Python Serverless (`api/index.py` + `scripts/vercel_build.mjs`). *(Note: `package.json` also lists `sarvamai` while runtime backend HTTP calls use `httpx` directly.)*

---

## Installation and Local Development

### Prerequisites
- Python **3.11+** (tested locally on Python 3.14 / 3.12+)
- Node.js **18+** (for `scripts/vercel_build.mjs` and `scripts/test_frontend_languages.mjs`)
- Optional: Docker & Docker Compose

### Option 1: Direct Local Run (Recommended for Development)

```powershell
# 1. Clone and enter repository
git clone https://github.com/Samritha-S/build-for-bharat-voice.git
cd build-for-bharat-voice

# 2. Create virtual environment and install dependencies
python -m venv .venv
# PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux bash: source .venv/bin/activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt

# 3. Configure environment variables
cp .env.example .env
# Add your SARVAM_API_KEY in .env (server-side only; app still boots in typed/deterministic mode without it)

# 4. Build static public/ bundle (required if deploying/serving public/)
node scripts/vercel_build.mjs

# 5. Start FastAPI + static frontend on port 8000 (initializes SQLite DB automatically)
uvicorn api.index:app --host 127.0.0.1 --port 8000 --reload
```

Open **http://127.0.0.1:8000** in Chrome/Edge, create a shop account (**Create Shop**), and start speaking or use **Prefer to type?**.

### Option 2: Docker Compose (Nginx Frontend + FastAPI Backend)

```bash
cp .env.example .env
docker compose up --build
```

Open **http://localhost:3000** (override port via `APP_PORT=3100`). Note that [`docker-compose.yml`](docker-compose.yml) forwards `DB_PATH`, `ALLOW_DEMO_RESET`, `LLM_API_KEY`, and `LOG_LEVEL` by default—pass `SARVAM_API_KEY` via `.env` / `env_file` if enabling live cloud voice inside Docker.

---

## Environment Variables

Every variable below is read in [`backend/app/config.py`](backend/app/config.py) or [`api/index.py`](api/index.py). Never commit real `.env` files or API keys.

| Variable | Default / Example | Required | Purpose & Where Used |
|---|---|---|---|
| `APP_ENV` | `development` (`production`) | No | Enables strict production guards (`config.py`) |
| `DB_PATH` | `./data/khata.db` (`/tmp/khata.db` on Vercel) | No | SQLite database file path (`config.py`, `api/index.py`) |
| `ALLOWED_ORIGINS` | `http://localhost:3000,http://127.0.0.1:8000` | Prod* | Allowed CORS origins (`config.py`, `main.py`) |
| `TRUSTED_HOSTS` | `localhost,127.0.0.1` | Prod* | Allowed HTTP `Host` headers; auto-includes Vercel URLs (`config.py`, `main.py`) |
| `SECURE_COOKIES` | `false` (`true` on HTTPS) | Prod* | Enables `__Host-` `Secure` session cookies (`config.py`, `security.py`) |
| `SESSION_TTL_SECONDS` | `86400` | No | Server session expiry in seconds (`config.py`) |
| `MAX_REQUEST_BODY_BYTES` | `65536` | No | JSON request body size limit (`config.py`, `main.py`) |
| `TRUST_PROXY_HEADERS` | `false` (`true` on Vercel/Nginx) | No | Controls reading `X-Forwarded-For` (`config.py`) |
| `ALLOW_DEMO_RESET` | `true` (`false` in prod) | No | Controls `POST /api/demo/seed?reset=true` (`config.py`) |
| `VERCEL_SEED_ON_COLD_START` | `false` | No | Non-prod Vercel cold-start demo seed (`api/index.py`) |
| `BOOTSTRAP_SHOP_USERNAME` | *(empty)* | No | Optional cold-start owner username seeded via `ensure_bootstrap_accounts()` (`services/auth.py`, `api/index.py`) |
| `BOOTSTRAP_SHOP_PASSWORD` | `placeholder-strong-pass` | No | Password for `BOOTSTRAP_SHOP_USERNAME` hashed with Argon2id on cold start (`services/auth.py`) |
| `BOOTSTRAP_SHOP_NAME` | `Demo Kirana` | No | Shop display name for single bootstrap account (`services/auth.py`) |
| `BOOTSTRAP_SEED_DEMO` | `false` | No | Seeds sample ledger/business records for `BOOTSTRAP_SHOP_USERNAME` when `true` (`services/auth.py`) |
| `BOOTSTRAP_ACCOUNTS_JSON` | *(empty)* | No | Optional JSON array of `{shop_name, username, password, seed_demo}` accounts created on cold start (`services/auth.py`) |
| `OWNER_STEP_UP_TTL_SECONDS` | `300` | No | Freshness window (`60..3600`s) after Owner Lock verification (`config.py`) |
| `AUDIT_SIGNING_SECRET` | `placeholder-random-32-char-secret` | Prod* | HMAC key for tamper-evident `audit_checkpoints` (`config.py`) |
| `VOICE_TEMPLATE_KEY` | `placeholder-random-32-char-key` | No | AES-256-GCM key for Voice ID biometric templates (`config.py`) |
| `LOG_LEVEL` | `INFO` | No | Backend log verbosity (`config.py`, `main.py`) |
| `LLM_API_KEY` | *(empty)* | No | Reserved optional external LLM key; deterministic engine runs when empty (`config.py`) |
| `SARVAM_API_KEY` | `placeholder-sarvam-key` | Voice STT/TTS | Server-side credential for Sarvam Saaras v4 & Bulbul v4 Flash (`config.py`, `stt.py`, `tts.py`) |
| `SARVAM_STT_URL` | `https://api.sarvam.ai/speech-to-text` | No | Sarvam STT REST endpoint (`config.py`, `stt.py`) |
| `SARVAM_STT_MODEL` | `saaras:v4` | No | Sarvam STT model identifier (`config.py`, `stt.py`) |
| `SARVAM_STT_MODE` | `transcribe` (`codemix`, `translate`, etc.) | No | Default Sarvam STT mode (`config.py`, `stt.py`) |
| `SARVAM_TIMEOUT_SECONDS` | `20` | No | HTTP timeout `5..45`s for Sarvam calls (`config.py`) |
| `MAX_VOICE_AUDIO_BYTES` | `5242880` (5 MiB) | No | Max audio upload size (`config.py`, `stt.py`, `routes/voice.py`) |
| `MAX_VOICE_DURATION_SECONDS` | `30` | No | Max audio clip duration in seconds (`config.py`, `stt.py`) |
| `TTS_PROVIDER` | `sarvam` (`auto` \| `elevenlabs`) | No | Active TTS selector (`sarvam` default; `auto` enables ElevenLabs failover) (`config.py`, `tts.py`) |
| `SARVAM_TTS_URL` | `https://api.sarvam.ai/text-to-speech/stream` | No | Sarvam streaming TTS endpoint (`config.py`, `tts.py`) |
| `SARVAM_TTS_REST_URL` | `https://api.sarvam.ai/text-to-speech` | No | Sarvam REST TTS endpoint URL (`config.py`) |
| `SARVAM_TTS_MODEL` | `bulbul:v4-flash` | No | Sarvam TTS model (`config.py`, `tts.py`) |
| `SARVAM_TTS_CODEC` | `mp3` | No | Audio output codec (`config.py`, `tts.py`) |
| `SARVAM_TTS_SPEAKER_<CODE>` | *(registry defaults)* | No | Per-language speaker override (`EN`, `HI`, `BN`, `GU`, `KN`, `ML`, `MR`, `OD`, `PA`, `TA`, `TE`) (`config.py`) |
| `STT_FALLBACK_ENABLED` | `false` | No | Enables ElevenLabs Scribe fallback on Sarvam empty/timeout (`config.py`, `stt.py`) |
| `ELEVENLABS_API_KEY` | *(empty)* | No | Optional server-side ElevenLabs key (`config.py`, `stt.py`, `tts.py`) |
| `ELEVENLABS_STT_URL` | `https://api.elevenlabs.io/v1/speech-to-text` | No | ElevenLabs Scribe endpoint (`config.py`, `stt.py`) |
| `ELEVENLABS_STT_MODEL` | `scribe_v2` | No | ElevenLabs STT model (`config.py`, `stt.py`) |
| `ELEVENLABS_MODEL_ID` | `eleven_multilingual_v2` | No | ElevenLabs TTS model (`config.py`, `tts.py`) |
| `ELEVENLABS_OUTPUT_FORMAT` | `mp3_44100_128` | No | ElevenLabs audio format (`config.py`, `tts.py`) |
| `ELEVENLABS_TIMEOUT_SECONDS` | `20` | No | Timeout `5..45`s for ElevenLabs (`config.py`) |
| `ELEVENLABS_DEFAULT_VOICE_ID` | *(empty)* | No | Default `en-IN` fallback voice ID when ElevenLabs is enabled (`config.py`) |
| `ELEVENLABS_VOICE_<CODE>` | *(empty)* | No | Per-language ElevenLabs voice ID overrides (`EN`, `HI`, `TA`, `BN`, etc.) (`config.py`) |

*\*When `APP_ENV=production` outside Vercel, `config.py` validates non-localhost origins, trusted hosts, and `SECURE_COOKIES=true`.*

---

## API Documentation

Mutating requests require both an authenticated `HttpOnly` session cookie and the `X-CSRF-Token` header returned on `/api/auth/login`, `/api/auth/register`, or `/api/auth/me`. Owner-sensitive operations also require a fresh Owner Lock step-up token (`POST /api/security/step-up`).

### Health, Languages & Auth
| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /health` | Public | Liveness healthcheck (`{"status": "ok"}`) |
| `GET /api/languages` | Public | Returns secret-free language & capability catalogue (`23` languages + `providers`) |
| `POST /api/auth/register` | Public | Create a new shop + `owner` account (`shop_name`, `username`, `password`) |
| `POST /api/auth/login` | Public | Sign in and receive session cookie + CSRF token |
| `POST /api/auth/logout` | Session + CSRF | Invalidate current session |
| `GET /api/auth/me` | Session | Return authenticated user, shop metadata, and CSRF token |

### Voice Pipeline (`/api/voice`)
| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /api/voice/providers` | Session | Provider readiness, models, and supported language lists (no keys exposed) |
| `POST /api/voice/transcribe` | Session + CSRF | Multipart audio upload (`file`, `language`, `mode`, `duration_seconds`, `client_request_id`, `audio_diagnostics`) → `{transcript, detected_language, provider, mode, latency_ms, fallback_used, ...}` |
| `POST /api/voice/interpret` | Session + CSRF | Interpret `{text, alternatives, language, expecting, pending, gate}` into structured intent/slots/Parchi draft or read-only query result (no DB mutation) |
| `POST /api/voice/speak` | Session + CSRF | JSON `{text, language, context, provider, speaker}` → audio stream (`audio/mpeg` / `audio/wav`, `502` on empty stream) |
| `GET /api/voice/vocabulary` | Session | List custom shop vocabulary terms + language capabilities |
| `POST /api/voice/vocabulary` | Write + CSRF | Add a shop product/brand/supplier/unit term |
| `DELETE /api/voice/vocabulary/{term_id}` | Write + CSRF | Delete a custom vocabulary term |

### Core Modules
| Module | Endpoints | Notes |
|---|---|---|
| **Original Khata** | `GET /api/customers`, `GET /api/customers/{customer_id}`, `GET /api/summary/today`, `POST /api/entries`, `POST /api/entries/{entry_id}/void`, `POST /api/entries/{entry_id}/correct`, `DELETE /api/entries/{entry_id}` | `POST /api/entries` uses `client_request_id` & `expected_customer_balance`; `/void` and `/correct` require Owner Step-Up; `DELETE` returns `403 history_immutable` |
| **Inventory** | `GET /api/inventory`, `GET /api/inventory/{item_id}`, `POST /api/inventory/items`, `POST /api/inventory/movements`, `PATCH /api/inventory/{item_id}/threshold` | Supports `?low_stock_only=true`; `stock_movements` enforces unit conversion (`conversion_factor`) and idempotency via `client_request_id` |
| **Promise Ledger** | `GET /api/promises`, `POST /api/promises`, `GET /api/promises/{commitment_id}`, `POST /api/promises/{commitment_id}/fulfil`, `DELETE /api/promises/{commitment_id}` | Tracks open/partially fulfilled/fulfilled/overdue commitments and audit events |
| **Lost Sale Ledger** | `GET /api/lost-sales`, `POST /api/lost-sales`, `PATCH /api/lost-sales/{event_id}/reason` | Supports `?period=7d\|30d\|today` and structured missed-demand insights |
| **Aaya Kya?** | `GET /api/deliveries`, `POST /api/deliveries`, `GET /api/deliveries/{delivery_id}`, `POST /api/deliveries/{delivery_id}/commitments`, `POST /api/deliveries/{delivery_id}/approve`, `DELETE /api/deliveries/{delivery_id}` | Accepted deliveries sync into Inventory idempotently; discrepancy approval triggers Owner Step-Up |
| **Overview & Suppliers** | `GET /api/overview`, `GET /api/suppliers` | Cross-module dashboard summary and shop supplier list |
| **Security, Audit & Demo** | `GET /api/security/status`, `POST /api/security/lock`, `POST /api/security/step-up`, `POST /api/security/passkeys/*`, `DELETE /api/security/passkeys/{id}`, `PATCH /api/security/settings`, `GET/POST/PATCH /api/security/staff*`, `GET/POST /api/security/approvals*`, `POST/DELETE /api/security/voice-id*`, `GET /api/audit/events`, `POST /api/audit/checkpoints`, `GET /api/audit/verify`, `GET /api/audit/notifications*`, `POST /api/demo/seed` | Owner Lock PIN/WebAuthn passkey management, staff approval workflows, Voice ID template storage, tamper-evident audit verification, and demo seed |

---

## Project Structure

```text
build-for-bharat-voice/
├── api/
│   └── index.py                     # Unified FastAPI + static frontend entrypoint (Vercel & uvicorn)
├── backend/
│   ├── app/
│   │   ├── config.py                # Env-driven runtime, security, and voice provider configuration
│   │   ├── db.py                    # SQLite schema initialization, shop-scoping & migrations
│   │   ├── languages.py             # Central 23-language capability registry & endpoint mappings
│   │   ├── main.py                  # App factory, middleware, error handlers, router mounting
│   │   ├── schemas.py               # Pydantic v2 request/response schemas
│   │   ├── security.py              # Argon2id, sessions, CSRF, RBAC, rate limiting
│   │   ├── nlu/                     # Rule-based NLU (parser.py, business_parser.py, inventory_parser.py, lexicon/)
│   │   ├── routes/                  # FastAPI routers (auth, voice, entries, inventory, promises, lost_sales, deliveries, etc.)
│   │   └── services/                # Domain logic + voice/stt.py, voice/tts.py, voice/provider_config.py
│   ├── tests/                       # 15 pytest suites (521 tests covering API, NLU, Inventory, voice, i18n, security, sync)
│   ├── Dockerfile
│   ├── requirements.txt
│   └── requirements-dev.txt
├── frontend/
│   ├── public/
│   │   ├── index.html               # Single-page Bahi-Khata shell & modal drawers
│   │   ├── sw.js                    # Service Worker (SHELL_VERSION = "v18")
│   │   ├── css/                     # Modular styles (tokens, base, cover, slip, ledger, modules, motion)
│   │   ├── fonts/                   # Self-hosted WOFF2 fonts + SIL OFL 1.1 licenses
│   │   ├── js/                      # ES modules (app.js, state.js, speech.js, api.js, i18n.js, offline-db.js, sync-engine.js, ui/*)
│   │   └── locales/                 # 11 complete 682-key translation JSON dictionaries
│   ├── Dockerfile                   # Nginx container serving frontend + proxying /api/* to backend
│   └── nginx.conf
├── scripts/
│   ├── vercel_build.mjs             # Copies frontend/public -> public/ for Vercel static serving
│   ├── test_frontend_languages.mjs  # Node.js test runner checks for JS registry, i18n, formatting & modal/CSS rules
│   ├── check_secrets.py             # Stdlib secret & credential hygiene scanner
│   ├── try_parser.py                # CLI sanity harness for NLU parser
│   ├── try_sentences.py             # CLI harness testing 25 EN/HI/TA utterances
│   └── smoke_test.py                # Live HTTP smoke test against a running server
├── KHATA_LANGUAGE_MATRIX.md         # Detailed per-language Phase 1 & Phase 2 readiness report
├── KHATA_HANDOVER/                  # Historical technical handover reference suite
├── specs/                           # Original hackathon specification documents
├── docker-compose.yml               # Local multi-container setup
├── vercel.json                      # Vercel serverless routing & strict CSP headers
└── LICENSE                          # MIT License
```

---

## Testing

```powershell
# Frontend build + JS language/i18n/audio-diagnostics tests (5 tests)
node scripts/vercel_build.mjs
node --test scripts/test_frontend_languages.mjs

# Targeted backend suites (voice routing, Inventory, 11-locale parity & script purity)
$env:PYTHONPATH='backend'; python -m pytest -q backend/tests/test_voice_providers.py backend/tests/test_inventory.py backend/tests/test_i18n_completeness.py

# Full backend test suite (15 test modules, mocked external provider HTTP calls & temp SQLite DBs)
$env:PYTHONPATH='backend'; python -m pytest -q backend/tests

# Static linter & secret hygiene check
python -m ruff check backend scripts
python scripts/check_secrets.py
```

Additional helper scripts ([`try_parser.py`](scripts/try_parser.py), [`try_sentences.py`](scripts/try_sentences.py), [`smoke_test.py`](scripts/smoke_test.py)) provide manual NLU and HTTP verification against a running instance. *(Note: backend unit tests mock Sarvam/ElevenLabs HTTP transport; live provider behaviour is verified separately via controlled API scripts and browser checks when `SARVAM_API_KEY` is configured.)*

---

## Deployment

### Vercel Serverless ([`vercel.json`](vercel.json), [`api/index.py`](api/index.py))
- [`scripts/vercel_build.mjs`](scripts/vercel_build.mjs) copies `frontend/public/` to `public/` for CDN serving with strict CSP headers (`media-src 'self' blob:`, `script-src 'self'`, `style-src 'self'`, `frame-ancestors 'none'`).
- [`api/index.py`](api/index.py) mounts the FastAPI backend and initializes SQLite in `/tmp/khata.db`.
- **Important serverless constraint**: `/tmp/khata.db` on Vercel Serverless is ephemeral per warm container and does **not** persist across cold starts or multiple regions. For durable multi-shop production hosting, run the Docker setup with a persistent volume or migrate persistence to a managed external database.

### Docker Compose ([`docker-compose.yml`](docker-compose.yml))
- Runs two containers: `backend` (FastAPI + persistent `khata_data:/data` volume) and `frontend` (Nginx on port `3000` proxying `/api/*` and `/health`).

---

## Roadmap and Limitations

### Implemented
- All 5 operational modules (**Original Khata**, **Promise Ledger**, **Lost Sale Ledger**, **Aaya Kya?**, **Inventory**) plus **Business Overview**.
- Voice-first flow with `MediaRecorder` → 16 kHz mono WAV normalisation → Sarvam Saaras v4 STT → deterministic NLU → Parchi confirmation → Sarvam Bulbul v4 Flash TTS → unlocked browser `<audio>` playback.
- Multi-shop auth (`Argon2id`, `HttpOnly` sessions, CSRF), Owner Lock step-up (PIN/passkeys/password), RBAC approvals, tamper-evident hash-chained `audit_events`, and 682-key UI dictionaries across 11 Phase 1 languages.
- Live API verification against Sarvam `saaras:v4` (English clean, noisy ~8 dB, Hindi, code-mixed Hindi-English) and Sarvam `bulbul:v4-flash` (all 11 Phase 1 codes returning `audio/mpeg`), plus local browser smoke tests (`http://127.0.0.1:8000`) confirming `POST /api/voice/speak` playback and Inventory tab + Parchi flow.

### Partially Implemented
- **ElevenLabs STT & TTS**: `scribe_v2` STT and `eleven_multilingual_v2` streaming TTS code paths exist in [`stt.py`](backend/app/services/voice/stt.py) and [`tts.py`](backend/app/services/voice/tts.py) (with `ELEVENLABS_API_KEY` verified in `.env`), but ElevenLabs is intentionally **disabled in default active routing** (`STT_FALLBACK_ENABLED=false`, `TTS_PROVIDER=sarvam`, and per-language `ELEVENLABS_VOICE_*` IDs left blank).
- **11-Language NLU & Native Regional Review**: 8 Phase 1 languages (`bn`, `gu`, `kn`, `ml`, `mr`, `od`, `pa`, `ta` partially for Inventory / `te`) have complete automated UI & Khata/business lexicons marked `beta` awaiting human regional copy review; `inventory_parser.py` deterministic rules currently handle English, Hindi, and Hinglish/code-mixed phrasing.
- **Offline Support**: Local IndexedDB drafts/queues/caches sync **Khata**, **Promise Ledger**, **Lost Sale Ledger**, and **Aaya Kya?** records when reconnected; **Inventory** offline mutation queuing and offline voice transcription remain online-only.

### Experimental / Needs Verification
- **On-device Chrome SpeechRecognition packs** (`offline_stt` marked `requires_testing` for `en-IN`, `hi-IN`, `ta-IN`; `unsupported` for other languages).
- **24-band spectral Voice ID attribution** (`voice_profiles`): implemented with AES-GCM encryption and consent gates, requiring field testing in real retail environments.
- **Physical handheld microphone recordings in noisy kirana stores**: browser E2E checks verified desktop Chrome/WebView TTS playback and typed command flows; live Sarvam STT was tested with clean, Hindi/code-mixed, and synthetic noisy WAV files rather than field recordings.

### Planned
- External durable database backend (e.g., managed Postgres) for multi-instance production persistence beyond single-volume SQLite.
- Native Inventory NLU rules across all 11 Phase 1 languages and promotion of the 12 Phase 2 candidate languages (`as-IN`, `ur-IN`, `ne-IN`, `kok-IN`, `ks-IN`, `sd-IN`, `sa-IN`, `sat-IN`, `mni-IN`, `brx-IN`, `mai-IN`, `doi-IN`, including RTL layout support where needed).
- Live kirana shopkeeper field trials and offline queuing for Inventory movements.

---

## Contributing and License

### Contributing
1. Fork or branch from `main`.
2. Keep frontend DOM construction CSP-safe (no inline scripts or unsafe `innerHTML`), keep API keys strictly server-side, and preserve Parchi confirmation gates before any database mutation.
3. Add or update unit/integration tests for any NLU, module, or locale changes (all 11 locale JSON files in [`frontend/public/locales/`](frontend/public/locales/) must keep 100% key and placeholder parity).
4. Run `node --test scripts/test_frontend_languages.mjs`, `pytest backend/tests`, `ruff check backend scripts`, and `python scripts/check_secrets.py` before opening a pull request.

### License & Font Credits
- Application source code is licensed under the **[MIT License](LICENSE)** (`Copyright (c) 2026 Samritha S`).
- Self-hosted fonts in [`frontend/public/fonts/`](frontend/public/fonts/) (`Tiro Devanagari Hindi`, `Tiro Tamil`, `Hind`, `Hind Madurai`) are redistributed under the **SIL Open Font License 1.1** (see accompanying `OFL-*.txt` files).
