"""All SQL reads and writes for the core tables, except the matching candidate
queries in `recon/matching/match.sql` (those are read by `matching/matcher.py`
directly, since they are the matching rules themselves, not generic access).

Functions here return plain dicts or the Pydantic models from `recon.models`.
Nothing else in the codebase should write raw SQL against these tables --
see docs/conventions.md.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

from recon.models import (
    BankTxn,
    Category,
    Decision,
    Escalation,
    Finding,
    GLCash,
    GLSource,
    JournalLine,
    MatchRule,
    Proposal,
)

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


def get_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute(
        "SELECT run_id, seed, month, started_at, model, prompt_version FROM run WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    return dict(row) if row else None


def get_latest_run(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        """
        SELECT run_id, seed, month, started_at, model, prompt_version FROM run
        ORDER BY started_at DESC LIMIT 1
        """
    ).fetchone()
    return dict(row) if row else None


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


def get_any_statement(conn: sqlite3.Connection) -> dict | None:
    """The core build keeps one statement row per database (one month).
    Used by report.py, which doesn't otherwise need to know the month.
    """
    row = conn.execute(
        "SELECT month, opening_cents, ending_cents FROM statement LIMIT 1"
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


def count_matches_by_rule(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT rule, COUNT(*) AS c FROM match GROUP BY rule").fetchall()
    return {row["rule"]: row["c"] for row in rows}


def get_match_for_bank(conn: sqlite3.Connection, bank_id: str) -> str | None:
    row = conn.execute("SELECT gl_entry_id FROM match WHERE bank_id = ?", (bank_id,)).fetchone()
    return row["gl_entry_id"] if row else None


def get_match_for_gl(conn: sqlite3.Connection, gl_entry_id: str) -> str | None:
    row = conn.execute("SELECT bank_id FROM match WHERE gl_entry_id = ?", (gl_entry_id,)).fetchone()
    return row["bank_id"] if row else None


# ---------------------------------------------------------------------------
# record existence / single-record lookups (used by tool and posting validation)
# ---------------------------------------------------------------------------


def record_exists(conn: sqlite3.Connection, record_id: str) -> bool:
    """True if `record_id` is a real bank_txn or gl_entry id."""
    row = conn.execute(
        "SELECT 1 FROM bank_txn WHERE id = ? UNION SELECT 1 FROM gl_entry WHERE id = ?",
        (record_id, record_id),
    ).fetchone()
    return row is not None


def get_gl_cash_one(conn: sqlite3.Connection, entry_id: str) -> GLCash | None:
    row = conn.execute(
        """
        SELECT entry_id, date, memo, reference, source, amount_cents
        FROM gl_cash WHERE entry_id = ?
        """,
        (entry_id,),
    ).fetchone()
    return GLCash.model_validate(dict(row)) if row else None


# ---------------------------------------------------------------------------
# search (agent tools search_bank / search_ledger)
# ---------------------------------------------------------------------------


def search_bank_txns(
    conn: sqlite3.Connection,
    *,
    amount_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
    limit: int = 25,
) -> list[BankTxn]:
    clauses: list[str] = []
    params: list = []
    if amount_cents is not None:
        clauses.append("ABS(amount_cents) = ?")
        params.append(abs(amount_cents))
    if date_from is not None:
        clauses.append("date >= ?")
        params.append(date_from)
    if date_to is not None:
        clauses.append("date <= ?")
        params.append(date_to)
    if text:
        clauses.append("(description LIKE ? OR reference LIKE ?)")
        like = f"%{text}%"
        params.extend([like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT id, date, amount_cents, description, reference FROM bank_txn
        {where} ORDER BY date, id LIMIT ?
        """,
        (*params, limit),
    ).fetchall()
    return [BankTxn.model_validate(dict(r)) for r in rows]


def search_gl_cash(
    conn: sqlite3.Connection,
    *,
    amount_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
    limit: int = 25,
) -> list[GLCash]:
    clauses: list[str] = ["source = 'ledger'"]
    params: list = []
    if amount_cents is not None:
        clauses.append("amount_cents = ?")
        params.append(amount_cents)
    if date_from is not None:
        clauses.append("date >= ?")
        params.append(date_from)
    if date_to is not None:
        clauses.append("date <= ?")
        params.append(date_to)
    if text:
        clauses.append("(memo LIKE ? OR reference LIKE ?)")
        like = f"%{text}%"
        params.extend([like, like])
    where = f"WHERE {' AND '.join(clauses)}"
    rows = conn.execute(
        f"""
        SELECT entry_id, date, memo, reference, source, amount_cents FROM gl_cash
        {where} ORDER BY date, entry_id LIMIT ?
        """,
        (*params, limit),
    ).fetchall()
    return [GLCash.model_validate(dict(r)) for r in rows]


# ---------------------------------------------------------------------------
# finding (classify)
# ---------------------------------------------------------------------------


def insert_finding(
    conn: sqlite3.Connection,
    *,
    run_id: str | None,
    record_id: str,
    category: Category,
    evidence: list[str],
    rationale: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO finding (run_id, record_id, category, evidence, rationale, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            record_id,
            category.value,
            json.dumps(evidence),
            rationale,
            datetime.now(UTC).isoformat(),
        ),
    )
    conn.commit()
    return cur.lastrowid


