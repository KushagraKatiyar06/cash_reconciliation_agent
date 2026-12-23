"""Applies the two deterministic matching rules in order, then whatever is
left is an exception. See docs/matching.md.

The candidate queries live in match.sql; this module applies a deterministic
greedy one-to-one assignment on top of rule 1's candidates (needed because a
duplicate payment/charge can produce more than one candidate for a single
record), and simply trusts rule 2's candidates, which are already
one-to-one by construction (the SQL only keeps a pair when each side has
exactly one candidate).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from recon.audit import log_event
from recon.db import repo
from recon.models import MatchRule

_SQL_PATH = Path(__file__).with_name("match.sql")


def _load_queries() -> dict[str, str]:
    text = _SQL_PATH.read_text(encoding="utf-8")
    queries: dict[str, str] = {}
    name = None
    buf: list[str] = []
    for line in text.splitlines():
        marker = line.strip()
        if marker.startswith("-- name:"):
            if name is not None:
                queries[name] = "\n".join(buf).strip()
            name = marker.removeprefix("-- name:").strip()
            buf = []
        elif name is not None:
            buf.append(line)
    if name is not None:
        queries[name] = "\n".join(buf).strip()
    return queries


_QUERIES = _load_queries()


@dataclass
class MatchSummary:
    rule1_count: int
    rule2_count: int
    exception_bank_count: int
    exception_gl_count: int

    @property
    def exception_count(self) -> int:
        return self.exception_bank_count + self.exception_gl_count


def _apply_rule1(conn: sqlite3.Connection, run_id: str | None) -> int:
    rows = conn.execute(_QUERIES["rule1_candidates"]).fetchall()
    used_bank: set[str] = set()
    used_gl: set[str] = set()
    count = 0
    for row in rows:
        bank_id, gl_entry_id = row["bank_id"], row["gl_entry_id"]
        if bank_id in used_bank or gl_entry_id in used_gl:
            continue
        used_bank.add(bank_id)
        used_gl.add(gl_entry_id)
        repo.insert_match(
            conn, bank_id=bank_id, gl_entry_id=gl_entry_id, rule=MatchRule.RULE1, run_id=run_id
        )
        log_event(
            conn,
            actor="system:matcher",
            action="match",
            inputs={"bank_id": bank_id, "gl_entry_id": gl_entry_id, "rule": "rule1"},
            output={},
            run_id=run_id,
        )
        count += 1
    conn.commit()
    return count


def _apply_rule2(conn: sqlite3.Connection, run_id: str | None) -> int:
    # Candidates are already one-to-one by construction (see match.sql), and
    # the query already excludes anything rule 1 just matched.
    rows = conn.execute(_QUERIES["rule2_candidates"]).fetchall()
    count = 0
    for row in rows:
        bank_id, gl_entry_id = row["bank_id"], row["gl_entry_id"]
        repo.insert_match(
            conn, bank_id=bank_id, gl_entry_id=gl_entry_id, rule=MatchRule.RULE2, run_id=run_id
        )
        log_event(
            conn,
            actor="system:matcher",
            action="match",
            inputs={"bank_id": bank_id, "gl_entry_id": gl_entry_id, "rule": "rule2"},
            output={},
            run_id=run_id,
        )
        count += 1
    conn.commit()
    return count


def run_matching(conn: sqlite3.Connection, run_id: str | None = None) -> MatchSummary:
    rule1_count = _apply_rule1(conn, run_id)
    rule2_count = _apply_rule2(conn, run_id)
    exceptions_bank = repo.list_unmatched_bank_txns(conn)
    exceptions_gl = repo.list_unmatched_gl_cash(conn)
    summary = MatchSummary(
        rule1_count=rule1_count,
        rule2_count=rule2_count,
        exception_bank_count=len(exceptions_bank),
        exception_gl_count=len(exceptions_gl),
    )
    log_event(
        conn,
        actor="system:matcher",
        action="match_summary",
        inputs={},
        output={
            "rule1_count": rule1_count,
            "rule2_count": rule2_count,
            "exception_bank_count": summary.exception_bank_count,
            "exception_gl_count": summary.exception_gl_count,
        },
        run_id=run_id,
    )
    return summary
