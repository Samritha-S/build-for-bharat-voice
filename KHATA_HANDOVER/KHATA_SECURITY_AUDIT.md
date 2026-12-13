# KHATA — Security Audit & Risk Assessment

> **Authority:** Audited directly against `backend/app/main.py`, `backend/app/security.py`, `backend/app/config.py`, `backend/app/services/owner_lock.py`, `backend/app/services/voice_id.py`, `backend/app/services/audit.py`, `frontend/nginx.conf`, `frontend/public/js/api.js`, and `frontend/public/js/local-crypto.js`. **No actual credentials, keys, or `.env` values are included.**

---

## 1. Implemented Security Controls

### Authentication, Passwords & Sessions (`security.py`, `services/auth.py`, `routes/auth.py`)
- **Password Hashing:** `argon2-cffi` Argon2id (`time_cost=3`, `memory_cost=65536` [64 MiB], `parallelism=2`, `hash_len=32`, `salt_len=16`). Unknown usernames execute `dummy_verify_password()` to mitigate user-enumeration timing attacks. Password policy enforces 10–128 chars with >=1 letter and >=1 number (`validate_password_strength`).
- **Opaque Server-Managed Sessions:** 256-bit URL-safe random token stored only as its SHA-256 hex digest in `sessions.id_hash`. Sent via cookie (`__Host-vk_session` when `SECURE_COOKIES=true`, `vk_session` otherwise) with `HttpOnly=True`, `SameSite=Lax`, `Path=/`, server-enforced TTL (`SESSION_TTL_SECONDS`, default 24h), last-seen tracking, and session rotation upon login & step-up elevation.
- **CSRF Protection:** 256-bit `csrf_token` tied per session, stored strictly in JS memory (`api.js` — never `localStorage`/`sessionStorage`), validated via constant-time `hmac.compare_digest` on `X-CSRF-Token` for every protected `POST`/`PATCH`/`DELETE`.

### Multi-Shop Data Isolation (IDOR Protection)
- `shop_id` is **never accepted** from request payloads or query parameters for data access; it is always derived server-side from `auth.shop_id` on `sessions`.
- All 11 routers & services scope `SELECT`, `INSERT`, `UPDATE`, and `DELETE` queries by `shop_id`. Cross-shop ID lookups return `404`. Verified by cross-shop IDOR tests in `test_security.py`, `test_owner_security.py`, and `test_offline_sync.py`.

### Owner Lock (RBAC, Step-Up Auth & Staff Approval Workflow) (`owner_lock.py`)
- **Roles:** `owner`, `admin` (equivalent owner privileges), `staff` (can create entries/records; blocked from destructive/governance ops; optionally held as `pending_owner_approval` when `require_staff_approval=true` or when staff submits a delivery discrepancy), and `readonly` (blocked from all write endpoints via `403 insufficient_permissions`).
- **Step-Up Authentication:** Sensitive actions (entry void, entry correction, cancelled/disputed promise transitions, security settings changes, passkey CRUD, staff CRUD, approval decisions, Voice ID enrol/delete, creating signed audit checkpoints, delivery discrepancy approvals) call `assert_owner_step_up()` checking `step_up_verified_at` within `step_up_ttl_seconds` (default 300s).
- **Supported Step-Up Methods:** Account Password, Owner PIN (`6–12` digits, hashed with Argon2id), or Device Passkey (WebAuthn ECDSA P-256 signature verification via `cryptography`, verifying origin, RP ID hash, User Present bit, one-time challenge expiry/consumption, and monotonic `sign_count`). Rate-limited at `6 / 300s / user_id`.

### KHATA Voice ID (Speaker Attribution — Non-Authoritative) (`voice_id.py`)
- Explicit opt-in consent (`consent_version='khata-voice-id-v1'`, owner step-up required) stores only normalized 24-band spectral centroids/variances (3–5 enrolment samples checked for consistency) encrypted at rest with **AES-256-GCM** (`VOICE_TEMPLATE_KEY`). No raw enrolment audio is persisted.
- Returns non-authoritative labels (`owner_voice_likely` if cosine similarity >= `0.86`, `different_speaker_detected` if `< 0.72` and SNR >= 6 dB, else `unable_to_determine` / `voice_id_unavailable`). **Explicitly separated from authentication/authorisation — never unlocks Owner Lock or approves transactions alone.**

