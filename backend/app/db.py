"""SQLite connection management, multi-shop schema initialization, and migrations."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.config import get_db_path

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS shops (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
  created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id             INTEGER PRIMARY KEY,
  shop_id        INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  username       TEXT NOT NULL UNIQUE CHECK (length(username) BETWEEN 3 AND 60),
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'staff', 'readonly')) DEFAULT 'owner',
  is_active      INTEGER NOT NULL DEFAULT 1,
  created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_shop ON users(shop_id);

CREATE TABLE IF NOT EXISTS sessions (
  id_hash           TEXT PRIMARY KEY,
  user_id           INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  shop_id           INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  csrf_token        TEXT NOT NULL,
  step_up_verified_at TEXT,
  step_up_method    TEXT,
  created_at        TEXT NOT NULL,
  expires_at        TEXT NOT NULL,
  last_seen_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user    ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS shop_security_settings (
  shop_id               INTEGER PRIMARY KEY REFERENCES shops(id) ON DELETE CASCADE,
  owner_lock_enabled    INTEGER NOT NULL DEFAULT 1,
  owner_pin_hash        TEXT,
  require_staff_approval INTEGER NOT NULL DEFAULT 0,
  voice_id_enabled      INTEGER NOT NULL DEFAULT 0,
  step_up_ttl_seconds   INTEGER NOT NULL DEFAULT 300 CHECK (step_up_ttl_seconds BETWEEN 60 AND 3600),
  updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS owner_passkeys (
  id            INTEGER PRIMARY KEY,
  shop_id       INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  credential_id TEXT NOT NULL UNIQUE,
  public_key_pem TEXT NOT NULL,
  sign_count    INTEGER NOT NULL DEFAULT 0,
  label         TEXT NOT NULL DEFAULT 'Owner Device',
  created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_passkeys_shop_user ON owner_passkeys(shop_id, user_id);

CREATE TABLE IF NOT EXISTS webauthn_challenges (
  id          INTEGER PRIMARY KEY,
  shop_id     INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  purpose     TEXT NOT NULL CHECK (purpose IN ('register', 'authenticate')),
  challenge   TEXT NOT NULL,
  expires_at  TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webauthn_chal_user ON webauthn_challenges(shop_id, user_id, purpose);

CREATE TABLE IF NOT EXISTS voice_profiles (
  id                    INTEGER PRIMARY KEY,
  shop_id               INTEGER NOT NULL UNIQUE REFERENCES shops(id) ON DELETE CASCADE,
  user_id               INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  encrypted_template    TEXT NOT NULL,
  nonce                 TEXT NOT NULL,
  feature_dim           INTEGER NOT NULL CHECK (feature_dim = 24),
  enrolled_sample_count INTEGER NOT NULL CHECK (enrolled_sample_count BETWEEN 3 AND 5),
  consent_version       TEXT NOT NULL,
  consent_granted_at    TEXT NOT NULL,
  enrolled_at           TEXT NOT NULL,
  updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
  id                  INTEGER PRIMARY KEY,
  shop_id             INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  seq                 INTEGER NOT NULL,
  actor_user_id       INTEGER REFERENCES users(id),
  actor_username      TEXT NOT NULL DEFAULT '',
  actor_role          TEXT NOT NULL DEFAULT 'owner',
  action_type         TEXT NOT NULL,
  module              TEXT NOT NULL,
  record_id           TEXT,
  previous_value_json TEXT,
  new_value_json      TEXT,
  reason              TEXT,
  source              TEXT NOT NULL DEFAULT 'manual',
  auth_context_json   TEXT,
  client_request_id   TEXT,
  created_at          TEXT NOT NULL,
  prev_hash           TEXT NOT NULL,
  event_hash          TEXT NOT NULL,
  UNIQUE (shop_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_audit_shop_seq ON audit_events(shop_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_audit_shop_mod ON audit_events(shop_id, module, id DESC);

CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
  SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
  SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TABLE IF NOT EXISTS audit_checkpoints (
  id                 INTEGER PRIMARY KEY,
  shop_id            INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  through_seq        INTEGER NOT NULL,
  head_hash          TEXT NOT NULL,
  signature          TEXT NOT NULL,
  created_by_user_id INTEGER REFERENCES users(id),
  created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_ckpt_shop ON audit_checkpoints(shop_id, id DESC);

CREATE TABLE IF NOT EXISTS security_notifications (
  id             INTEGER PRIMARY KEY,
  shop_id        INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  category       TEXT NOT NULL,
  title_key      TEXT NOT NULL,
  params_json    TEXT NOT NULL DEFAULT '{}',
  actor_username TEXT NOT NULL DEFAULT '',
  is_read        INTEGER NOT NULL DEFAULT 0,
  created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sec_notif_shop ON security_notifications(shop_id, is_read, id DESC);

CREATE TABLE IF NOT EXISTS customers (
  id            INTEGER PRIMARY KEY,
  shop_id       INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  display_name  TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60),
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_aliases (
  id            INTEGER PRIMARY KEY,
  customer_id   INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  alias         TEXT NOT NULL,
  phonetic_key  TEXT NOT NULL,
  UNIQUE (customer_id, alias)
);
CREATE INDEX IF NOT EXISTS idx_alias_key ON customer_aliases(phonetic_key);

CREATE TABLE IF NOT EXISTS entries (
  id                INTEGER PRIMARY KEY,
  shop_id           INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  customer_id       INTEGER NOT NULL REFERENCES customers(id),
  type              TEXT NOT NULL CHECK (type IN ('credit','payment')),
  amount            INTEGER NOT NULL CHECK (amount BETWEEN 1 AND 10000000),
  language          TEXT NOT NULL,
  spoken_text       TEXT,
  client_request_id TEXT,
  created_at        TEXT NOT NULL,
  voided_at         TEXT,
  UNIQUE (shop_id, client_request_id)
);
CREATE INDEX IF NOT EXISTS idx_entries_customer ON entries(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_entries_created  ON entries(created_at);

CREATE TABLE IF NOT EXISTS suppliers (
  id            INTEGER PRIMARY KEY,
  shop_id       INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  display_name  TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 80),
  phonetic_key  TEXT NOT NULL DEFAULT '',
  phone         TEXT,
  created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_suppliers_key ON suppliers(phonetic_key);

CREATE TABLE IF NOT EXISTS deliveries (
  id                  INTEGER PRIMARY KEY,
  shop_id             INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  supplier_id         INTEGER REFERENCES suppliers(id),
  supplier_name       TEXT NOT NULL CHECK (length(supplier_name) BETWEEN 1 AND 80),
  delivery_reference  TEXT,
  delivery_date       TEXT NOT NULL,
  status              TEXT NOT NULL CHECK (status IN ('verified_ok', 'discrepancy_recorded', 'resolved')) DEFAULT 'verified_ok',
  notes               TEXT,
  original_transcript TEXT,
  client_request_id   TEXT,
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL,
  UNIQUE (shop_id, client_request_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_supplier ON deliveries(supplier_id, delivery_date);
CREATE INDEX IF NOT EXISTS idx_deliveries_date     ON deliveries(delivery_date);

CREATE TABLE IF NOT EXISTS delivery_items (
  id                INTEGER PRIMARY KEY,
  delivery_id       INTEGER NOT NULL REFERENCES deliveries(id) ON DELETE CASCADE,
  product_name      TEXT NOT NULL CHECK (length(product_name) BETWEEN 1 AND 100),
  expected_quantity REAL NOT NULL CHECK (expected_quantity >= 0),
  received_quantity REAL NOT NULL CHECK (received_quantity >= 0),
  damaged_quantity  REAL NOT NULL DEFAULT 0 CHECK (damaged_quantity >= 0),
  missing_quantity  REAL NOT NULL DEFAULT 0 CHECK (missing_quantity >= 0),
  excess_quantity   REAL NOT NULL DEFAULT 0 CHECK (excess_quantity >= 0),
  unit              TEXT,
  discrepancy_notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_delivery_items_delivery ON delivery_items(delivery_id);

CREATE TABLE IF NOT EXISTS commitments (
  id                      INTEGER PRIMARY KEY,
  shop_id                 INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  party_kind              TEXT NOT NULL CHECK (party_kind IN ('supplier', 'customer', 'other')) DEFAULT 'supplier',
  supplier_id             INTEGER REFERENCES suppliers(id),
  customer_id             INTEGER REFERENCES customers(id),
  party_name              TEXT NOT NULL CHECK (length(party_name) BETWEEN 1 AND 80),
  party_phonetic_key      TEXT NOT NULL DEFAULT '',
  commitment_type         TEXT NOT NULL CHECK (commitment_type IN (
    'product_delivery', 'damaged_replacement', 'missing_replacement',
    'monetary_adjustment', 'refund', 'outstanding_payment',
    'customer_repayment', 'product_return', 'other'
  )),
  description             TEXT NOT NULL,
  item_name               TEXT,
  quantity                REAL CHECK (quantity IS NULL OR quantity > 0),
  unit                    TEXT,
  amount                  INTEGER CHECK (amount IS NULL OR amount > 0),
  fulfilled_quantity      REAL NOT NULL DEFAULT 0 CHECK (fulfilled_quantity >= 0),
  fulfilled_amount        INTEGER NOT NULL DEFAULT 0 CHECK (fulfilled_amount >= 0),
  due_date                TEXT,
  due_condition           TEXT,
  status                  TEXT NOT NULL CHECK (status IN (
    'pending', 'partially_fulfilled', 'fulfilled', 'overdue', 'cancelled', 'disputed'
  )) DEFAULT 'pending',
  source_delivery_id      INTEGER REFERENCES deliveries(id),
  source_delivery_item_id INTEGER REFERENCES delivery_items(id),
  original_transcript     TEXT,
  client_request_id       TEXT,
  created_at              TEXT NOT NULL,
  updated_at              TEXT NOT NULL,
  UNIQUE (shop_id, client_request_id)
);
CREATE INDEX IF NOT EXISTS idx_commitments_status ON commitments(status);
CREATE INDEX IF NOT EXISTS idx_commitments_party  ON commitments(party_phonetic_key);
CREATE INDEX IF NOT EXISTS idx_commitments_due    ON commitments(due_date);

CREATE TABLE IF NOT EXISTS commitment_events (
  id              INTEGER PRIMARY KEY,
  commitment_id   INTEGER NOT NULL REFERENCES commitments(id) ON DELETE CASCADE,
  event_type      TEXT NOT NULL CHECK (event_type IN (
    'created', 'partial_fulfilment', 'fulfilled', 'status_change', 'edited'
  )),
  delta_quantity  REAL,
  delta_amount    INTEGER,
  previous_status TEXT,
  new_status      TEXT NOT NULL,
  note            TEXT,
  transcript      TEXT,
  client_request_id TEXT,
  created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_commitment_events_cid ON commitment_events(commitment_id, created_at);

CREATE TABLE IF NOT EXISTS shop_vocabulary (
  id         INTEGER PRIMARY KEY,
  shop_id    INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
  term       TEXT NOT NULL CHECK (length(term) BETWEEN 1 AND 80),
  category   TEXT NOT NULL CHECK (category IN ('product', 'brand', 'supplier', 'unit', 'accounting')) DEFAULT 'product',
  language   TEXT NOT NULL DEFAULT 'en-IN',
  created_at TEXT NOT NULL,
  UNIQUE (shop_id, term)
);
CREATE INDEX IF NOT EXISTS idx_shop_vocab_shop ON shop_vocabulary(shop_id);

CREATE TABLE IF NOT EXISTS missed_demand_events (
  id                  INTEGER PRIMARY KEY,
  shop_id             INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  product_name        TEXT NOT NULL CHECK (length(product_name) BETWEEN 1 AND 100),
  product_key         TEXT NOT NULL,
  customer_count      INTEGER CHECK (customer_count IS NULL OR customer_count >= 1),
  requested_quantity  REAL CHECK (requested_quantity IS NULL OR requested_quantity > 0),
  unit                TEXT,
  reason              TEXT NOT NULL CHECK (reason IN (
    'out_of_stock', 'not_stocked', 'brand_unavailable',
    'quantity_unavailable', 'supplier_unavailable', 'price_rejection', 'other'
  )) DEFAULT 'out_of_stock',
  notes               TEXT,
  original_transcript TEXT,
  client_request_id   TEXT,
  occurred_at         TEXT NOT NULL,
  created_at          TEXT NOT NULL,
  UNIQUE (shop_id, client_request_id)
);
CREATE INDEX IF NOT EXISTS idx_missed_demand_key      ON missed_demand_events(product_key, occurred_at);
CREATE INDEX IF NOT EXISTS idx_missed_demand_occurred ON missed_demand_events(occurred_at);

CREATE TABLE IF NOT EXISTS inventory_items (
  id                  INTEGER PRIMARY KEY,
  shop_id             INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  product_name        TEXT NOT NULL CHECK (length(product_name) BETWEEN 1 AND 100),
  brand               TEXT CHECK (brand IS NULL OR length(brand) <= 80),
  variant             TEXT CHECK (variant IS NULL OR length(variant) <= 80),
  package_size        TEXT CHECK (package_size IS NULL OR length(package_size) <= 60),
  base_unit           TEXT NOT NULL DEFAULT 'piece' CHECK (length(base_unit) BETWEEN 1 AND 30),
  purchase_unit       TEXT CHECK (purchase_unit IS NULL OR length(purchase_unit) <= 30),
  conversion_factor   REAL CHECK (conversion_factor IS NULL OR conversion_factor > 0),
  low_stock_threshold REAL CHECK (low_stock_threshold IS NULL OR low_stock_threshold >= 0),
  aliases_json        TEXT NOT NULL DEFAULT '[]',
  search_key          TEXT NOT NULL,
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inv_items_shop_key ON inventory_items(shop_id, search_key);

CREATE TABLE IF NOT EXISTS stock_balances (
  item_id             INTEGER PRIMARY KEY REFERENCES inventory_items(id) ON DELETE CASCADE,
  shop_id             INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  current_quantity    REAL NOT NULL DEFAULT 0 CHECK (current_quantity >= 0),
  unit                TEXT NOT NULL CHECK (length(unit) BETWEEN 1 AND 30),
  updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inv_bal_shop ON stock_balances(shop_id);

CREATE TABLE IF NOT EXISTS stock_movements (
  id                      INTEGER PRIMARY KEY,
  shop_id                 INTEGER NOT NULL DEFAULT 1 REFERENCES shops(id) ON DELETE CASCADE,
  item_id                 INTEGER NOT NULL REFERENCES inventory_items(id) ON DELETE CASCADE,
  movement_type           TEXT NOT NULL CHECK (movement_type IN (
    'initial_stock', 'stock_received', 'stock_sold',
    'damaged_goods', 'missing_goods', 'adjustment', 'correction'
  )),
  quantity_delta          REAL NOT NULL,
  reported_quantity       REAL NOT NULL CHECK (reported_quantity >= 0),
  reported_unit           TEXT NOT NULL CHECK (length(reported_unit) BETWEEN 1 AND 30),
  base_unit               TEXT NOT NULL CHECK (length(base_unit) BETWEEN 1 AND 30),
  conversion_applied      REAL NOT NULL DEFAULT 1.0 CHECK (conversion_applied > 0),
  source                  TEXT NOT NULL CHECK (source IN ('voice', 'typed', 'delivery', 'adjustment', 'system')) DEFAULT 'voice',
  confirmation_status     TEXT NOT NULL CHECK (confirmation_status IN ('confirmed', 'pending', 'cancelled')) DEFAULT 'confirmed',
  source_delivery_id      INTEGER REFERENCES deliveries(id),
  source_delivery_item_id INTEGER REFERENCES delivery_items(id),
  note                    TEXT,
  original_transcript     TEXT,
  client_request_id       TEXT,
  created_at              TEXT NOT NULL,
  UNIQUE (shop_id, client_request_id)
);
CREATE INDEX IF NOT EXISTS idx_inv_mov_shop_item ON stock_movements(shop_id, item_id, created_at DESC);
"""

