# KHATA Bugs, Gaps & Technical Debt Register

Priority-ordered register of verified bugs, configuration gaps, and technical debt observed directly in the repository today.

---

## Critical / Deployment Blockers

1. **Ephemeral SQLite on Vercel Serverless (`api/index.py:18`)**
   - `api/index.py` falls back to `DB_PATH=/tmp/khata.db`. On serverless platforms, `/tmp` is non-persistent and not shared across instances, causing customer ledgers, promises, deliveries, and auth sessions to vanish on cold starts.
   - **Remediation:** Migrate persistence to managed PostgreSQL (e.g., Neon) or host FastAPI + SQLite on a single stateful container/VM with a persistent disk volume.

2. **Docker/Nginx Body Limit & Missing Env Passthrough (`frontend/nginx.conf`, `docker-compose.yml`)**
   - `frontend/nginx.conf:7` sets `client_max_body_size 64k`, which blocks `POST /api/voice/transcribe` audio uploads (`SecurityHeadersAndLimitsMiddleware` in `backend/app/main.py` allows `5 MiB`).
   - `frontend/nginx.conf:10` sets a restrictive CSP missing `media-src 'self' blob:`, `worker-src 'self'`, and `manifest-src 'self'`, which blocks ElevenLabs TTS `blob:` audio URLs and PWA registration behind Nginx.
   - `docker-compose.yml` does not pass `SARVAM_API_KEY`, `ELEVENLABS_API_KEY`, `AUDIT_SIGNING_SECRET`, `VOICE_TEMPLATE_KEY`, `APP_ENV`, `SECURE_COOKIES`, `TRUSTED_HOSTS`, or `ALLOWED_ORIGINS` to the `backend` container.

3. **Legacy `scripts/smoke_test.py` Unauthenticated (`scripts/smoke_test.py:68-100`)**
   - Calls `POST /api/demo/seed` and `POST /api/entries` without `/api/auth/register` or `/api/auth/login` cookies and `X-CSRF-Token`, so it fails with `401` against the hardened backend.

---

## High Priority (Security & Reliability)

4. **Dev Default Fallback Secrets in Code (`backend/app/config.py`)**
   - `AUDIT_SIGNING_SECRET` logs a warning and falls back to `_FALLBACK_PROD_AUDIT_BYTES` rather than aborting startup if missing in production; `VOICE_TEMPLATE_KEY` similarly has a development fallback. Production deployments MUST enforce non-empty random secrets at startup.

5. **In-Memory Sliding-Window Rate Limiter (`backend/app/security.py`)**
   - `login_rate_limiter` and `api_rate_limiter` store counters in Python process memory. Multi-worker Uvicorn or serverless horizontal scaling will split rate-limit state across processes.

6. **Weak/Unenforced Foreign Keys on Nullable Cross-Links (`backend/app/db.py`)**
   - Some optional links (such as commitment source delivery / customer name references or `audit_events` actor labels) allow nullable or soft references for offline/manual flexibility rather than strict DB `FOREIGN KEY ... ON DELETE` constraints across every auxiliary column.

---

## Medium Priority (Voice, Localisation & Sync Tech Debt)

7. **Acoustic Voice ID Precision & Anti-Spoofing (`backend/app/services/voice_id.py`)**
   - Uses lightweight feature extraction and cosine/statistical similarity with explicit uncertainty states (`Unable to determine` when close) rather than neural speaker embeddings with anti-spoofing. Never use as sole auth factor (currently properly restricted as advisory attribution beside Owner PIN + password auth).

8. **Ruff Lint Debt (`68` Warnings)**
   - `python -m ruff check backend scripts` reports `68` issues, primarily `B008` (FastAPI `Depends()` defaults), `I001` (unsorted imports), `BLE001` (broad `except Exception`), and `2` unused test symbols (`F401` in `test_owner_security.py`, `F841` in `test_security.py`).

9. **Localisation Coverage Nuances**
   - Core UI strings (`625` keys in `en.json`, `hi.json`, `ta.json`) are 100% key-synchronized and reactive, but legacy hardcoded developer comments/titles in `docs/Voice_Khata_Pitch_Deck.html` and `specs/` remain unlocalized, and dynamic user-entered names/products intentionally remain in their original script rather than being auto-translated.

---

## Low / Cosmetic & Housekeeping

10. **Documentation Drift (`README.md`, `HACKATHON_*.md`)**
    - `README.md` still mentions `376 tests` and an earlier phase layout; several `HACKATHON_*.md` files in the root reflect pre-hardening or pre-offline milestones and have been superseded by this `KHATA_HANDOVER/` package.

11. **Dual Static & Legacy Code Artefacts**
    - Both `package.json` (`sarvamai` script helper `sarvam-test.mjs`) and Python backend Sarvam HTTP integration (`backend/app/services/voice/stt.py`) coexist in the repo (`sarvam-test.mjs` is an isolated CLI probe script, not used at runtime).
