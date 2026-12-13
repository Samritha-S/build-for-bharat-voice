# KHATA — Complete Project Structure & File Inventory

This document maps every directory and file in `c:\dev\build-for-bharat-voice` as inspected on **2026-12-13** (158 files outside `.git`, caches, `node_modules`, and `KHATA_HANDOVER`).

---

## 1. Directory Tree

```text
build-for-bharat-voice/
├── .env                          [EXCLUDED FROM HANDOVER ZIP — local runtime secrets]
├── .env.example                  (59 lines) Sanitized environment variable template
├── .env.local                    [EXCLUDED FROM HANDOVER ZIP — Vercel pulled env secrets]
├── .gitignore                    (33 lines) Git exclusion rules
├── .vercel/                      [EXCLUDED FROM HANDOVER ZIP — Vercel CLI project link metadata]
├── .vercelignore                 (15 lines) Vercel deployment exclusions
├── HACKATHON_PROBLEM_AND_MARKET.md
├── HACKATHON_RISK_ASSESSMENT.md
├── HACKATHON_TECHNICAL_ARCHITECTURE.md
├── LICENSE                       (MIT)
├── README.md
├── docker-compose.yml            Multi-container Nginx + FastAPI local stack
├── package.json                  Node script wrapper for Vercel build + unused sarvamai dep
├── package-lock.json
├── requirements.txt              Root Python requirements proxy (-r backend/requirements.txt)
├── sarvam-test.mjs               Standalone SDK test script (unused by app runtime)
├── vercel.json                   Vercel Functions + security headers config
├── api/
│   └── index.py                  Vercel serverless ASGI wrapper mounting FastAPI + frontend/public
├── backend/
│   ├── .dockerignore
│   ├── Dockerfile                Multi-stage Python 3.12-slim non-root container
│   ├── requirements-dev.txt      pytest==8.3.4, httpx==0.28.1, ruff==0.9.4
│   ├── requirements.txt          FastAPI, uvicorn, tzdata, argon2-cffi, httpx, multipart, dotenv, cryptography
│   ├── app/
│   │   ├── config.py             Env getters + .env dotenv loader
│   │   ├── db.py                 SQLite schema (20 tables), WAL pragmas, triggers, migrations
│   │   ├── errors.py             AppError dataclass -> standardized JSON error envelope
│   │   ├── main.py               FastAPI app factory, security middleware, CORS, TrustedHost, router mount
│   │   ├── schemas.py            Pydantic v2 request/response validation schemas
│   │   ├── security.py           Argon2id, opaque sessions, CSRF, RBAC guards, RateLimiter
│   │   ├── nlu/
│   │   │   ├── __init__.py
│   │   │   ├── business_parser.py Deterministic EN/HI/TA parser for Promises, Lost Sales, Aaya Kya?
│   │   │   ├── names.py          Customer name extraction, Tamil suffixes, phonetic/Levenshtein match
│   │   │   ├── normalize.py      Unicode/Indic digit/variant normalization & tokenizer
│   │   │   ├── numbers.py        Indian number system parser (lakhs, crores, words in EN/HI/TA)
│   │   │   ├── parser.py         Core Khata & query multilingual parser (27 intents)
│   │   │   ├── translit.py       Romanization + consonant phonetic skeleton encoder
│   │   │   └── lexicon/
│   │   │       ├── __init__.py
│   │   │       ├── en.json
│   │   │       ├── hi.json
│   │   │       ├── numbers.json
│   │   │       └── ta.json
│   │   ├── routes/
│   │   │   ├── __init__.py
│   │   │   ├── audit.py          /api/audit/* (events, checkpoints, verify, notifications)
│   │   │   ├── auth.py           /api/auth/* (register, login, logout, me)
│   │   │   ├── customers.py      /api/customers/* & /api/summary/today
│   │   │   ├── deliveries.py     /api/deliveries/* (Aaya Kya? CRUD, approve, promise link)
│   │   │   ├── demo.py           POST /api/demo/seed (disabled in production unless allowed)
│   │   │   ├── entries.py        /api/entries/* (create, void, correct, immutable DELETE 403)
│   │   │   ├── lost_sales.py     /api/lost-sales/*
│   │   │   ├── overview.py       GET /api/overview & GET /api/suppliers
│   │   │   ├── promises.py       /api/promises/*
│   │   │   ├── security.py       /api/security/* (Owner Lock, passkeys, staff, approvals, Voice ID)
│   │   │   └── voice.py          /api/voice/* (providers, transcribe, speak, interpret, vocabulary)
│   │   └── services/
│   │       ├── __init__.py
│   │       ├── audit.py          Append-only SHA-256 hash chain + HMAC-SHA256 checkpoints
│   │       ├── auth.py           Register, login (constant-time dummy verify), session lifecycle
│   │       ├── customers.py      Shop-scoped customer CRUD & alias management
│   │       ├── deliveries.py     Discrepancy math, owner approval, delivery->promise linking
│   │       ├── intelligence.py   Cross-module business overview & attention aggregation
│   │       ├── ledger.py         Balance math, idempotent entries, conflict check, void, correct
│   │       ├── lost_sales.py     Product normalization, period filters, stock recommendations
│   │       ├── owner_lock.py     WebAuthn P-256 ECDSA verification, PIN/password step-up, RBAC, staff approvals
│   │       ├── promises.py       Commitment math, fulfilment history, conflict & overdue logic
│   │       ├── seed.py           Shop-scoped synthetic demo seeder
│   │       ├── suppliers.py      Shop-scoped supplier lookup & creation
│   │       ├── voice_id.py       AES-256-GCM 24-band template encryption & cosine similarity attribution
│   │       └── voice/
│   │           ├── __init__.py
│   │           ├── provider_config.py Voice capability metadata, privacy-safe keyterms, language registry, vocabulary
│   │           ├── stt.py        Sarvam Saaras v4 REST STT client, 30s/5MiB validation, 120s cache
│   │           └── tts.py        ElevenLabs streaming MP3 TTS proxy (no disk retention)
│   └── tests/ (12 test modules, 409 tests total)
│       ├── test_api.py
│       ├── test_business_pillars.py
│       ├── test_hackathon_readiness.py
│       ├── test_i18n_completeness.py
│       ├── test_ledger.py
│       ├── test_names.py
│       ├── test_numbers.py
│       ├── test_offline_sync.py
│       ├── test_owner_security.py
│       ├── test_parser.py
│       ├── test_security.py
│       └── test_voice_providers.py
├── data/                         [EXCLUDED FROM HANDOVER ZIP — local runtime SQLite DB]
├── debug.log                     [EXCLUDED FROM HANDOVER ZIP — local runtime log]
├── docs/
│   ├── screenshots/README.txt    Placeholder notes for legacy docs screenshots
│   ├── Voice_Khata_Pitch_Deck.html
│   ├── Voice_Khata_Pitch_Deck.pdf
│   └── Voice_Khata_Pitch_Deck.pptx
├── frontend/
│   ├── .dockerignore
│   ├── Dockerfile                Alpine static build -> Nginx 1.27.3-alpine
│   ├── nginx.conf                Static hosting + /api/ reverse proxy (Docker only)
│   └── public/
│       ├── index.html            Single-page shell (?v=11 cache busting + PWA manifest link)
│       ├── manifest.webmanifest  PWA install manifest
│       ├── sw.js                 Service Worker (khata-shell-v11, offline app shell, never caches /api/)
│       ├── css/ (7 files: tokens.css, base.css, cover.css, slip.css, ledger.css, modules.css, motion.css)
│       ├── fonts/ (12 .woff2 files + 4 OFL license files — Tiro Devanagari Hindi, Tiro Tamil, Hind, Hind Madurai)
│       ├── img/ (8 assets: chevron-down.svg, cloth-weave.svg, ledger-rules.svg, paper-grain.svg, icon.svg, icon-192.png, icon-512.png, icon-maskable-512.png)
│       ├── js/
│       │   ├── api.js            Central fetch client, CSRF memory storage, timeouts, Error code mapping
│       │   ├── app.js            Bootstrap entrypoint, static copy sync, keyboard/form bindings
│       │   ├── debug.js          Optional URL ?debug=1 transcript/noise overlay
│       │   ├── format.js         Intl.NumberFormat / DateTimeFormat + localized business summaries
│       │   ├── i18n.js           Reactive EN/HI/TA translation catalog loader & t() validator
│       │   ├── language-registry.js Active (EN/HI/TA) + planned Indian language capability registry
│       │   ├── local-crypto.js   Web Crypto PBKDF2-SHA256 + AES-GCM-256 local PIN protection
│       │   ├── offline-db.js     IndexedDB 5 stores (drafts, audio, sync_queue, metadata, reference)
│       │   ├── pwa.js            Service Worker registration, install prompt & Background Sync bridge
│       │   ├── speech.js         MediaRecorder + SpeechRecognition + Voice ID FFT + ElevenLabs/browser TTS
│       │   ├── state.js          Central state store, session loop, offline queue triggers (172 KB)
│       │   ├── sync-engine.js    Single-flight retry/backoff + 409 conflict sync worker
│       │   └── ui/
│       │       ├── ledger.js     Khata customer list, 5-col ledger table, manual draft, corrections
│       │       ├── modules.js    Overview, Promise Ledger, Lost Sale Ledger, Aaya Kya? screens
│       │       ├── offline.js    Connection strip, Sync Drawer, Vocabulary/Language matrix, PIN lock & logout modals
│       │       ├── seal.js       Golden brass mic seal + settings drawer (offline setup, Data Saver, Auto-Speak)
│       │       ├── security.js   Owner Lock workspace (PIN/Passkeys, Staff RBAC, Approvals, Voice ID, Audit)
│       │       ├── slip.js       Parchi & Business Draft confirmation slips + clarify/candidate choice cards
│       │       ├── stamp.js      Saved ink stamp animation controller
│       │       └── writing-line.js Live spoken transcript paper strip
│       └── locales/
│           ├── en.json           625 translation keys (English)
│           ├── hi.json           625 translation keys (Hindi Devanagari)
│           └── ta.json           625 translation keys (Tamil)
├── scripts/
│   ├── check_secrets.py          Git tracked & 200-commit history secret scanner
│   ├── smoke_test.py             Stdlib live HTTP smoke test against running server
│   ├── try_parser.py             CLI interactive/sample NLU parser harness
│   ├── try_sentences.py          25-sentence multilingual NLU benchmark script
│   ├── vercel_build.mjs          Copies frontend/public -> public/ for Vercel static serving
│   └── verify_fresh_clone.ps1    PowerShell clean-environment build & pytest check
└── specs/
    ├── design.md                 Original visual design & animation specification
    ├── requirements.md           Original Phase 1 requirements specification
    ├── tasks.md                  Original Phase 1 implementation task checklist
    └── voice-first-addendum.md   Shop mode / Quick Save / noise handling specification
```

