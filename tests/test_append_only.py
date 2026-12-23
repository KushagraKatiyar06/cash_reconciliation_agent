import sqlite3

import pytest

from recon.accounts import Account
from recon.audit import log_event
from recon.db.connection import connect, init_db
from recon.db.repo import insert_gl_entry_with_lines
from recon.models import JournalLine


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "recon.db")
    init_db(c)
    yield c
    c.close()


def _one_entry(conn):
    insert_gl_entry_with_lines(
        conn,
        entry_id="G0001",
        date="2026-11-05",
        memo="test entry",
        lines=[
            JournalLine(account=Account.CASH, debit_cents=1000),
            JournalLine(account=Account.ACCOUNTS_RECEIVABLE, credit_cents=1000),
        ],
    )
    conn.commit()


def test_audit_log_rejects_update(conn):
    log_event(conn, actor="system:generator", action="test", inputs={}, output={})
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE audit_log SET action = 'changed' WHERE id = 1")


def test_audit_log_rejects_delete(conn):
    log_event(conn, actor="system:generator", action="test", inputs={}, output={})
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM audit_log WHERE id = 1")


def test_gl_entry_rejects_update(conn):
    _one_entry(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE gl_entry SET memo = 'changed' WHERE id = 'G0001'")


def test_gl_entry_rejects_delete(conn):
    _one_entry(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM gl_entry WHERE id = 'G0001'")


def test_gl_line_rejects_update(conn):
    _one_entry(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE gl_line SET debit_cents = 2000 WHERE entry_id = 'G0001' AND line_no = 1"
        )


def test_gl_line_rejects_delete(conn):
    _one_entry(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM gl_line WHERE entry_id = 'G0001' AND line_no = 1")


def test_gl_line_check_constraint_rejects_two_sided():
    # Belt and suspenders: the DB-level CHECK constraint, independent of the
    # Pydantic validator, also refuses a line that is debit AND credit.
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        c = connect(Path(d) / "recon.db")
        init_db(c)
        c.execute("INSERT INTO gl_entry (id, date, memo) VALUES ('G0002', '2026-11-05', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(
                """
                INSERT INTO gl_line (entry_id, line_no, account, debit_cents, credit_cents)
                VALUES ('G0002', 1, '1000', 100, 100)
                """
            )
        c.close()


def test_init_db_is_idempotent(tmp_path):
    c = connect(tmp_path / "recon.db")
    init_db(c)
    init_db(c)  # must not raise
    c.close()
