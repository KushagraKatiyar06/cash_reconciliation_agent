"""All SQL reads and writes for the core tables, except the matching candidate
queries in `recon/matching/match.sql` (those are read by `matching/matcher.py`
directly, since they are the matching rules themselves, not generic access).

Functions here return plain dicts or the Pydantic models from `recon.models`.
Nothing else in the codebase should write raw SQL against these tables --
see docs/conventions.md.
"""

from __future__ import annotations

import sqlite3

from recon.models import BankTxn, GLCash, GLSource, JournalLine, MatchRule

# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def create_run(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    seed: int,
    month: str,
    started_at: str,
    model: str | None = None,
    prompt_version: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO run (run_id, seed, month, started_at, model, prompt_version)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (run_id, seed, month, started_at, model, prompt_version),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# statement
# ---------------------------------------------------------------------------


def insert_statement(
    conn: sqlite3.Connection, *, month: str, opening_cents: int, ending_cents: int
) -> None:
    conn.execute(
        "INSERT INTO statement (month, opening_cents, ending_cents) VALUES (?, ?, ?)",
        (month, opening_cents, ending_cents),
    )
    conn.commit()


def get_statement(conn: sqlite3.Connection, month: str) -> dict | None:
    row = conn.execute(
        "SELECT month, opening_cents, ending_cents FROM statement WHERE month = ?",
        (month,),
    ).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# bank_txn
# ---------------------------------------------------------------------------


def insert_bank_txn(conn: sqlite3.Connection, txn: BankTxn) -> None:
    conn.execute(
        """
        INSERT INTO bank_txn (id, date, amount_cents, description, reference)
        VALUES (?, ?, ?, ?, ?)
        """,
        (txn.id, txn.date.isoformat(), txn.amount_cents, txn.description, txn.reference),
    )


def insert_bank_txns(conn: sqlite3.Connection, txns: list[BankTxn]) -> None:
    for txn in txns:
        insert_bank_txn(conn, txn)
    conn.commit()


def get_bank_txn(conn: sqlite3.Connection, bank_id: str) -> BankTxn | None:
    row = conn.execute(
        "SELECT id, date, amount_cents, description, reference FROM bank_txn WHERE id = ?",
        (bank_id,),
    ).fetchone()
    return BankTxn.model_validate(dict(row)) if row else None


def list_bank_txns(conn: sqlite3.Connection) -> list[BankTxn]:
    rows = conn.execute(
        "SELECT id, date, amount_cents, description, reference FROM bank_txn ORDER BY id"
    ).fetchall()
    return [BankTxn.model_validate(dict(r)) for r in rows]


def list_unmatched_bank_txns(conn: sqlite3.Connection) -> list[BankTxn]:
    rows = conn.execute(
        """
        SELECT b.id, b.date, b.amount_cents, b.description, b.reference
        FROM bank_txn b
        LEFT JOIN match m ON m.bank_id = b.id
        WHERE m.bank_id IS NULL
        ORDER BY b.id
        """
    ).fetchall()
    return [BankTxn.model_validate(dict(r)) for r in rows]


# ---------------------------------------------------------------------------
# gl_entry / gl_line
# ---------------------------------------------------------------------------


def insert_gl_entry_with_lines(
    conn: sqlite3.Connection,
    *,
    entry_id: str,
    date: str,
    memo: str,
    lines: list[JournalLine],
    reference: str | None = None,
    source: GLSource = GLSource.LEDGER,
    proposal_id: int | None = None,
    reverses_entry_id: str | None = None,
) -> None:
    """Insert one gl_entry and all of its gl_line rows in one transaction.

    This does NOT validate that debits == credits -- callers that accept
    agent/human input must run `entries.validation.validate_lines` first.
    Generator-built entries are constructed from accounting templates that
    are balanced by construction, but this function stays dumb on purpose.
    """
    conn.execute(
        """
        INSERT INTO gl_entry
            (id, date, memo, reference, status, source, proposal_id, reverses_entry_id)
        VALUES (?, ?, ?, ?, 'posted', ?, ?, ?)
        """,
        (entry_id, date, memo, reference, source.value, proposal_id, reverses_entry_id),
    )
    for line_no, line in enumerate(lines, start=1):
        conn.execute(
            """
            INSERT INTO gl_line (entry_id, line_no, account, debit_cents, credit_cents)
            VALUES (?, ?, ?, ?, ?)
            """,
            (entry_id, line_no, line.account.value, line.debit_cents, line.credit_cents),
        )


def get_gl_lines(conn: sqlite3.Connection, entry_id: str) -> list[JournalLine]:
    rows = conn.execute(
        """
        SELECT account, debit_cents, credit_cents FROM gl_line
        WHERE entry_id = ? ORDER BY line_no
        """,
        (entry_id,),
    ).fetchall()
    return [JournalLine.model_validate(dict(r)) for r in rows]


def list_gl_cash(conn: sqlite3.Connection, source: GLSource | None = None) -> list[GLCash]:
    if source is None:
        rows = conn.execute(
            """
            SELECT entry_id, date, memo, reference, source, amount_cents
            FROM gl_cash ORDER BY entry_id
            """
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT entry_id, date, memo, reference, source, amount_cents
            FROM gl_cash WHERE source = ? ORDER BY entry_id
            """,
            (source.value,),
        ).fetchall()
    return [GLCash.model_validate(dict(r)) for r in rows]


def list_unmatched_gl_cash(
    conn: sqlite3.Connection, source: GLSource = GLSource.LEDGER
) -> list[GLCash]:
    rows = conn.execute(
        """
        SELECT g.entry_id, g.date, g.memo, g.reference, g.source, g.amount_cents
        FROM gl_cash g
        LEFT JOIN match m ON m.gl_entry_id = g.entry_id
        WHERE m.gl_entry_id IS NULL AND g.source = ?
        ORDER BY g.entry_id
        """,
        (source.value,),
    ).fetchall()
    return [GLCash.model_validate(dict(r)) for r in rows]


def gl_cash_balance(conn: sqlite3.Connection, sources: tuple[str, ...]) -> int:
    """Sum of cash effect across the given gl_entry.source values."""
    placeholders = ",".join("?" for _ in sources)
    row = conn.execute(
        f"""
        SELECT COALESCE(SUM(amount_cents), 0) AS total FROM gl_cash
        WHERE source IN ({placeholders})
        """,
        sources,
    ).fetchone()
    return int(row["total"])


# ---------------------------------------------------------------------------
# match
# ---------------------------------------------------------------------------


def insert_match(
    conn: sqlite3.Connection,
    *,
    bank_id: str,
    gl_entry_id: str,
    rule: MatchRule,
    run_id: str | None,
) -> None:
    conn.execute(
        "INSERT INTO match (bank_id, gl_entry_id, rule, run_id) VALUES (?, ?, ?, ?)",
        (bank_id, gl_entry_id, rule.value, run_id),
    )


def list_matches(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT bank_id, gl_entry_id, rule, run_id FROM match ORDER BY bank_id"
    ).fetchall()
    return [dict(r) for r in rows]


def is_bank_matched(conn: sqlite3.Connection, bank_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM match WHERE bank_id = ?", (bank_id,)).fetchone()
    return row is not None


def is_gl_matched(conn: sqlite3.Connection, gl_entry_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM match WHERE gl_entry_id = ?", (gl_entry_id,)).fetchone()
    return row is not None