def _row_to_finding(row: sqlite3.Row) -> Finding:
    d = dict(row)
    d["evidence"] = json.loads(d["evidence"])
    return Finding.model_validate(d)


def get_finding_for_record(conn: sqlite3.Connection, record_id: str) -> Finding | None:
    row = conn.execute(
        """
        SELECT record_id, category, evidence, rationale FROM finding
        WHERE record_id = ? ORDER BY id DESC LIMIT 1
        """,
        (record_id,),
    ).fetchone()
    return _row_to_finding(row) if row else None


def list_findings(conn: sqlite3.Connection) -> list[Finding]:
    rows = conn.execute(
        "SELECT record_id, category, evidence, rationale FROM finding ORDER BY id"
    ).fetchall()
    return [_row_to_finding(r) for r in rows]


# ---------------------------------------------------------------------------
# proposal (propose_entry, approval, posting)
# ---------------------------------------------------------------------------


def insert_proposal(
    conn: sqlite3.Connection,
    *,
    run_id: str | None,
    record_id: str,
    category: Category,
    evidence: list[str],
    lines: list[JournalLine],
    rationale: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO proposal (run_id, record_id, category, evidence, lines, rationale, decision)
        VALUES (?, ?, ?, ?, ?, ?, 'pending')
        """,
        (
            run_id,
            record_id,
            category.value,
            json.dumps(evidence),
            json.dumps([line.model_dump() for line in lines]),
            rationale,
        ),
    )
    conn.commit()
    return cur.lastrowid


def _row_to_proposal(row: sqlite3.Row) -> Proposal:
    d = dict(row)
    d["evidence"] = json.loads(d["evidence"])
    d["lines"] = json.loads(d["lines"])
    return Proposal.model_validate(d)


_PROPOSAL_COLUMNS = (
    "id, run_id, record_id, category, evidence, lines, rationale, decision, "
    "decided_by, decided_at, decision_note, posted_entry_id"
)


def get_proposal(conn: sqlite3.Connection, proposal_id: int) -> Proposal | None:
    row = conn.execute(
        f"SELECT {_PROPOSAL_COLUMNS} FROM proposal WHERE id = ?", (proposal_id,)
    ).fetchone()
    return _row_to_proposal(row) if row else None


def list_proposals_for_record(conn: sqlite3.Connection, record_id: str) -> list[Proposal]:
    rows = conn.execute(
        f"SELECT {_PROPOSAL_COLUMNS} FROM proposal WHERE record_id = ? ORDER BY id",
        (record_id,),
    ).fetchall()
    return [_row_to_proposal(r) for r in rows]


def list_proposals(conn: sqlite3.Connection, decision: Decision | None = None) -> list[Proposal]:
    if decision is None:
        rows = conn.execute(f"SELECT {_PROPOSAL_COLUMNS} FROM proposal ORDER BY id").fetchall()
    else:
        rows = conn.execute(
            f"SELECT {_PROPOSAL_COLUMNS} FROM proposal WHERE decision = ? ORDER BY id",
            (decision.value,),
        ).fetchall()
    return [_row_to_proposal(r) for r in rows]


def update_proposal_decision(
    conn: sqlite3.Connection,
    proposal_id: int,
    *,
    decision: Decision,
    decided_by: str,
    decided_at: str,
    decision_note: str | None,
    posted_entry_id: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE proposal
        SET decision = ?, decided_by = ?, decided_at = ?, decision_note = ?, posted_entry_id = ?
        WHERE id = ?
        """,
        (decision.value, decided_by, decided_at, decision_note, posted_entry_id, proposal_id),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# escalation
# ---------------------------------------------------------------------------


def insert_escalation(
    conn: sqlite3.Connection, *, run_id: str | None, record_id: str, reason: str
) -> int:
    cur = conn.execute(
        """
        INSERT INTO escalation (run_id, record_id, reason, status, created_at)
        VALUES (?, ?, ?, 'open', ?)
        """,
        (run_id, record_id, reason, datetime.now(UTC).isoformat()),
    )
    conn.commit()
    return cur.lastrowid


def _row_to_escalation(row: sqlite3.Row) -> Escalation:
    return Escalation.model_validate(dict(row))


def list_escalations_for_record(conn: sqlite3.Connection, record_id: str) -> list[Escalation]:
    rows = conn.execute(
        "SELECT id, record_id, reason, status FROM escalation WHERE record_id = ? ORDER BY id",
        (record_id,),
    ).fetchall()
    return [_row_to_escalation(r) for r in rows]


def list_escalations(conn: sqlite3.Connection, status: str | None = None) -> list[Escalation]:
    if status is None:
        rows = conn.execute(
            "SELECT id, record_id, reason, status FROM escalation ORDER BY id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, record_id, reason, status FROM escalation WHERE status = ? ORDER BY id",
            (status,),
        ).fetchall()
    return [_row_to_escalation(r) for r in rows]


# ---------------------------------------------------------------------------
# agent run stats (report.py "Agent stats"; written by cli.py after run_agent
# via recon.audit.log_event -- see there for the 'agent_run_summary' action)
# ---------------------------------------------------------------------------


def get_latest_agent_run_stats(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT output FROM audit_log WHERE action = 'agent_run_summary' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return json.loads(row["output"]) if row else None
