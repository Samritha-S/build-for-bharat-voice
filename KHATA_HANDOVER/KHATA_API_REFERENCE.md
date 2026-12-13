# KHATA — Complete API Reference

> **Authority:** Verified against `backend/app/routes/*.py`, `backend/app/schemas.py`, and `backend/app/security.py`. All 56 application endpoints (plus 4 development-only OpenAPI/docs routes and `/health`) are documented below. Synthetic data only; secrets redacted.

---

## 1. Conventions, Auth, Rate Limiting & Error Envelope

- **Base URL:** Same-origin (`""`) in Docker Nginx & Vercel; direct FastAPI `:8000` in local dev.
- **Session Cookie:** `vk_session` (`__Host-vk_session` when `SECURE_COOKIES=true`), `HttpOnly`, `SameSite=Lax`, `Path=/`. Never expose in `localStorage`.
- **CSRF Protection (`require_csrf`):** All mutating protected routes (`POST`, `PATCH`, `DELETE`) require header `X-CSRF-Token` matching the server session's `csrf_token`.
- **RBAC Dependencies:**
  - `require_auth`: Valid non-expired session cookie (all roles including `readonly`).
  - `require_csrf`: Valid session + matching `X-CSRF-Token` (`POST /api/voice/*`, `/api/security/voice-id/match`, `/api/auth/logout`).
  - `require_write_access`: Valid session + CSRF + blocks `role == 'readonly'` (returns `403 insufficient_permissions`).
  - `require_owner`: Valid session + CSRF + `role in ('owner', 'admin')` (`403 owner_only`). Some operations also invoke `assert_owner_step_up()` returning `403 owner_step_up_required` when step-up window expired.
  - `require_owner_auth`: Valid session + `role in ('owner', 'admin')` (for GET `/api/audit/*`, `/api/security/staff`, `/api/security/approvals`).
- **Max Request Body (`SecurityHeadersAndLimitsMiddleware`):** `MAX_REQUEST_BODY_BYTES` (default `65536` = 64 KiB) for all routes except `POST /api/voice/transcribe` (`MAX_VOICE_AUDIO_BYTES`, default `5242880` = 5 MiB).
- **Standard Error Response Envelope:**
  ```json
  { "error": { "code": "sync_conflict", "message": "...", "details": { ... } } }
  ```

---

## 2. Authentication Routes (`/api/auth`)

| Method | Path | Auth | Rate Limit | Request Body | Success | Errors |
|---|---|---|---|---|---|---|
| `POST` | `/api/auth/register` | Public | 10 / 300s / IP | `RegisterRequest` (`shop_name`, `username` 3..60 `[a-zA-Z0-9._-]`, `password` 10..128 w/ letter+digit) | `201` + Set-Cookie + `{user, shop, csrf_token}` | `400 weak_password/invalid_username`, `409 username_taken`, `429 rate_limited` |
| `POST` | `/api/auth/login` | Public | 10/300s IP & 5/300s user | `LoginRequest` (`username`, `password`) | `200` + Set-Cookie + `{user, shop, csrf_token}` (rotates old session) | `401 invalid_credentials`, `429 rate_limited` |
| `POST` | `/api/auth/logout` | `require_csrf` | — | None | `200` `{"logged_out": true}` + clears cookie | `401`, `403 invalid_csrf` |
| `GET` | `/api/auth/me` | `require_auth` | — | — | `200` `{user, shop, csrf_token, security}` | `401 unauthorized/session_expired` |

---

## 3. Original Khata Routes (`/api/entries`, `/api/customers`, `/api/summary/today`, `/api/demo`)