---

## 2. Detailed File Roles, Dependencies & Active Status

### Backend Core (`backend/app/`)
| File | Role | Dependents | Status |
|---|---|---|---|
| `config.py` | Loads `.env` (`override=False`) & exposes all typed settings getters | `main.py`, `db.py`, `security.py`, `audit.py`, `owner_lock.py`, `voice/*`, `routes/demo.py` | Actively used |
| `db.py` | SQLite WAL connections, 20-table DDL, triggers, idempotent schema migrations | `main.py`, all route & service modules | Actively used |
| `errors.py` | Standard `AppError` exception class | `main.py` handler, all routes & services | Actively used |
| `main.py` | Creates FastAPI app, TrustedHost, CORS, SecurityHeaders & payload limit middleware, router mounting | `api/index.py`, uvicorn CLI, `tests/` | Actively used |
| `schemas.py` | Pydantic models enforcing bounds/enums across all API endpoints | All 11 `routes/*.py` files | Actively used |
| `security.py` | Argon2id hashing, SHA-256 token hashing, cookie auth (`require_auth`), CSRF (`require_csrf`), RBAC (`require_write_access`, `require_owner`), in-memory `RateLimiter` | All protected `routes/*.py` & `services/*` | Actively used |

### Backend NLU (`backend/app/nlu/`)
| File | Role | Dependents | Status |
|---|---|---|---|
| `normalize.py` | Text cleanup, Indic digit conversion (`०-९`, `௦-௯`), Tamil case normalization | `parser.py`, `names.py`, `numbers.py`, `promises.py` | Actively used |
| `translit.py` | Devanagari/Tamil -> Latin transliteration & consonant phonetic keys | `names.py`, `customers.py`, `suppliers.py`, `promises.py` | Actively used |
| `numbers.py` | Indian numeral extraction (words, compounds, currency markers, avoids phones/dates) | `parser.py` | Actively used |
| `names.py` | Extracts party names & runs phonetic + Levenshtein matching (`existing`/`near`/`new`) | `routes/voice.py`, `parser.py` | Actively used |
| `parser.py` | Core Khata transaction/query/undo/language/wake-word parser | `routes/voice.py` | Actively used |
| `business_parser.py` | Deterministic parser for Promises, Lost Sales, Aaya Kya?, Attention queries | `routes/voice.py` | Actively used |
| `lexicon/*.json` | Wordlists for EN, HI, TA + `numbers.json` | `parser.py`, `business_parser.py`, `numbers.py` | Actively used |

