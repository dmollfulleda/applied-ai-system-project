"""SQLite schema and connection helper (C6 Catalogue Store, C10 Audit Log).

Design rules enforced here, not just in application code:
  * The audit table is append-only (triggers abort UPDATE and DELETE).
  * A field never loses its source: region columns travel with the value, and
    a corrected value is a NEW row (the old one points to it via superseded_by).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    archive_id      TEXT PRIMARY KEY,
    source_holder   TEXT NOT NULL,
    collection      TEXT NOT NULL,
    accession_no    TEXT NOT NULL,
    rights_statement TEXT NOT NULL,
    rights_class    TEXT NOT NULL,
    sha256          TEXT NOT NULL UNIQUE,
    master_path     TEXT NOT NULL,
    orig_filename   TEXT NOT NULL,
    derivative_path TEXT,
    legibility      REAL,
    ppi             REAL,
    phash           TEXT,
    width           INTEGER,
    height          INTEGER,
    flags           TEXT NOT NULL DEFAULT '[]',
    state           TEXT NOT NULL,
    fail_reason     TEXT,
    locked          INTEGER NOT NULL DEFAULT 0,
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fields (
    field_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_id        TEXT NOT NULL REFERENCES items(archive_id),
    name              TEXT NOT NULL,
    value             TEXT,
    raw_value         TEXT,
    page INTEGER, x REAL, y REAL, w REAL, h REAL,
    confidence        REAL,
    status            TEXT NOT NULL CHECK (status IN
                        ('candidate','verified','corrected','rejected','needs-info')),
    origin            TEXT NOT NULL CHECK (origin IN ('ai','curator')),
    model_id          TEXT,
    prompt_version    TEXT,
    flags             TEXT NOT NULL DEFAULT '[]',
    transcribed       INTEGER NOT NULL DEFAULT 0,
    engineering_status TEXT NOT NULL DEFAULT 'not_assessed',
    superseded_by     INTEGER,
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fields_item ON fields(archive_id);
CREATE INDEX IF NOT EXISTS idx_fields_name_value ON fields(name, value);
CREATE INDEX IF NOT EXISTS idx_fields_status ON fields(status);

CREATE TABLE IF NOT EXISTS relations (
    rel_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    from_id    TEXT NOT NULL,
    to_id      TEXT NOT NULL,
    type       TEXT NOT NULL CHECK (type IN ('duplicate_of','supersedes','references','part_of')),
    status     TEXT NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate','verified','rejected')),
    reason     TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (from_id, to_id, type)
);

CREATE TABLE IF NOT EXISTS xrefs (
    xref_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_id TEXT NOT NULL REFERENCES items(archive_id),
    raw        TEXT NOT NULL,
    ref_no     TEXT NOT NULL,
    base_no    TEXT NOT NULL,
    page INTEGER, x REAL, y REAL, w REAL, h REAL,
    confidence REAL,
    status     TEXT NOT NULL DEFAULT 'candidate'
);
CREATE INDEX IF NOT EXISTS idx_xrefs_item ON xrefs(archive_id);

CREATE TABLE IF NOT EXISTS wanted (
    drawing_no TEXT PRIMARY KEY,
    owner      TEXT,
    status     TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','requested','received','not_found')),
    first_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    field_id   INTEGER NOT NULL,
    action     TEXT NOT NULL,
    old_value  TEXT,
    new_value  TEXT,
    reason     TEXT,
    actor      TEXT NOT NULL,
    ts         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalations (
    escalation_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    field_id           INTEGER NOT NULL,
    question           TEXT NOT NULL,
    raised_by          TEXT NOT NULL,
    engineer           TEXT,
    decision           TEXT,
    engineering_status TEXT NOT NULL DEFAULT 'pending_engineer',
    ts                 TEXT NOT NULL,
    decided_ts         TEXT
);

CREATE TABLE IF NOT EXISTS packages (
    package_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    class        TEXT NOT NULL,
    assembly     TEXT NOT NULL,
    state        TEXT NOT NULL CHECK (state IN ('draft','released','stale')),
    lines        TEXT NOT NULL,
    gaps         TEXT NOT NULL,
    finding_aid  TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    released_by  TEXT,
    released_at  TEXT
);

CREATE TABLE IF NOT EXISTS locomotives (
    loco_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    category    TEXT NOT NULL DEFAULT 'locomotive',
    railroad    TEXT NOT NULL,
    class_name  TEXT NOT NULL,
    number      TEXT NOT NULL,
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE (railroad, number)
);

CREATE TABLE IF NOT EXISTS loco_facts (
    fact_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    loco_id        INTEGER NOT NULL REFERENCES locomotives(loco_id),
    fact_type      TEXT NOT NULL,
    value          TEXT NOT NULL,
    source_url     TEXT,
    source_archive_id TEXT,
    source_note    TEXT,
    as_of          TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'candidate',
    sensitive      INTEGER NOT NULL DEFAULT 0,
    superseded_by  INTEGER,
    entered_by     TEXT NOT NULL,
    entered_at     TEXT NOT NULL,
    reviewed_by    TEXT,
    reviewed_at    TEXT,
    reason         TEXT,
    CHECK (source_url IS NOT NULL OR source_archive_id IS NOT NULL OR source_note IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS audit (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT NOT NULL,
    actor          TEXT NOT NULL,
    role           TEXT NOT NULL,
    event          TEXT NOT NULL,
    entity         TEXT,
    entity_id      TEXT,
    detail         TEXT,
    model_id       TEXT,
    prompt_version TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

# Tables copied by export/import (audit is exported separately, never re-imported
# into a live log because it is append-only).
CATALOGUE_TABLES = (
    "items", "fields", "relations", "xrefs", "wanted",
    "review_actions", "escalations", "packages", "locomotives", "loco_facts",
)


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after a database was first created (CREATE TABLE IF NOT EXISTS never alters a table)."""
    def cols(t):
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({t})")}
    if "category" not in cols("locomotives"):
        conn.execute("ALTER TABLE locomotives ADD COLUMN category TEXT NOT NULL DEFAULT 'locomotive'")
    if "source_note" not in cols("loco_facts"):
        conn.execute("ALTER TABLE loco_facts ADD COLUMN source_note TEXT")


def init_db(db_path: Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def next_archive_id(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT MAX(CAST(SUBSTR(archive_id, 4) AS INTEGER)) AS m FROM items"
    ).fetchone()
    return "RA-%06d" % ((row["m"] or 0) + 1)
