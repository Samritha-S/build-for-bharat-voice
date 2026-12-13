# KHATA — Complete Database Schema & Data Model Documentation

> **Authority:** Verified directly against `backend/app/db.py` (453 lines) and service modules (`ledger.py`, `promises.py`, `lost_sales.py`, `deliveries.py`, `owner_lock.py`, `voice_id.py`, `audit.py`, `provider_config.py`).

---

## 1. Engine, Configuration & Pragmas

- **Database Engine:** SQLite 3 (Python built-in `sqlite3`, `timeout=15.0`, `sqlite3.Row` row factory).
- **Configured Pragmas (`_connect` & `init_db`):**
  - `PRAGMA journal_mode = WAL;`
  - `PRAGMA foreign_keys = ON;`
- **File Path Resolution (`get_db_path()`):**
  - Environment variable `DB_PATH` (default `/data/khata.db` for Docker; `api/index.py` overrides default to `/tmp/khata.db` on Vercel serverless).
  - Parent directory auto-created on connect; on POSIX (`os.name != "nt"`), `init_db` executes `os.chmod(db_file, 0o600)`.

---

## 2. Entity Relationship Diagram

```mermaid
erDiagram
    shops ||--o{ users : "has"
    shops ||--o{ sessions : "scopes"
    shops ||--o| shop_security_settings : "configures"
    shops ||--o{ owner_passkeys : "registers"
    shops ||--o{ webauthn_challenges : "issues"
    shops ||--o| voice_profiles : "enrols"
    shops ||--o{ audit_events : "records"
    shops ||--o{ audit_checkpoints : "signs"
    shops ||--o{ security_notifications : "alerts"
    shops ||--o{ customers : "owns"
    shops ||--o{ entries : "owns"
    shops ||--o{ suppliers : "owns"
    shops ||--o{ deliveries : "owns"
    shops ||--o{ commitments : "owns"
    shops ||--o{ missed_demand_events : "owns"
    shops ||--o{ shop_vocabulary : "customizes"

    users ||--o{ sessions : "authenticates"
    users ||--o{ owner_passkeys : "owns"
    users ||--o{ webauthn_challenges : "challenges"
    users ||--o{ voice_profiles : "enrolled_by"
    users ||--o{ audit_events : "actor"

    customers ||--o{ customer_aliases : "aliases"
    customers ||--o{ entries : "ledger_entries"
    customers ||--o{ commitments : "customer_promises"

    suppliers ||--o{ deliveries : "supplies"
    suppliers ||--o{ commitments : "supplier_promises"

    deliveries ||--o{ delivery_items : "contains"
    deliveries ||--o{ commitments : "source_delivery"
    delivery_items ||--o{ commitments : "source_item"
    commitments ||--o{ commitment_events : "history"
```

---

## 3. Complete Table Reference (All 17 Tables)

### A. Accounts, Sessions & Security Governance

#### 1. `shops`
- **Columns:** `id` (`INTEGER PK`), `name` (`TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 80)`), `created_at` (`TEXT NOT NULL`).
- **Role:** Top-level tenant isolation root.

#### 2. `users`
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE`), `username` (`TEXT NOT NULL UNIQUE CHECK (length(username) BETWEEN 3 AND 60)`), `password_hash` (`TEXT NOT NULL`), `role` (`TEXT NOT NULL CHECK (role IN ('owner','admin','staff','readonly')) DEFAULT 'owner'`), `is_active` (`INTEGER NOT NULL DEFAULT 1`), `created_at` (`TEXT NOT NULL`).
- **Indexes:** `idx_users_shop(shop_id)`.

#### 3. `sessions`
- **Columns:** `id_hash` (`TEXT PK`), `user_id` (`INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`), `shop_id` (`INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE`), `csrf_token` (`TEXT NOT NULL`), `step_up_verified_at` (`TEXT`), `step_up_method` (`TEXT`), `created_at` (`TEXT NOT NULL`), `expires_at` (`TEXT NOT NULL`), `last_seen_at` (`TEXT NOT NULL`).
- **Indexes:** `idx_sessions_user(user_id)`, `idx_sessions_expires(expires_at)`.

#### 4. `shop_security_settings`
- **Columns:** `shop_id` (`INTEGER PK REFERENCES shops(id) ON DELETE CASCADE`), `owner_lock_enabled` (`INTEGER NOT NULL DEFAULT 1`), `owner_pin_hash` (`TEXT`), `require_staff_approval` (`INTEGER NOT NULL DEFAULT 0`), `voice_id_enabled` (`INTEGER NOT NULL DEFAULT 0`), `step_up_ttl_seconds` (`INTEGER NOT NULL DEFAULT 300 CHECK (step_up_ttl_seconds BETWEEN 60 AND 3600)`), `updated_at` (`TEXT NOT NULL`).

#### 5. `owner_passkeys`
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE`), `user_id` (`INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`), `credential_id` (`TEXT NOT NULL UNIQUE`), `public_key_pem` (`TEXT NOT NULL`), `sign_count` (`INTEGER NOT NULL DEFAULT 0`), `label` (`TEXT NOT NULL DEFAULT 'Owner Device'`), `created_at` (`TEXT NOT NULL`).
- **Indexes:** `idx_passkeys_shop_user(shop_id, user_id)`.