### Tamper-Evident Audit History (`audit.py`, `db.py`)
- All major business & security actions append to `audit_events` with sequential per-shop `seq`, `prev_hash`, and SHA-256 canonical `event_hash`.
- SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers (`trg_audit_events_no_update`, `trg_audit_events_no_delete`) block SQL updates/deletes through the DB engine.
- `POST /api/audit/checkpoints` signs chain head with **HMAC-SHA256** (`AUDIT_SIGNING_SECRET`); `GET /api/audit/verify` recomputes every hash link and verifies checkpoint signature. Documented honestly in UI & code that direct OS host/root filesystem compromise can still alter SQLite files.

### Transport, Input, SQLi, Rate Limits & Local Browser Storage
- **SQL Injection:** All queries use parameterized `?` bindings (no user input interpolated into SQL strings; only internal static table names in `db.py` migration loop).
- **Headers & Payloads (`main.py`):** Enforces `TrustedHostMiddleware`, strict `CORS` (`allow_origins` strips `*`; prod requires `https://`), `CSP` (`default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, HSTS when HTTPS/prod, `Cache-Control: no-store` on `/api/*`, and 64 KiB body cap (`5 MiB` for audio STT only).
- **Local Offline Security (`local-crypto.js`):** Optional 4–8 digit Local PIN derives AES-GCM-256 keys via PBKDF2-SHA256 (`120k` iters) to encrypt IndexedDB business slices, drafts, and audio blobs.

---

## 2. Missing Protections, Risks & Vulnerabilities Discovered

| Severity | Finding | Location | Risk & Impact |
|---|---|---|---|
| **High** | **Nginx Docker proxy rejects Voice STT & blocks SW/PWA/audio blobs** | `frontend/nginx.conf:7,10` | `client_max_body_size 64k;` causes Nginx HTTP `413` on `/api/voice/transcribe` uploads (`>64 KB`), and its CSP header omits `media-src 'self' blob:`, `worker-src 'self'`, `manifest-src 'self'`, breaking audio playback and SW registration in Docker deployments! |
| **High** | **In-memory rate limiters & STT cache don't persist or share across instances** | `backend/app/security.py`, `services/voice/stt.py` | Multi-worker or serverless horizontal scaling resets brute-force lockouts (`login_rate_limiter`, `stepup_rate_limiter`) and 120s Sarvam idempotency across cold starts/instances. |
| **High** | **Fallback ephemeral HMAC secret if `AUDIT_SIGNING_SECRET` unset in prod** | `backend/app/config.py:137-138` | `secrets.token_bytes(32)` is regenerated per process on restart if env var is missing, invalidating prior `audit_checkpoints` verification signatures and AES-GCM `voice_profiles` decryption (`VOICE_TEMPLATE_KEY` falls back to audit secret!). |
| **Medium** | **No WebAuthn User-Verification (`UV`) flag or Attestation requirement** | `backend/app/services/owner_lock.py` | Passkey verification validates ECDSA P-256 signature, origin, RP ID, and `UP` (`0x01`) bit; suitable for possession check, less strict if UV biometric enforcement was assumed (`userVerification: "preferred"` on frontend). |
| **Medium** | **Voice ID spectral centroid lacks anti-replay / liveness defense** | `backend/app/services/voice_id.py`, `js/speech.js` | A recorded playback of the owner's voice near the mic would produce high spectral cosine similarity (mitigated architecturally by making Voice ID non-authoritative only). |
| **Medium** | **CSP `unsafe-eval` note & offline browser storage trust limit** | `local-crypto.js`, Browser IDB | Browser IndexedDB protects against casual shared-device snooping when PIN-locked, but cannot defend against a local attacker with DevTools access *while unlocked* or physical OS malware. |
| **Low** | **No scheduled DB backup mechanism included** | Repo infrastructure | No automated SQLite `.backup` cron/export utility exists in Docker or FastAPI; backups rely on external volume snapshots. |
| **Low** | **`debug.py`/`debug.js` client logger accessible via `?debug=1`** | `frontend/public/js/debug.js` | Exposes live interim transcripts & noise RMS in-page when `#debug=1` or `?debug=1` is passed (UI debugging aid; not persisted server-side). |