### Backend Routes & Services (`backend/app/routes/` & `services/`)
- **All 11 route files (`auth.py`, `entries.py`, `customers.py`, `promises.py`, `lost_sales.py`, `deliveries.py`, `overview.py`, `voice.py`, `security.py`, `audit.py`, `demo.py`)** are actively mounted in `main.py`.
- **`voice/stt.py`, `voice/tts.py`, `voice/provider_config.py`**: Actively used for `GET /api/voice/providers`, `POST /api/voice/transcribe`, `POST /api/voice/speak`, and `GET/POST/DELETE /api/voice/vocabulary`.

### Frontend Core (`frontend/public/`)
| File | Role | Dependents | Status |
|---|---|---|---|
| `index.html` | App shell, auth gate, header, connection sync bar, brass mic desk, desktop/mobile chapter tabs, modal backdrops | Entry HTML | Actively used |
| `manifest.webmanifest`, `sw.js`, `js/pwa.js` | Offline PWA shell, app icons, Background Sync & update/install prompts | `index.html`, `state.js` | Actively used |
| `js/api.js` | Central `fetch` client; holds CSRF token in RAM; enforces 10–25s timeouts | All async flows in `state.js`, `i18n.js`, `speech.js`, `sync-engine.js` | Actively used |
| `js/state.js` | Central store (`5,600+` lines / 172 KB) driving UI, voice state machine, auth, offline queuing & all 5 business chapters | `app.js` & all `js/ui/*.js` | Actively used (refactoring candidate: monolithic size) |
| `js/offline-db.js` & `js/local-crypto.js` | IndexedDB 5-store storage isolated by `shop_id` + optional PBKDF2/AES-GCM PIN lock | `state.js`, `sync-engine.js`, `ui/offline.js` | Actively used |
| `js/sync-engine.js` | Chronological offline queue processor with exponential backoff + jitter + `409 sync_conflict` + Sarvam queue | `state.js` | Actively used |
| `js/i18n.js`, `js/language-registry.js`, `locales/*.json` | Reactive localization for 625 keys in EN/HI/TA + expansion registry (KN/TE/ML/MR/GU/BN/PA/OR planned) | Every UI module | Actively used |
| `js/speech.js` | `MediaRecorder` Opus compression, `SpeechRecognition` (`processLocally`), Web Audio loudness/Voice ID DSP, ElevenLabs/browser TTS | `state.js`, `ui/seal.js`, `ui/security.js` | Actively used |
| `js/ui/*.js` (`ledger.js`, `modules.js`, `offline.js`, `seal.js`, `security.js`, `slip.js`, `stamp.js`, `writing-line.js`) | CSP-safe DOM renderers subscribed to `state.js` | `app.js` | Actively used |
| `css/*.css` (`tokens.css`, `base.css`, `cover.css`, `slip.css`, `ledger.css`, `modules.css`, `motion.css`) | Design system, Bahi-Khata plaid/cream styling, unified ruling, motion/reduced-motion | `index.html` | Actively used |

