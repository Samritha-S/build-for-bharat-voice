# KHATA Deployment & Operations Guide

## 1. Verified Local Runtime & Dependencies

| Component | Verified Version | Source |
|---|---|---|
| Python | `3.14.3` | Local toolchain verification |
| Node.js | `v24.14.0` | Local toolchain verification |
| npm | `11.9.0` | Local toolchain verification |
| FastAPI | `0.115.6` | `backend/requirements.txt` |
| Uvicorn | `0.34.0` | `backend/requirements.txt` |
| argon2-cffi | `23.1.0` | `backend/requirements.txt` |
| httpx | `>=0.27.0` (`0.28.1` in `requirements-dev.txt`) | `backend/requirements.txt` |
| python-multipart | `>=0.0.9` | `backend/requirements.txt` |
| python-dotenv | `>=1.0.1` | `backend/requirements.txt` |
| cryptography | `>=44.0.0` | `backend/requirements.txt` |
| tzdata | `2025.1` | `backend/requirements.txt` |
| sarvamai (Node dev/test dep) | `^1.1.23` | `package.json` |
| pytest / ruff (Dev) | `pytest==8.3.4`, `ruff==0.9.4` | `backend/requirements-dev.txt` |

---

## 2. Environment Variables (`backend/app/config.py` & `.env.example`)

All values below are sanitised reference definitions. **Never commit `.env` or `.env.local`**.

| Variable | Default / Fallback | Purpose |
|---|---|---|
| `APP_ENV` | `"development"` | Switches cookie `Secure` flag, OpenAPI `/docs` exposure, CORS/TrustedHost strictness, and `AUDIT_SIGNING_SECRET` enforcement. Set to `"production"` in production. |
| `DB_PATH` | `./data/khata.db` (or `/tmp/khata.db` in `api/index.py`) | SQLite database path. Automatically converted to `abs` path. |
| `ALLOWED_ORIGINS` | Dev: localhost origins on ports `3000`, `8000`, `5173`, `8080` | Comma-separated CORS allowlist (required in production if cross-origin). |
| `TRUSTED_HOSTS` | Dev: `localhost,127.0.0.1,testserver` | Comma-separated `TrustedHostMiddleware` allowlist. Set explicit hostnames in production. |
| `SECURE_COOKIES` | Auto (`true` in production, `false` in dev) | Forces `Secure` and `__Host-vk_session` cookie attributes. |
| `ALLOW_DEMO_RESET` | `false` (`true` in dev fixtures) | Enables `POST /api/demo/seed` inside authenticated shop scope. Keep `false` in production. |
| `LOG_LEVEL` | `INFO` | Application logging verbosity. |
| `SARVAM_API_KEY` | `""` | Server-side key for `POST https://api.sarvam.ai/speech-to-text` (`saaras:v4`). |
| `SARVAM_STT_MODEL` | `saaras:v4` | Sarvam STT model identifier. |
| `SARVAM_STT_MODE` | `transcribe` | Default STT mode (overridable per request, e.g., `codemix`). |
| `SARVAM_API_BASE_URL` | `https://api.sarvam.ai` | Base URL for Sarvam API. |
| `ELEVENLABS_API_KEY` | `""` | Server-side key for ElevenLabs streaming TTS. |
| `ELEVENLABS_MODEL_ID` | `eleven_multilingual_v2` | ElevenLabs TTS model ID. |
| `ELEVENLABS_VOICE_ID_EN` | `""` (or default fallback configured in `provider_config.py`) | Voice ID for English confirmations. |
| `ELEVENLABS_VOICE_ID_HI` | `""` | Voice ID for Hindi confirmations. |
| `ELEVENLABS_VOICE_ID_TA` | `""` | Voice ID for Tamil confirmations. |
| `VOICE_PROVIDER_TIMEOUT_SECONDS` | `20` | HTTP timeout for STT/TTS upstream requests. |
| `AUDIT_SIGNING_SECRET` | Dev fallback (`_FALLBACK_PROD_AUDIT_BYTES` warning if missing in prod) | HMAC-SHA256 key used by hash-chained audit checkpoints. Must be set in production! |
| `VOICE_TEMPLATE_KEY` | Derived/fallback key | Dedicated secret for Fernet encryption of `voice_profiles` biometric embeddings. |
| `LLM_API_KEY` | `""` | Legacy/optional variable passed through in `docker-compose.yml`; deterministic parser works without it. |
| `VERCEL_SEED_ON_COLD_START` | `""` | Set in `api/index.py` on Vercel cold starts if `/tmp/khata.db` is unseeded. |

