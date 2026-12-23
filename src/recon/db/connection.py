"""SQLite connection setup.

`connect` and `init_db` are the only places that touch `sqlite3.connect` /
executescript directly for schema setup; everything else goes through
`recon.db.repo` (see docs/conventions.md: "No ORM... accessed only through
recon/db/repo.py").
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path: Path | str, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Open (creating parent dirs if needed) a SQLite connection with foreign
    keys enforced and rows returned as sqlite3.Row (dict-like access).

    `check_same_thread=False` is for `recon.mcp_server` only: its MCP SDK
    runs each synchronous tool call in a worker-thread pool (one call at a
    time, never concurrently, but not always the same OS thread), which
    sqlite3's default same-thread check would otherwise reject outright.
    Every other caller keeps the default (True) -- a real concurrency bug
    should still be caught, not silently allowed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables, the gl_cash view, and the append-only triggers.

    Idempotent (schema.sql uses IF NOT EXISTS everywhere) so it's safe to call
    on every run without wiping existing data.
    """
    schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    conn.commit()