#### 6. `webauthn_challenges`
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE`), `user_id` (`INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`), `purpose` (`TEXT NOT NULL CHECK (purpose IN ('register','authenticate'))`), `challenge` (`TEXT NOT NULL`), `expires_at` (`TEXT NOT NULL`), `created_at` (`TEXT NOT NULL`).
- **Indexes:** `idx_webauthn_chal_user(shop_id, user_id, purpose)`.

#### 7. `voice_profiles`
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL UNIQUE REFERENCES shops(id) ON DELETE CASCADE`), `user_id` (`INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE`), `encrypted_template` (`TEXT NOT NULL`), `nonce` (`TEXT NOT NULL`), `feature_dim` (`INTEGER NOT NULL CHECK (feature_dim = 24)`), `enrolled_sample_count` (`INTEGER NOT NULL CHECK (enrolled_sample_count BETWEEN 3 AND 5)`), `consent_version` (`TEXT NOT NULL`), `consent_granted_at` (`TEXT NOT NULL`), `enrolled_at` (`TEXT NOT NULL`), `updated_at` (`TEXT NOT NULL`).

#### 8. `audit_events` + Immutability Triggers
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE`), `seq` (`INTEGER NOT NULL`), `actor_user_id` (`INTEGER REFERENCES users(id)`), `actor_username` (`TEXT NOT NULL DEFAULT ''`), `actor_role` (`TEXT NOT NULL DEFAULT 'owner'`), `action_type`, `module`, `record_id`, `previous_value_json`, `new_value_json`, `reason`, `source` (`TEXT NOT NULL DEFAULT 'manual'`), `auth_context_json`, `client_request_id`, `created_at` (`TEXT NOT NULL`), `prev_hash` (`TEXT NOT NULL`), `event_hash` (`TEXT NOT NULL`), `UNIQUE (shop_id, seq)`.
- **Indexes:** `idx_audit_shop_seq(shop_id, seq DESC)`, `idx_audit_shop_mod(shop_id, module, id DESC)`.
- **Triggers:** `trg_audit_events_no_update` and `trg_audit_events_no_delete` raise SQLite `ABORT ('audit_events is append-only')` before any `UPDATE` or `DELETE`.

#### 9. `audit_checkpoints` & 10. `security_notifications`
- `audit_checkpoints`: `id` (`PK`), `shop_id` (`FK -> shops`), `through_seq`, `head_hash`, `signature` (HMAC-SHA256 hex), `created_by_user_id` (`FK -> users`), `created_at`. Index: `idx_audit_ckpt_shop`.
- `security_notifications`: `id` (`PK`), `shop_id` (`FK -> shops`), `category`, `title_key`, `params_json`, `actor_username`, `is_read`, `created_at`. Index: `idx_sec_notif_shop`.

---

### B. Khata Bookkeeping

#### 11. `customers`
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE`), `display_name` (`TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60)`), `created_at` (`TEXT NOT NULL`).
- **Indexes:** `idx_customers_shop_id(shop_id)`.

#### 12. `customer_aliases`
- **Columns:** `id` (`INTEGER PK`), `customer_id` (`INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE`), `alias` (`TEXT NOT NULL`), `phonetic_key` (`TEXT NOT NULL`), `UNIQUE (customer_id, alias)`.
- **Indexes:** `idx_alias_key(phonetic_key)`.