| Method | Path | Auth | Purpose & Validation | Success | Idempotency / Conflict / Errors |
|---|---|---|---|---|---|
| `POST` | `/api/entries` | `require_write_access` | Create credit/payment (`amount` `1..10_000_000`, `type` `'credit'\|'payment'`, `language`, optional `customer_id`, `customer_name`, `spoken_text`, `item_note`, `client_request_id`, `expected_customer_balance`, `force_resolve_conflict`, `source`, `voice_attribution`). Creates customer/alias if `customer_id` omitted. | `201` (new) / `200` (idempotent replay) `{entry, customer}` | Idempotent by `(shop_id, client_request_id)`. Returns `409 sync_conflict` if `expected_customer_balance` differs unless `force_resolve_conflict=true`. `400 invalid_name`, `404 customer_not_found`. |
| `POST` | `/api/entries/{entry_id}/void` | `require_write_access` + `assert_owner_step_up` (owner/PIN/passkey) | Soft-reverses entry (`voided_at` set, appends audit). Accepts optional `{reason}`. | `200` `{entry, customer}` | Preserves original record; `404 entry_not_found`, `403 owner_step_up_required` |
| `POST` | `/api/entries/{entry_id}/correct` | `require_owner` + `assert_owner_step_up` | Traceable owner correction (`CorrectEntryRequest`: `amount`, optional `type`/`item_note`, `reason` >=3 chars, `client_request_id`). Preserves original row. | `201` (new) / `200` | `404 entry_not_found`, `400 already_superseded` |
| `DELETE` | `/api/entries/{entry_id}` | `require_write_access` | Explicitly forbidden hard delete. | — | `403 history_immutable` |
| `GET` | `/api/customers` | `require_auth` | List shop's customers sorted by balance DESC + `total_baaki`. | `200` `{customers, total_baaki}` | Strict `shop_id` filter |
| `GET` | `/api/customers/{customer_id}` | `require_auth` | Customer detail (`entries`, `history_entries` incl. voided/pending, computed `balance`). | `200` | `404 customer_not_found` (cross-shop returns 404) |
| `GET` | `/api/summary/today` | `require_auth` | Today's (IST) `credit_total`, `payment_total`, active `entries` count (`TodaySummaryResponse`). | `200` | — |
| `POST` | `/api/demo/seed` | `require_write_access` | Populate sample EN/HI/TA data for authenticated shop (`?reset=true` deletes prior shop data only when `ALLOW_DEMO_RESET=true`). | `200` `{seeded, customers, entries}` | `403 demo_disabled` in prod if reset requested while disabled |

**Synthetic Request/Response (`POST /api/entries`):**
```json
// Request
{
  "customer_name": "Ramesh",
  "type": "credit",
  "amount": 250,
  "language": "en-IN",
  "client_request_id": "req-550e8400-e29b-41d4-a716-446655440000",
  "source": "voice",
  "expected_customer_balance": 500
}
// Response (201)
{
  "entry": { "id": 14, "customer_id": 1, "type": "credit", "amount": 250, "approval_status": "confirmed" },
  "customer": { "id": 1, "display_name": "Ramesh", "balance": 750 }
}
```

---

## 4. Promise Ledger Routes (`/api/promises`)

| Method | Path | Auth | Validation / Request | Response & Notes |
|---|---|---|---|---|
| `GET` | `/api/promises` | `require_auth` | Optional `?status=open\|pending\|overdue\|partially_fulfilled\|fulfilled\|cancelled\|disputed\|all`, `?party_name=` | `200` `{commitments, counts, party_groups}` (overdue computed dynamically vs IST today) |
| `POST` | `/api/promises` | `require_write_access` | `CreateCommitmentRequest` (`party_name`, `party_kind`, `commitment_type`, `description`, optional `item_name`, `quantity`, `unit`, `amount`, `due_date`, `due_condition`, `source_delivery_id`, `client_request_id`) | `201` (new) / `200` (idempotent replay by `client_request_id`) `{commitment}`; `400 invalid_promise`, `404 not_found` |
| `GET` | `/api/promises/{commitment_id}` | `require_auth` | Path `commitment_id` | `200` `{commitment}` incl. chronological `events[]`; `404 promise_not_found` |
| `POST` | `/api/promises/{commitment_id}/fulfil` | `require_write_access` (Owner step-up if `new_status` in `cancelled`, `disputed`) | `FulfilCommitmentRequest` (`fulfilled_quantity_delta`, `fulfilled_amount_delta`, `mark_fulfilled`, `new_status`, `note`, `transcript`, `client_request_id`, `expected_updated_at`, `force_resolve_conflict`) | `200` `{commitment}`. Idempotent via `(commitment_id, client_request_id)`. Returns `409 sync_conflict` if stale `expected_updated_at`. `404 promise_not_found` |
| `DELETE` | `/api/promises/{commitment_id}` | `require_write_access` | Hard delete blocked | `403 history_immutable` |

---

## 5. Lost Sale Ledger Routes (`/api/lost-sales`)

