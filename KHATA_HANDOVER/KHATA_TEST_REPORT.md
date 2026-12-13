# KHATA Verification & Test Report

**Verification Date:** 2026-12-13  
**Scope:** Full automated backend/NLU/security/i18n/offline pytest run, Ruff lint inspection, and repository secret scan (executed read-only during handover audit).

---

## 1. Automated Test Suite (`pytest`)

- **Command:** `$env:PYTHONPATH="backend"; python -m pytest backend\tests -v`
- **Outcome:** **`409 passed in 94.13s (0:01:34)`** — `0 failed`, `0 skipped`, `0 errors` (`PYTEST_EXIT=0`).

### Test Breakdown Across All 12 Files

| Test File | Collected / Passed | Primary Coverage |
|---|---|---|
| `backend/tests/test_api.py` | `26` | Auth lifecycle, Khata entries/customers, idempotency, rate limits, legacy/API integration |
| `backend/tests/test_business_pillars.py` | `5` | Promise Ledger, Lost Sale Ledger, Aaya Kya?, Overview KPIs, cross-module promise creation |
| `backend/tests/test_hackathon_readiness.py` | `3` | Off-script natural language phrasings, 4-part end-to-end demo flow, deterministic edge math |
| `backend/tests/test_i18n_completeness.py` | `4` | Key parity across `en.json` / `hi.json` / `ta.json` (`625` keys), no missing/untranslated keys, UI reference validation |
| `backend/tests/test_ledger.py` | `5` | Core deterministic ledger arithmetic, running balance invariants, soft void/correction accounting |
| `backend/tests/test_names.py` | `12` | Multilingual Indian person/supplier name extraction and phonetic disambiguation |
| `backend/tests/test_numbers.py` | `65` | Hindi, Tamil, and English number-word parsing and currency amounts |
| `backend/tests/test_offline_sync.py` | `4` | Offline draft idempotency, offline queue batch replay, sync conflict/error responses |
| `backend/tests/test_owner_security.py` | `5` | Owner Lock PIN verification, RBAC role restrictions, Voice ID enrolment/removal, hash-chained audit verification |
| `backend/tests/test_parser.py` | `268` | NLU utterance intents (`en-IN`, `hi-IN`, `ta-IN`, code-mixed) and boundary cases |
| `backend/tests/test_security.py` | `5` | Multi-shop IDOR/BOLA isolation, cookie flags, CSRF enforcement, rate limiting |
| `backend/tests/test_voice_providers.py` | `7` | Sarvam STT & ElevenLabs TTS endpoints, audio validation, error mapping (`401`/`403`/`429`), provider config checks |
| **Total** | **`409`** | **100% pass rate** |

> **Historical Test Count Reconciliation:** `README.md` still references `376 tests` from the initial Khata release, and intermediate hackathon documents cite `384` / `389` tests after adding Business Pillars. Subsequent security, i18n, voice-provider, and offline-sync suites brought the actual current total to **`409` tests**.

---

## 2. Static Analysis & Secret Scanning

### Ruff Linter (`backend` & `scripts`)
- **Command:** `python -m ruff check backend scripts`
- **Outcome:** Exit code `1` — **`Found 68 errors`** across existing code (no test failures caused, stylistic/strict-rule warnings):
  - `B008` (FastAPI `Depends(...)` in function defaults inside routers)
  - `I001` (Import block sorting)
  - `BLE001` (Blind `except Exception`)
  - `SIM118` (`key in dict.keys()` style)
  - `F401` (Unused `utc_iso` import in `backend/tests/test_owner_security.py`)
  - `F841` (Unused `login2` local variable in `backend/tests/test_security.py`)

### Secret Scanner (`scripts/check_secrets.py`)
- **Command:** `python scripts\check_secrets.py`
- **Outcome:** Exit code `0` — **`No secrets found`**.

---

## 3. Legacy Smoke Script Observation (`scripts/smoke_test.py`)

- Inspection of `scripts/smoke_test.py` (lines 1-100) shows it sends unauthenticated requests directly to `POST /api/demo/seed` and `POST /api/entries` without first calling `/api/auth/register` or `/api/auth/login` or attaching `X-CSRF-Token`.
- Since security hardening protected all business and demo routes behind session cookies + CSRF validation, running `scripts/smoke_test.py` unmodified against the hardened backend will fail with `401 Unauthorized`.

---

## 4. Untested / Hardware-Dependent Areas

1. **Live Sarvam & ElevenLabs Production Quota/Audio Quality on Real Devices:** `test_voice_providers.py` validates backend endpoint contracts, audio checks, and error handling with mocked upstream HTTP responses; live Sarvam Saaras v4 transcription accuracy and ElevenLabs TTS playback depend on valid runtime API keys (`SARVAM_API_KEY`, `ELEVENLABS_API_KEY`) and network connectivity.
2. **Browser Native `SpeechRecognition.processLocally` / `install()`:** Feature-detected at runtime; exact availability of Hindi/Tamil on-device language packs depends on the user's Chrome/OS version and cannot be guaranteed inside headless pytest runs.
3. **Speaker Verification Against Spoofing / Replay Attacks:** KHATA Voice ID records consent and encrypted statistical feature templates (`MFCC` + `F0`/pitch + jitter/energy statistics via Web Audio/SciPy-free DSP or lightweight features), NOT deep-neural anti-spoofing, and has not undergone replay/synthetic-voice attack testing.
4. **Live Docker Compose + Nginx Proxy End-to-End Test:** Not re-executed during this read-only audit; known `nginx.conf` CSP & 64 KiB upload limit conflicts must be fixed before Docker production use.
