"""SQLite storage. The schema is versioned with PRAGMA user_version."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_V1 = """
CREATE TABLE categories (
  id         INTEGER PRIMARY KEY,
  name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
  type       TEXT NOT NULL CHECK (type IN ('spending','income','transfer')),
  sort_order INTEGER NOT NULL DEFAULT 0,
  archived   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE accounts (
  id     INTEGER PRIMARY KEY,
  name   TEXT NOT NULL UNIQUE COLLATE NOCASE,
  key    TEXT UNIQUE,              -- e.g. 'cc-statement:4785' (last 4 only, never the full number)
  kind   TEXT,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE import_log (
  id              INTEGER PRIMARY KEY,
  imported_at     TEXT NOT NULL DEFAULT (datetime('now')),
  file_name       TEXT NOT NULL,
  file_sha256     TEXT NOT NULL,
  profile         TEXT NOT NULL,
  profile_version INTEGER NOT NULL,
  rows_read       INTEGER NOT NULL,
  rows_added      INTEGER NOT NULL,
  rows_duplicate  INTEGER NOT NULL
);

-- Defined now so the schema is stable; populated in milestone 2.
CREATE TABLE rules (
  id            INTEGER PRIMARY KEY,
  pattern       TEXT NOT NULL,
  match_type    TEXT NOT NULL DEFAULT 'contains' CHECK (match_type IN ('contains','regex')),
  category_id   INTEGER NOT NULL REFERENCES categories(id),
  min_cents     INTEGER,
  max_cents     INTEGER,
  account_id    INTEGER REFERENCES accounts(id),
  mcc           TEXT,
  priority      INTEGER NOT NULL DEFAULT 100,
  always_review INTEGER NOT NULL DEFAULT 0,
  enabled       INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE transactions (
  id            INTEGER PRIMARY KEY,
  account_id    INTEGER NOT NULL REFERENCES accounts(id),
  import_id     INTEGER NOT NULL REFERENCES import_log(id),
  txn_date      TEXT NOT NULL,     -- when it happened (ISO)
  posted_date   TEXT,              -- when the bank processed it (ISO)
  description   TEXT NOT NULL,     -- raw, whitespace-collapsed; never modified
  merchant_key  TEXT NOT NULL,     -- normalized; recomputable
  amount_cents  INTEGER NOT NULL,  -- signed: money out is negative
  source_ref    TEXT,
  bank_category TEXT,
  mcc           TEXT,
  extras        TEXT NOT NULL DEFAULT '{}',   -- JSON of every unmapped column
  profile       TEXT NOT NULL,
  dedupe_key    TEXT NOT NULL UNIQUE,
  category_id   INTEGER REFERENCES categories(id),
  cat_method    TEXT CHECK (cat_method IN ('rule','fuzzy','manual')),
  rule_id       INTEGER REFERENCES rules(id),
  needs_review  INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_txn_date     ON transactions(txn_date);
CREATE INDEX idx_txn_category ON transactions(category_id);
CREATE INDEX idx_txn_merchant ON transactions(merchant_key);
CREATE INDEX idx_txn_review   ON transactions(needs_review);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        conn.executescript(SCHEMA_V1)
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    elif version > 1:
        raise RuntimeError(f"database schema v{version} is newer than this code understands")
    return conn
