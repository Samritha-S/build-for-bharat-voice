> [!NOTE]
> **Historical Document:** Archived technical architecture note from the earlier *Voice Katha* hackathon phase (predating the **Inventory** module, Sarvam Saaras v4 / Bulbul v4 Flash integration, 11-language architecture, and Owner Security / offline IndexedDB sync). For current architecture, API routes, and env vars, see [README.md](README.md).

# Voice Katha — Technical Architecture

---

## 1. System Overview

Voice Katha is a full-stack web application built with:
- **Frontend:** Vanilla ES modules (`frontend/public/js/`), strict CSP-compliant DOM construction (`document.createElement` + `textContent`, zero `innerHTML` or inline scripts), Web Speech API (`SpeechRecognition` / `speechSynthesis`), and a mobile-first *Bahi-Khata* CSS design system (`tokens.css`, `base.css`, `cover.css`, `slip.css`, `ledger.css`, `modules.css`).
- **Backend:** Python + FastAPI (`backend/app/main.py`) with Pydantic v2 validation (`schemas.py`), deterministic NLU (`backend/app/nlu/`), domain services (`backend/app/services/`), and SQLite persistence (`backend/app/db.py`).

---

## 2. Voice & NLU Pipeline: AI/NLU vs. Deterministic Code Boundary

Voice Katha strictly separates **language understanding** from **business logic and persistence**:

| Layer | Responsibility | Implementation |
|---|---|---|
| **1. Speech Capture** | Browser microphone capture (only on user tap/wake) + interim/final transcript + echo/noise gating | `frontend/public/js/speech.js` |
| **2. Intent & Entity Extraction (NLU)** | Classifies utterance into Khata, Promise, Lost Sale, Aaya Kya?, or Cross-Module Query; extracts candidate entities, quantities, units, and deadlines; flags missing/ambiguous fields | `backend/app/nlu/parser.py`, `backend/app/nlu/business_parser.py`, `backend/app/nlu/numbers.py`, `backend/app/nlu/names.py` |
| **3. Schema & Domain Validation** | Enforces bounds, allowed enums, and mandatory fields; never fabricates missing product/supplier names | `backend/app/schemas.py`, `backend/app/routes/voice.py` |
| **4. Confirmation Gate (Parchi)** | Displays extracted transcript + fields on an editable Parchi slip; requires explicit user confirmation before DB mutation | `frontend/public/js/state.js`, `frontend/public/js/ui/slip.js` |
| **5. Deterministic Business Logic** | Computes `missing = max(expected - received, 0)`, `excess = max(received - expected, 0)`, separates `damaged_quantity`, computes `remaining_quantity`, overdue status (`due_date < today IST`), and demand aggregations | `backend/app/services/deliveries.py`, `promises.py`, `lost_sales.py`, `ledger.py` |
| **6. Auditable Persistence** | Executes parameterized SQLite writes inside ACID transactions with `client_request_id` idempotency and event history | `backend/app/db.py`, `backend/app/services/*` |

**Crucial Integrity Guarantee:** An LLM or NLU parser never executes arbitrary SQL, never performs financial/inventory arithmetic, and never marks a commitment fulfilled or saves a delivery audit without user confirmation.

---

## 3. Database Schema & Cross-Module Relationships

Every business table is scoped by `shop_id REFERENCES shops(id) ON DELETE CASCADE`:

- **Auth & Tenancy:** `shops`, `users` (Argon2id hashes), `sessions` (SHA-256 hashed opaque tokens, `csrf_token`, `expires_at`).
- **Shared Entities:** `customers` + `customer_aliases` (cross-script phonetic matching across Latin/Devanagari/Tamil), `suppliers` (shared across Promise Ledger and Aaya Kya?).
- **Core Khata:** `entries` (`credit`/`payment`, `voided_at` soft-void, `UNIQUE(shop_id, client_request_id)`).
- **Promise Ledger:** `commitments` (`party_kind`, `supplier_id`, `customer_id`, `commitment_type`, `quantity`, `fulfilled_quantity`, `amount`, `fulfilled_amount`, `due_date`, `due_condition`, `status`, `source_delivery_id`, `source_delivery_item_id`, `original_transcript`) + `commitment_events` (immutable audit trail of `created`, `partial_fulfilment`, `fulfilled`, `status_change`).
- **Lost Sale Ledger:** `missed_demand_events` (`product_name`, `product_key`, separate `customer_count` and `requested_quantity`, `reason`, `occurred_at`, `original_transcript`). Aggregated dynamically without mutating inventory.
- **Aaya Kya?:** `deliveries` + `delivery_items` (`expected_quantity`, `received_quantity`, `damaged_quantity`, `missing_quantity`, `excess_quantity`).

### Cross-Module Memory Loop
1. `POST /api/deliveries` saves a confirmed audit with deterministic item discrepancies.
2. `POST /api/deliveries/{id}/commitments` idempotently creates linked `commitments` rows referencing `source_delivery_id` and `source_delivery_item_id` (`client_request_id = delivery-{id}-item-{item_id}-{missing|damaged}`).
3. Voice updates (`"Mohan delivered one carton today."`) match open commitments via `find_matching_open_commitments` (triggering clarification if >1 match), and `POST /api/promises/{id}/fulfil` updates `fulfilled_quantity` and appends a `commitment_events` record.
4. Unified queries (`GET /api/overview`, `QUERY_PROMISES`, `QUERY_ATTENTION`) read live database state across all modules.

---

## 4. Security, Isolation & Error Recovery

- **Authentication & Sessions:** Argon2id password hashing (`argon2-cffi`), opaque `HttpOnly` / `SameSite=Lax` (`__Host-vk_session` + `Secure` when HTTPS is enabled) cookies, session regeneration on login, and per-session `X-CSRF-Token` verified with `hmac.compare_digest`.
- **Multi-Shop Isolation:** Every `GET`/`POST`/`PATCH` route resolves `shop_id` strictly from the server-side `AuthContext` (`require_auth` / `require_csrf`) and filters all queries by `shop_id`.
- **Transport & API Hardening:** `TrustedHostMiddleware`, environment-specific `CORSMiddleware`, 64 KiB body limit (`413`), sliding-window rate limiting (`429`), strict CSP/HSTS/`Permissions-Policy`/`Cache-Control: no-store`, transcript-free INFO logging, and `client_request_id` idempotency against retries.

---

## 5. Testing Strategy

Automated `pytest` suite (`backend/tests/`) verifies:
- Unit & NLU tests (`test_parser.py`, `test_numbers.py`, `test_names.py`) across English, Hindi, and Tamil.
- Service & API integration tests (`test_ledger.py`, `test_api.py`, `test_business_pillars.py`, `test_hackathon_readiness.py`).
- Security & multi-shop IDOR tests (`test_security.py`) plus `scripts/check_secrets.py`.