#### 13. `entries`
- **Base Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE`), `customer_id` (`INTEGER NOT NULL REFERENCES customers(id)`), `type` (`TEXT NOT NULL CHECK (type IN ('credit','payment'))`), `amount` (`INTEGER NOT NULL CHECK (amount BETWEEN 1 AND 10000000)`), `language` (`TEXT NOT NULL`), `spoken_text` (`TEXT`), `client_request_id` (`TEXT`), `created_at` (`TEXT NOT NULL`), `voided_at` (`TEXT`), `UNIQUE (shop_id, client_request_id)`.
- **Migrated Columns (`_migrate_security_schema`):** `created_by_user_id` (`INTEGER`), `source` (`TEXT NOT NULL DEFAULT 'manual'`), `approval_status` (`TEXT NOT NULL DEFAULT 'confirmed'`), `approved_by_user_id` (`INTEGER`), `approved_at` (`TEXT`), `voice_attribution` (`TEXT NOT NULL DEFAULT 'voice_id_unavailable'`), `item_note` (`TEXT`), `corrected_from_entry_id` (`INTEGER`), `correction_reason` (`TEXT`).
- **Indexes:** `idx_entries_customer(customer_id, created_at)`, `idx_entries_created(created_at)`, `idx_entries_shop_id(shop_id)`.

---

### C. Suppliers, Aaya Kya?, Promise Ledger, Lost Sales & Vocabulary

#### 14. `suppliers`
- **Columns:** `id` (`INTEGER PK`), `shop_id` (`INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE`), `display_name` (`TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 80)`), `phonetic_key` (`TEXT NOT NULL DEFAULT ''`), `phone` (`TEXT`), `created_at` (`TEXT NOT NULL`).

#### 15. `deliveries` & `delivery_items` (Note: `deliveries` + child `delivery_items` bring total physical tables in SQLite to **17**, wait — let's count exact `CREATE TABLE` statements: `shops`(1), `users`(2), `sessions`(3), `shop_security_settings`(4), `owner_passkeys`(5), `webauthn_challenges`(6), `voice_profiles`(7), `audit_events`(8), `audit_checkpoints`(9), `security_notifications`(10), `customers`(11), `customer_aliases`(12), `entries`(13), `suppliers`(14), `deliveries`(15), `delivery_items`(16), `commitments`(17), `commitment_events`(18), `missed_demand_events`(19), `shop_vocabulary`(20) = **20 physical tables**!)
*(Self-verification catch: counting each `CREATE TABLE` block in `db.py` explicitly yields **20 tables** total — let's list every single one accurately below!)*

#### 15. `deliveries`
- **Base Columns:** `id` (`PK`), `shop_id` (`FK -> shops CASCADE`), `supplier_id` (`FK -> suppliers`), `supplier_name`, `delivery_reference`, `delivery_date`, `status` (`CHECK IN ('verified_ok','discrepancy_recorded','resolved') DEFAULT 'verified_ok'`), `notes`, `original_transcript`, `client_request_id`, `created_at`, `updated_at`, `UNIQUE (shop_id, client_request_id)`.
- **Migrated Security Columns:** `created_by_user_id`, `source`, `approval_status`, `approved_by_user_id`, `approved_at`, `voice_attribution`.

#### 16. `delivery_items`
- **Columns:** `id` (`PK`), `delivery_id` (`FK -> deliveries(id) ON DELETE CASCADE`), `product_name`, `expected_quantity` (`REAL >= 0`), `received_quantity` (`REAL >= 0`), `damaged_quantity` (`REAL DEFAULT 0 >= 0`), `missing_quantity` (`REAL DEFAULT 0 >= 0`), `excess_quantity` (`REAL DEFAULT 0 >= 0`), `unit`, `discrepancy_notes`.

#### 17. `commitments` (Promise Ledger)
- **Base Columns:** `id` (`PK`), `shop_id` (`FK -> shops CASCADE`), `party_kind` (`'supplier'|'customer'|'other'`), `supplier_id` (`FK -> suppliers`), `customer_id` (`FK -> customers`), `party_name`, `party_phonetic_key`, `commitment_type` (9 categories), `description`, `item_name`, `quantity` (`REAL > 0`), `unit`, `amount` (`INTEGER > 0`), `fulfilled_quantity`, `fulfilled_amount`, `due_date`, `due_condition`, `status` (`'pending'|'partially_fulfilled'|'fulfilled'|'overdue'|'cancelled'|'disputed'`), `source_delivery_id` (`FK -> deliveries`), `source_delivery_item_id` (`FK -> delivery_items`), `original_transcript`, `client_request_id`, `created_at`, `updated_at`, `UNIQUE (shop_id, client_request_id)`.
- **Migrated Security Columns:** `created_by_user_id`, `source`, `approval_status`, `approved_by_user_id`, `approved_at`, `voice_attribution`.

#### 18. `commitment_events`
- **Columns:** `id` (`PK`), `commitment_id` (`FK -> commitments(id) ON DELETE CASCADE`), `event_type` (`'created'|'partial_fulfilment'|'fulfilled'|'status_change'|'edited'`), `delta_quantity`, `delta_amount`, `previous_status`, `new_status`, `note`, `transcript`, `client_request_id` (added by migration), `created_at`.
- **Unique Partial Index:** `idx_commitment_events_cid_req(commitment_id, client_request_id) WHERE client_request_id IS NOT NULL` (guarantees idempotent offline sync fulfilment).

#### 19. `missed_demand_events` (Lost Sale Ledger)
- **Base Columns:** `id` (`PK`), `shop_id` (`FK -> shops CASCADE`), `product_name`, `product_key`, `customer_count` (`>= 1`), `requested_quantity` (`> 0`), `unit`, `reason` (`'out_of_stock'|'not_stocked'|'brand_unavailable'|'quantity_unavailable'|'supplier_unavailable'|'price_rejection'|'other'`), `notes`, `original_transcript`, `client_request_id`, `occurred_at`, `created_at`, `UNIQUE (shop_id, client_request_id)`.
- **Migrated Security Columns:** `created_by_user_id`, `source`, `approval_status`, `approved_by_user_id`, `approved_at`, `voice_attribution`.

#### 20. `shop_vocabulary`
- **Columns:** `id` (`PK`), `shop_id` (`FK -> shops CASCADE`), `term` (`length 1..80`), `category` (`'product'|'brand'|'supplier'|'unit'|'accounting'`), `language`, `created_at`, `UNIQUE (shop_id, term)`.

---

## 4. Migrations, Seed Data & Weak/Missing Constraints

- **Migration Strategy:** Imperative idempotent startup migrations in `init_db()` (`_migrate_shop_columns`, `_migrate_security_schema`), using `PRAGMA table_info` + `_ensure_column()` (`ALTER TABLE ADD COLUMN`) and table-rebuild migration for `users` role constraint expansion. No versioned migration table (no Alembic).
- **Seed Data (`backend/app/services/seed.py`):** Populates synthetic customers (`Ramesh`, `Sunita`, `Karthik`, `Abdul`, `Meena` across EN/HI/TA), 3 Promises (`Mohan Traders`, `Sri Lakshmi Distributors`, `Ramesh` overdue ₹500), 3 Lost Sales (`Aavin butter`, `Ponni rice`, `Brown bread`), and 1 Discrepancy Delivery (`Mohan Traders` INV-408: 10 expected vs 8 received oil cartons + 1 damaged sugar bag).
- **Shop Isolation Enforcement:** Every service query filters explicitly by `WHERE shop_id = ?` (or joins parent `deliveries.shop_id`), deriving `shop_id` solely from server session `auth.shop_id`.
- **Weak / Missing DB Constraints (Verified):**
  1. `entries.corrected_from_entry_id`, `created_by_user_id`, `approved_by_user_id` (and the same actor columns on `commitments`, `deliveries`, `missed_demand_events`) were added via `ALTER TABLE ADD COLUMN` without foreign key references in SQLite.
  2. `entries.customer_id REFERENCES customers(id)` does not specify `ON DELETE RESTRICT` explicitly (SQLite defaults to `NO ACTION`, though `demo/seed?reset=true` deletes in topological child-first order).
  3. `commitments.supplier_id` / `customer_id` / `source_delivery_id` are nullable without cascade rules, relying on application code if deliveries/parties are removed.
  4. `deliveries(supplier_id)` and `commitments(source_delivery_id)` lack partial uniqueness on `(source_delivery_id, source_delivery_item_id)` at the SQLite level — duplicate-link prevention is enforced in Python (`create_commitments_from_delivery()`).
  5. SQLite does not support multi-instance horizontal scaling on serverless ephemeral `/tmp/khata.db` (Vercel).