---

## 3. Common Developer Commands (PowerShell)

### Local Backend + Static Frontend (Single-Origin Uvicorn via `api/index.py`)
```powershell
$env:DB_PATH = "./data/khata.db"
$env:APP_ENV = "development"
$env:ALLOW_DEMO_RESET = "true"
$env:TRUSTED_HOSTS = "localhost,127.0.0.1"
python -m uvicorn api.index:app --host 127.0.0.1 --port 8000
```

### Run Test Suite
```powershell
$env:PYTHONPATH = "backend"
python -m pytest backend\tests -v
```

### Run Linter & Secret Scanner
```powershell
python -m ruff check backend scripts
python scripts\check_secrets.py
```

### Build Vercel Frontend Output
```powershell
npm run build
# Runs node scripts/vercel_build.mjs -> prepares public/ static bundle for Vercel
```

---

## 4. Deployment Topologies & Critical Configuration Warnings

### A. Vercel (`vercel.json` + `api/index.py` + `scripts/vercel_build.mjs`)
- `api/index.py` wraps FastAPI as a Python Serverless Function and mounts `frontend/public` or falls back to `os.environ.setdefault("DB_PATH", "/tmp/khata.db")`.
- **CRITICAL LIMITATION — Ephemeral `/tmp/khata.db`:** On Vercel serverless functions, `/tmp` is ephemeral per warm lambda container and not shared across instances or retained across redeploys/cold starts. This makes Vercel `/tmp/khata.db` suitable for demos/prototypes ONLY, **not persistent production bookkeeping**. Production deployment requires migrating `backend/app/db.py` to persistent external storage (e.g., PostgreSQL / Neon / Turso) or hosting on a persistent stateful container/VM with a mounted disk volume.

### B. Docker Compose (`docker-compose.yml` + `backend/Dockerfile` + `frontend/Dockerfile` + `frontend/nginx.conf`)
Two known deployment configuration bugs exist in the current Docker/Nginx setup:
1. **Missing Env Passthrough (`docker-compose.yml`):** Only `DB_PATH`, `ALLOW_DEMO_RESET`, `LLM_API_KEY`, and `LOG_LEVEL` are forwarded to the `backend` service. `SARVAM_API_KEY`, `ELEVENLABS_API_KEY`, `AUDIT_SIGNING_SECRET`, `VOICE_TEMPLATE_KEY`, `APP_ENV`, `SECURE_COOKIES`, `TRUSTED_HOSTS`, and `ALLOWED_ORIGINS` are omitted, meaning Sarvam STT and ElevenLabs TTS will report unconfigured in Docker unless added.
2. **Nginx Body Limit & CSP Mismatch (`frontend/nginx.conf`):**
   - `client_max_body_size 64k;` (`nginx.conf:7`) will reject multipart audio uploads to `POST /api/voice/transcribe` (which supports up to `5 MiB` in FastAPI's `SecurityHeadersAndLimitsMiddleware`) with `413 Request Entity Too Large` unless increased for the `/api/voice/transcribe` location.
   - `nginx.conf:10` sets a stricter CSP (`default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`) that omits `media-src 'self' blob:`, `worker-src 'self'`, and `manifest-src 'self'` present in FastAPI's `_CSP_POLICY`, potentially blocking ElevenLabs `blob:` playback and PWA Service Worker / manifest under Nginx.