_SHOP_SCOPED_TABLES = (
    "customers",
    "entries",
    "suppliers",
    "deliveries",
    "commitments",
    "missed_demand_events",
    "inventory_items",
    "stock_balances",
    "stock_movements",
)


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    resolved = db_path or get_db_path()
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def get_db(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection that commits on success and closes on exit."""
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate_shop_columns(conn: sqlite3.Connection) -> None:
    """Idempotently add shop_id column and indexes for pre-auth legacy databases."""
    now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for table in _SHOP_SCOPED_TABLES:
        cols = {
            str(r["name"])
            for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if "shop_id" not in cols:
            conn.execute(
                "INSERT OR IGNORE INTO shops (id, name, created_at) VALUES (1, 'Default Shop', ?)",
                (now_str,),
            )
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN shop_id INTEGER NOT NULL DEFAULT 1"
            )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{table}_shop_id ON {table}(shop_id)"
        )


def _ensure_column(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    ddl_fragment: str,
) -> None:
    cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_fragment}")


def _migrate_security_schema(conn: sqlite3.Connection) -> None:
    """Idempotently migrate existing DBs to support staff/readonly roles, attribution, and audit."""
    user_tbl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'"
    ).fetchone()
    if user_tbl and "'staff'" not in str(user_tbl["sql"]):
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.execute(
            """
            CREATE TABLE users_new (
              id             INTEGER PRIMARY KEY,
              shop_id        INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
              username       TEXT NOT NULL UNIQUE CHECK (length(username) BETWEEN 3 AND 60),
              password_hash  TEXT NOT NULL,
              role           TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'staff', 'readonly')) DEFAULT 'owner',
              is_active      INTEGER NOT NULL DEFAULT 1,
              created_at     TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO users_new (id, shop_id, username, password_hash, role, is_active, created_at)
            SELECT id, shop_id, username, password_hash, role, is_active, created_at FROM users
            """
        )
        conn.execute("DROP TABLE users")
        conn.execute("ALTER TABLE users_new RENAME TO users")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_shop ON users(shop_id)")
        conn.execute("PRAGMA foreign_keys = ON;")

    _ensure_column(conn, "sessions", "step_up_verified_at", "TEXT")
    _ensure_column(conn, "sessions", "step_up_method", "TEXT")

    for table in ("entries", "commitments", "deliveries", "missed_demand_events"):
        _ensure_column(conn, table, "created_by_user_id", "INTEGER")
        _ensure_column(conn, table, "source", "TEXT NOT NULL DEFAULT 'manual'")
        _ensure_column(conn, table, "approval_status", "TEXT NOT NULL DEFAULT 'confirmed'")
        _ensure_column(conn, table, "approved_by_user_id", "INTEGER")
        _ensure_column(conn, table, "approved_at", "TEXT")
        _ensure_column(
            conn,
            table,
            "voice_attribution",
            "TEXT NOT NULL DEFAULT 'voice_id_unavailable'",
        )

    _ensure_column(conn, "entries", "item_note", "TEXT")
    _ensure_column(conn, "entries", "corrected_from_entry_id", "INTEGER")
    _ensure_column(conn, "entries", "correction_reason", "TEXT")
    _ensure_column(conn, "commitment_events", "client_request_id", "TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_commitment_events_cid_req "
        "ON commitment_events(commitment_id, client_request_id) "
        "WHERE client_request_id IS NOT NULL"
    )


def init_db(db_path: str | None = None) -> None:
    """Create tables, apply shop_id migrations, and restrict DB file permissions."""
    resolved = db_path or get_db_path()
    with get_db(resolved) as conn:
        conn.executescript(SCHEMA_SQL)
        _migrate_shop_columns(conn)
        _migrate_security_schema(conn)
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")

    if resolved != ":memory:" and os.name != "nt":
        db_file = Path(resolved)
        if db_file.exists():
            os.chmod(db_file, 0o600)