### Root Scripts, Build & Legacy/Standalone Artifacts
| File | Status | Notes |
|---|---|---|
| `sarvam-test.mjs` | **Obsolete / Standalone** | One-off CLI test hitting `sarvam-105b-conversations` chat completions via JS `sarvamai` SDK; NOT imported or executed by frontend/backend runtime |
| `package.json` / `package-lock.json` | **Partial (`build` active; `sarvamai` unused)** | `scripts.build` (`node scripts/vercel_build.mjs`) is used by Vercel static builds, while dependency `"sarvamai": "^1.1.23"` is only used by `sarvam-test.mjs` |
| `scripts/vercel_build.mjs` | **Actively used (Vercel)** | Mirrors `frontend/public/` to `public/` on Vercel build; **NOTE:** creates an untracked `public/` directory if run locally |
| `scripts/check_secrets.py` | **Actively used** | Scans git tracked files + last 200 commits for secret patterns |
| `scripts/smoke_test.py` | **Stale / Auth mismatch risk** | Written before multi-shop login gate; inspects `/` and API calls — needs auth registration/CSRF update to run end-to-end against current secured backend (verify carefully) |
| `specs/*.md`, `HACKATHON_*.md`, `docs/Voice_Khata_Pitch_Deck.*` | **Historical docs** | Earlier Phase 1 / hackathon milestones; several sections predate Sarvam/ElevenLabs, Owner Lock, Voice ID, and Offline PWA |