| Method | Path | Auth | Validation / Request | Response & Notes |
|---|---|---|---|---|
| `GET` | `/api/lost-sales` | `require_auth` | Query `?period=today\|7d\|30d\|custom`, `?start_date=`, `?end_date=` | `200` `{period, total_events, total_customers, products[], reason_breakdown[], insights[], events[]}` |
| `POST` | `/api/lost-sales` | `require_write_access` | `CreateMissedDemandRequest` (`product_name`, optional `customer_count` `1..10000`, `requested_quantity` `>0`, `unit`, `reason`, `notes`, `original_transcript`, `client_request_id`) | `201` (new) / `200` (idempotent replay) `{event}`; `400 invalid_lost_sale` |
| `PATCH` | `/api/lost-sales/{event_id}/reason` | `require_write_access` | `UpdateMissedDemandReasonRequest` (`reason`, optional `notes`, `source`) | `200` `{event}`; `404 lost_sale_not_found` |

---

## 6. Aaya Kya? & Overview Routes (`/api/deliveries`, `/api/overview`, `/api/suppliers`)

| Method | Path | Auth | Validation / Request | Response & Notes |
|---|---|---|---|---|
| `GET` | `/api/deliveries` | `require_auth` | Query `?limit=30` (`1..100`) | `200` `{deliveries[], total, discrepancy_count}` |
| `POST` | `/api/deliveries` | `require_write_access` | `CreateDeliveryRequest` (`supplier_name`, `delivery_reference`, `delivery_date`, `notes`, `items[1..50]` with `expected_quantity`, `received_quantity`, `damaged_quantity`) | `201` / `200` (idempotent by `client_request_id`) `{delivery}`. Auto-computes `missing_quantity` & `excess_quantity`. Flags `pending_owner_approval` if non-owner submits discrepancy. |
| `GET` | `/api/deliveries/{delivery_id}` | `require_auth` | Path `delivery_id` | `200` `{delivery}` incl. `linked_commitments[]`; `404 delivery_not_found` |
| `POST` | `/api/deliveries/{delivery_id}/commitments` | `require_write_access` | `CreateDeliveryCommitmentsRequest` (`item_ids[]`, `due_condition`) | `201` `{commitments[], count}` (skips already-linked open items cleanly) |
| `POST` | `/api/deliveries/{delivery_id}/approve` | `require_owner` + `assert_owner_step_up` | `ApproveDeliveryRequest` (`notes`, `client_request_id`) | `200` `{delivery}` (sets `status='resolved'`, `approval_status='confirmed'`) |
| `DELETE` | `/api/deliveries/{delivery_id}` | `require_write_access` | Hard delete blocked | `403 history_immutable` |
| `GET` | `/api/overview` | `require_auth` | None | `200` `{khata, promises, lost_sales, deliveries, attention[]}` |
| `GET` | `/api/suppliers` | `require_auth` | None | `200` `{suppliers[]}` |

---

## 7. Voice, Sarvam STT, ElevenLabs TTS & Vocabulary Routes (`/api/voice`)

