"""SQLite storage for pull-request data."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS pull_requests (
    id INTEGER PRIMARY KEY,
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open', 'merged', 'closed')),
    created_at TEXT NOT NULL,
    first_review_at TEXT,
    merged_at TEXT,
    closed_at TEXT,
    additions INTEGER,
    deletions INTEGER,
    UNIQUE (repo_id, number)
);
CREATE TABLE IF NOT EXISTS custom_metrics (
    name TEXT PRIMARY KEY,
    spec_json TEXT NOT NULL
);
CREATE VIEW IF NOT EXISTS pr_facts AS
SELECT
    p.id, r.full_name AS repo, p.number, p.title, p.author, p.state,
    p.created_at, p.first_review_at, p.merged_at, p.closed_at,
    p.additions, p.deletions,
    p.additions + p.deletions AS size,
    CASE WHEN p.merged_at IS NOT NULL THEN 1 ELSE 0 END AS is_merged,
    (julianday(p.merged_at) - julianday(p.created_at)) * 24.0 AS hours_to_merge,
    (julianday(p.first_review_at) - julianday(p.created_at)) * 24.0 AS hours_to_first_review
FROM pull_requests p JOIN repos r ON r.id = p.repo_id;
"""


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_repo(conn: sqlite3.Connection, full_name: str) -> int:
    conn.execute("INSERT OR IGNORE INTO repos (full_name) VALUES (?)", (full_name,))
    return conn.execute("SELECT id FROM repos WHERE full_name = ?", (full_name,)).fetchone()["id"]


def repo_names(conn: sqlite3.Connection) -> list[str]:
    return [r["full_name"] for r in conn.execute("SELECT full_name FROM repos ORDER BY full_name")]
