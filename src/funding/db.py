"""SQLite connection and schema. Money is always INTEGER cents (NFR-01)."""

import os
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "funding.db"

SCHEMA = """
CREATE TABLE nonprofits (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE staff (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    name         TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('case_worker', 'program_manager', 'finance'))
);

CREATE TABLE participants (
    id           TEXT PRIMARY KEY,
    nonprofit_id TEXT NOT NULL REFERENCES nonprofits(id),
    name         TEXT NOT NULL
);

CREATE TABLE funds (
    id               TEXT PRIMARY KEY,
    nonprofit_id     TEXT NOT NULL REFERENCES nonprofits(id),
    name             TEXT NOT NULL,
    allocation_cents INTEGER NOT NULL CHECK (allocation_cents > 0)
);

CREATE TABLE requests (
    id                TEXT PRIMARY KEY,
    nonprofit_id      TEXT NOT NULL REFERENCES nonprofits(id),
    participant_id    TEXT NOT NULL REFERENCES participants(id),
    fund_id           TEXT NOT NULL REFERENCES funds(id),
    purpose           TEXT NOT NULL CHECK (purpose IN ('rent', 'utilities', 'transportation', 'other')),
    amount_cents      INTEGER NOT NULL CHECK (amount_cents > 0),
    note              TEXT,
    status            TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'paid')),
    created_by        TEXT NOT NULL REFERENCES staff(id),
    created_at        TEXT NOT NULL,
    decided_by        TEXT REFERENCES staff(id),
    decided_at        TEXT,
    decision_reason   TEXT,
    client_request_id TEXT,
    UNIQUE (created_by, client_request_id)
);

CREATE TABLE payments (
    id           TEXT PRIMARY KEY,
    request_id   TEXT NOT NULL UNIQUE REFERENCES requests(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    recorded_by  TEXT NOT NULL REFERENCES staff(id),
    recorded_at  TEXT NOT NULL
);
"""


def db_path() -> Path:
    return Path(os.environ.get("FUNDING_DB", DEFAULT_DB))


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open a connection. isolation_level=None means we control transactions explicitly
    (BEGIN IMMEDIATE for writes, see service.py)."""
    conn = sqlite3.connect(path or db_path(), isolation_level=None, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
