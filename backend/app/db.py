"""SQLite connection management and schema initialization for Voice Khata."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.config import get_db_path

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
  id            INTEGER PRIMARY KEY,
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
  customer_id       INTEGER NOT NULL REFERENCES customers(id),
  type              TEXT NOT NULL CHECK (type IN ('credit','payment')),
  amount            INTEGER NOT NULL CHECK (amount BETWEEN 1 AND 10000000),
  language          TEXT NOT NULL,
  spoken_text       TEXT,
  client_request_id TEXT UNIQUE,
  created_at        TEXT NOT NULL,
  voided_at         TEXT
);
CREATE INDEX IF NOT EXISTS idx_entries_customer ON entries(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_entries_created  ON entries(created_at);
"""


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    resolved = db_path or get_db_path()
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved)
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


def init_db(db_path: str | None = None) -> None:
    """Create tables and indexes if they do not exist."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
