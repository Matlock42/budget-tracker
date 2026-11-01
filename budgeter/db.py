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


# v2 (milestone 2): suggestions on transactions; richer rules.
#   transactions.category_id is only ever a *confirmed* category (NULL = Unreviewed).
#   A pending guess (always-review rule, mid-confidence fuzzy match) lives in suggested_category_id.
SCHEMA_V2 = """
ALTER TABLE transactions ADD COLUMN suggested_category_id INTEGER REFERENCES categories(id);
ALTER TABLE transactions ADD COLUMN suggestion_note TEXT;
ALTER TABLE rules ADD COLUMN match_field TEXT NOT NULL DEFAULT 'merchant_key'
  CHECK (match_field IN ('merchant_key','description'));
ALTER TABLE rules ADD COLUMN source TEXT NOT NULL DEFAULT 'manual';   -- manual | review | bootstrap | import
ALTER TABLE rules ADD COLUMN note TEXT;
CREATE INDEX idx_txn_suggested ON transactions(suggested_category_id);
"""

def _migrate_v3(conn: sqlite3.Connection) -> None:
    """Hold rules (milestone 2.1): a rule may have NO category when it exists to force manual review.
    SQLite can't relax NOT NULL in place, so rebuild the table (the documented 12-step procedure)."""
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript("""
    BEGIN;
    CREATE TABLE rules_new (
      id            INTEGER PRIMARY KEY,
      pattern       TEXT NOT NULL,
      match_type    TEXT NOT NULL DEFAULT 'contains' CHECK (match_type IN ('contains','regex')),
      category_id   INTEGER REFERENCES categories(id),            -- NULL = hold for manual review
      min_cents     INTEGER,
      max_cents     INTEGER,
      account_id    INTEGER REFERENCES accounts(id),
      mcc           TEXT,
      priority      INTEGER NOT NULL DEFAULT 100,
      always_review INTEGER NOT NULL DEFAULT 0,
      enabled       INTEGER NOT NULL DEFAULT 1,
      created_at    TEXT NOT NULL DEFAULT (datetime('now')),
      match_field   TEXT NOT NULL DEFAULT 'merchant_key' CHECK (match_field IN ('merchant_key','description')),
      source        TEXT NOT NULL DEFAULT 'manual',
      note          TEXT,
      CHECK (category_id IS NOT NULL OR always_review = 1)
    );
    INSERT INTO rules_new (id, pattern, match_type, category_id, min_cents, max_cents, account_id, mcc, priority,
                           always_review, enabled, created_at, match_field, source, note)
      SELECT id, pattern, match_type, category_id, min_cents, max_cents, account_id, mcc, priority,
             always_review, enabled, created_at, match_field, source, note FROM rules;
    DROP TABLE rules;
    ALTER TABLE rules_new RENAME TO rules;
    COMMIT;
    """)
    conn.execute("PRAGMA foreign_keys = ON")
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"foreign key check failed after migration: {bad}")


def _migrate_v4(conn: sqlite3.Connection) -> None:
    """FSA support: a 'reimbursement' category type (money that returns your own pre-tax dollars, neither
    income nor spending) and the plan years used to track a use-or-lose election."""
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript("""
    BEGIN;
    CREATE TABLE categories_new (
      id         INTEGER PRIMARY KEY,
      name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
      type       TEXT NOT NULL CHECK (type IN ('spending','income','transfer','reimbursement')),
      sort_order INTEGER NOT NULL DEFAULT 0,
      archived   INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO categories_new (id, name, type, sort_order, archived)
      SELECT id, name, type, sort_order, archived FROM categories;
    DROP TABLE categories;
    ALTER TABLE categories_new RENAME TO categories;
    CREATE TABLE fsa_plans (
      id            INTEGER PRIMARY KEY,
      name          TEXT NOT NULL UNIQUE COLLATE NOCASE,
      start_date    TEXT NOT NULL,
      end_date      TEXT NOT NULL,
      election_cents INTEGER NOT NULL CHECK (election_cents > 0),
      CHECK (end_date >= start_date)
    );
    COMMIT;
    """)
    conn.execute("PRAGMA foreign_keys = ON")
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"foreign key check failed after migration: {bad}")


def _migrate_v5(conn: sqlite3.Connection) -> None:
    """Decision reversed: FSA reimbursements are plain income (kept as their own category so they stay
    separate from salary). Fold any 'reimbursement' categories into 'income' and drop the type."""
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript("""
    BEGIN;
    CREATE TABLE categories_new (
      id         INTEGER PRIMARY KEY,
      name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
      type       TEXT NOT NULL CHECK (type IN ('spending','income','transfer')),
      sort_order INTEGER NOT NULL DEFAULT 0,
      archived   INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO categories_new (id, name, type, sort_order, archived)
      SELECT id, name, CASE WHEN type = 'reimbursement' THEN 'income' ELSE type END, sort_order, archived
      FROM categories;
    DROP TABLE categories;
    ALTER TABLE categories_new RENAME TO categories;
    COMMIT;
    """)
    conn.execute("PRAGMA foreign_keys = ON")
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"foreign key check failed after migration: {bad}")


SCHEMA_V6 = """
-- Your bank labels some rows itself (credit card exports). This maps those labels onto YOUR categories.
-- It only ever produces SUGGESTIONS in the review queue; nothing is applied without you.
CREATE TABLE bank_category_map (
  bank_category TEXT PRIMARY KEY COLLATE NOCASE,
  category_id   INTEGER NOT NULL REFERENCES categories(id)
);
"""

MIGRATIONS = {1: SCHEMA_V1, 2: SCHEMA_V2, 3: _migrate_v3, 4: _migrate_v4, 5: _migrate_v5, 6: SCHEMA_V6}
LATEST = max(MIGRATIONS)


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > LATEST:
        raise RuntimeError(f"database schema v{version} is newer than this code understands")
    for v in range(version + 1, LATEST + 1):
        step = MIGRATIONS[v]
        conn.executescript(step) if isinstance(step, str) else step(conn)
        conn.execute(f"PRAGMA user_version = {v}")
        conn.commit()
    return conn