| Method | Path | Auth & Rate Limit | Request | Response & Errors |
|---|---|---|---|---|
| `GET` | `/api/voice/providers` | `require_auth` | None | `200` `{providers: {stt_provider, stt_configured, stt_model, default_mode, supported_modes, max_duration_seconds, max_audio_bytes, tts_provider, tts_configured, tts_model, tts_output_format, external_processing_disclosure}, languages[]}` |
| `POST` | `/api/voice/transcribe` | `require_csrf`, **60/min/shop**, 5 MiB cap | `multipart/form-data`: `file`, `language` (`en-IN`/`hi-IN`/`ta-IN`/`unknown`), `mode`, `duration_seconds`, `client_request_id` | `200` `VoiceTranscribeResponse` `{transcript, detected_language, language_confidence, request_id, provider_status, mode, model, latency_ms, deduplicated}`. Errors: `400 empty_audio/invalid_audio_type/audio_too_long`, `413 audio_too_large`, `429 rate_limited/stt_rate_limited`, `502 stt_auth_failed`, `503 stt_not_configured/stt_unavailable`, `504 stt_timeout`. |
| `POST` | `/api/voice/speak` | `require_csrf`, **90/min/shop** | `VoiceSpeakRequest` (`text` 1..400, `language`, `context`) | `200` Streaming `audio/mpeg` (`Cache-Control: no-store`). Errors: `400 invalid_tts_text`, `429 tts_rate_limited`, `502 tts_auth_failed`, `503 tts_not_configured/tts_unavailable`, `504 tts_timeout`. |
| `POST` | `/api/voice/interpret` | `require_csrf`, **120/min/shop** | `VoiceInterpretRequest` (`text` 1..300, `alternatives[]`, `language`, `languages_to_try[]`, `expecting`, `pending`, `gate`) | `200` `VoiceInterpretResponse` `{intent, slots, missing, customer, result, confidence, normalized_text, detected_language, wake, remaining_text, has_recognised_word, trailing_confirm, trailing_large_confirm, module_data}`. |
| `GET` | `/api/voice/vocabulary` | `require_auth` | None | `200` `{terms[], languages[]}` |
| `POST` | `/api/voice/vocabulary` | `require_write_access` | `CreateVocabularyTermRequest` (`term` 1..80, `category`, `language`) | `201` (new) / `200` (duplicate term) `{term}` |
| `DELETE` | `/api/voice/vocabulary/{term_id}` | `require_write_access` | Path `term_id` | `200` `{deleted: true, id}` / `404 vocabulary_not_found` |

---

## 8. Security Governance, Voice ID & Audit History Routes (`/api/security`, `/api/audit`, `/health`)

| Method | Path | Auth / Role | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Returns `{"status": "ok"}` |
| `GET` | `/api/security/status` | `require_auth` | Safe Owner Lock, Voice ID, passkey & unread alert counts |
| `POST` | `/api/security/lock` | `require_owner` | Clears session `step_up_verified_at` |
| `POST` | `/api/security/step-up` | `require_owner` (6 / 300s / user) | Verifies `password`, `pin`, or WebAuthn ECDSA `passkey`; rotates session + CSRF |
| `POST` | `/api/security/passkeys/challenge` | `require_owner` | Issues 5-min WebAuthn challenge |
| `POST` | `/api/security/passkeys/register` | `require_owner` + step-up | Stores ECDSA SPKI public key (`201`) |
| `DELETE` | `/api/security/passkeys/{passkey_id}` | `require_owner` + step-up | Deletes registered owner passkey |
| `PATCH` | `/api/security/settings` | `require_owner` + step-up | Updates `owner_lock_enabled`, `require_staff_approval`, `step_up_ttl_seconds`, `owner_pin` |
| `GET` | `/api/security/staff` | `require_owner_auth` | Lists shop staff/readonly accounts |
| `POST` | `/api/security/staff` | `require_owner` + step-up | Creates `staff` or `readonly` account (`201`) |
| `PATCH` | `/api/security/staff/{user_id}` | `require_owner` + step-up | Updates role or deactivates account (revokes active sessions) |
| `GET` | `/api/security/approvals` | `require_owner_auth` | Lists `pending_owner_approval` records across Khata, Promises, Lost Sales, Deliveries |
| `POST` | `/api/security/approvals/{module}/{record_id}` | `require_owner` + step-up | Approves or rejects staff draft |
| `POST` | `/api/security/voice-id/enrol` | `require_owner` + step-up | Enrols encrypted 24-band template (3–5 samples, requires `consent_accepted=true`) |
| `DELETE` | `/api/security/voice-id` | `require_owner` + step-up | Deletes biometric template & disables Voice ID |
| `POST` | `/api/security/voice-id/match` | `require_csrf` | Computes cosine similarity attribution (`owner_voice_likely` / `different_speaker_detected` / `unable_to_determine` / `voice_id_unavailable`) |
| `GET` | `/api/audit/events` | `require_owner_auth` | Lists append-only hash-chained `audit_events` + latest checkpoint (`?module=`, `?limit=50`) |
| `POST` | `/api/audit/checkpoints` | `require_owner` + step-up | Creates HMAC-SHA256 signed checkpoint over chain head |
| `GET` | `/api/audit/verify` | `require_owner_auth` | Verifies full SHA-256 chain links & checkpoint HMAC signature |
| `GET` | `/api/audit/notifications` | `require_owner_auth` | Lists owner security/correction notifications |
| `POST` | `/api/audit/notifications/{notification_id}/read` | `require_owner` | Marks alert as read |
