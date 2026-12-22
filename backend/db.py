"""Small transactional repository supporting SQLite and PostgreSQL."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL,
 enabled INTEGER NOT NULL, tools TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
 id TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES agents(id), agent_name TEXT NOT NULL,
 provider TEXT NOT NULL, reviewer_id TEXT REFERENCES agents(id), reviewer_name TEXT, reviewer_provider TEXT, workflow TEXT NOT NULL, status TEXT NOT NULL,
 input TEXT NOT NULL, result TEXT, error TEXT, tokens_in INTEGER NOT NULL DEFAULT 0,
 tokens_out INTEGER NOT NULL DEFAULT 0, cost_usd REAL, usage_source TEXT,
 publish INTEGER NOT NULL DEFAULT 0, request_key TEXT UNIQUE,
 created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT
);
CREATE INDEX IF NOT EXISTS runs_status_created ON runs(status, created_at);
CREATE TABLE IF NOT EXISTS events (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
 event_type TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL,
 ordinal INTEGER NOT NULL, UNIQUE(run_id, ordinal)
);
CREATE INDEX IF NOT EXISTS events_run ON events(run_id, ordinal);
CREATE TABLE IF NOT EXISTS approvals (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE REFERENCES runs(id),
 action TEXT NOT NULL, status TEXT NOT NULL, decision_reason TEXT,
 created_at TEXT NOT NULL, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS notes (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE REFERENCES runs(id), content TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
 id TEXT PRIMARY KEY, agent_id TEXT NOT NULL REFERENCES agents(id),
 name TEXT NOT NULL, workflow TEXT NOT NULL, input TEXT NOT NULL, publish INTEGER NOT NULL,
 interval_minutes INTEGER NOT NULL, enabled INTEGER NOT NULL, next_at TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class DB:
    def __init__(self, url: str | None = None):
        self.url = url or os.getenv("DATABASE_URL") or "sqlite:///data/mission-control.db"
        self.postgres = self.url.startswith(("postgresql://", "postgres://"))
        if not self.postgres:
            if not self.url.startswith("sqlite:///"):
                raise ValueError("DATABASE_URL must be sqlite:/// or postgresql://")
            self.path = self.url.removeprefix("sqlite:///")
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self):
        if self.postgres:
            import psycopg
            from psycopg.rows import dict_row
            con = psycopg.connect(self.url, row_factory=dict_row)
        else:
            con = sqlite3.connect(self.path, timeout=10)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout=10000")
        try:
            yield Session(con, self.postgres)
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def initialize(self):
        with self.connect() as tx:
            if not self.postgres:
                tx.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    tx.execute(statement)


class Session:
    def __init__(self, con: Any, postgres: bool):
        self.con, self.postgres = con, postgres

    def execute(self, sql: str, params=()):
        return self.con.execute(sql.replace("?", "%s") if self.postgres else sql, params)

    def one(self, sql: str, params=()):
        row = self.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def all(self, sql: str, params=()):
        return [dict(row) for row in self.execute(sql, params).fetchall()]
