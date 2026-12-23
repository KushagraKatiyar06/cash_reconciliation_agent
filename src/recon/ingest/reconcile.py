"""The reconciliation layer: clean_doc_line + clean_bank -> bank_txn /
gl_entry / gl_line / statement -- the same core tables `generate.load_dataset`
populates directly. See docs/addons/01-ingestion.md.

Idempotent by construction: a document or bank row whose final id already
exists is skipped after checking it matches what's already there (never
re-inserted -- `gl_entry`/`gl_line` can't be updated or deleted anyway, see
docs/conventions.md rule 6), which is what "loading the same files twice
gives identical tables" needs.

GL ids come straight from BELNR (`mapping.belnr_to_gl_id`) -- no ordering
needed, since a real document number is already a stable identity. Bank ids
are assigned by `seq` order, reproducing exactly the (date, sort_key) order
`generate.build_dataset` used -- see `exporters.py`'s module docstring for
why `seq` exists at all.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict

from recon.accounts import Account
from recon.audit import log_event
from recon.db import repo
from recon.ingest.checks import IngestionHalt
from recon.ingest.mapping import belnr_to_gl_id
from recon.models import BankTxn, GLSource, JournalLine


def _lines_equal(a: list[JournalLine], b: list[JournalLine]) -> bool:
    return [x.model_dump() for x in a] == [y.model_dump() for y in b]


def reconcile_gl(conn: sqlite3.Connection) -> tuple[int, int]:
    """Returns (entries_inserted, entries_already_present)."""
    docs: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    for row in conn.execute(
        """
        SELECT belnr, gjahr, buzei, budat, xblnr, stblg, bktxt, hkont, signed_amount_cents
        FROM clean_doc_line ORDER BY belnr, gjahr, buzei
        """
    ):
        docs[(row["belnr"], row["gjahr"])].append(row)

    inserted = 0
    already = 0
    for (belnr, _gjahr), lines in docs.items():
        header = lines[0]
        entry_id = belnr_to_gl_id(belnr)
        journal_lines = [
            JournalLine(
                account=Account(line["hkont"]),
                debit_cents=line["signed_amount_cents"] if line["signed_amount_cents"] > 0 else 0,
                credit_cents=-line["signed_amount_cents"] if line["signed_amount_cents"] < 0 else 0,
            )
            for line in lines
        ]
        reverses = belnr_to_gl_id(header["stblg"]) if header["stblg"] else None
        source = GLSource.OPENING if belnr_to_gl_id(belnr) == "G0000" else GLSource.LEDGER

        existing = conn.execute(
            "SELECT date, memo, reference, source, reverses_entry_id FROM gl_entry WHERE id = ?",
            (entry_id,),
        ).fetchone()
        if existing is not None:
            existing_lines = repo.get_gl_lines(conn, entry_id)
            if (
                existing["date"] != header["budat"]
                or existing["memo"] != header["bktxt"]
                or (existing["reference"] or None) != (header["xblnr"] or None)
                or not _lines_equal(existing_lines, journal_lines)
            ):
                raise IngestionHalt(
                    f"{entry_id} reconciled differently on a re-run -- raw files changed "
                    "without a new seed"
                )
            already += 1
            continue

        repo.insert_gl_entry_with_lines(
            conn,
            entry_id=entry_id,
            date=header["budat"],
            memo=header["bktxt"],
            reference=header["xblnr"] or None,
            lines=journal_lines,
            source=source,
            reverses_entry_id=reverses,
        )
        inserted += 1
    conn.commit()
    return inserted, already


def reconcile_bank(conn: sqlite3.Connection) -> tuple[int, int]:
    """Returns (rows_inserted, rows_already_present)."""
    rows = conn.execute(
        "SELECT seq, txn_date, amount_cents, reference, description FROM clean_bank ORDER BY seq"
    ).fetchall()

    inserted = 0
    already = 0
    for rank, row in enumerate(rows, start=1):
        bank_id = f"B{rank:04d}"
        existing = repo.get_bank_txn(conn, bank_id)
        if existing is not None:
            if (
                existing.date.isoformat() != row["txn_date"]
                or existing.amount_cents != row["amount_cents"]
                or existing.description != row["description"]
                or (existing.reference or None) != (row["reference"] or None)
            ):
                raise IngestionHalt(
                    f"{bank_id} reconciled differently on a re-run -- raw files changed "
                    "without a new seed"
                )
            already += 1
            continue

        repo.insert_bank_txn(
            conn,
            BankTxn(
                id=bank_id,
                date=row["txn_date"],
                amount_cents=row["amount_cents"],
                description=row["description"],
                reference=row["reference"],
            ),
        )
        inserted += 1
    conn.commit()
    return inserted, already


def reconcile_statement(conn: sqlite3.Connection, *, month: str) -> None:
    """Derives the month's opening/ending balance from `clean_bank`'s own
    running balances rather than needing a `Dataset` -- ingestion never sees
    one. Skips if there is no bank activity to derive it from.
    """
    bounds = conn.execute(
        """
        SELECT
          (SELECT opening_balance_cents FROM clean_bank ORDER BY seq ASC LIMIT 1) AS opening,
          (SELECT closing_balance_cents FROM clean_bank ORDER BY seq DESC LIMIT 1) AS ending
        """
    ).fetchone()
    if bounds is None or bounds["opening"] is None:
        return

    existing = repo.get_statement(conn, month)
    if existing is not None:
        if (
            existing["opening_cents"] != bounds["opening"]
            or existing["ending_cents"] != bounds["ending"]
        ):
            raise IngestionHalt(
                f"statement for {month} reconciled differently on a re-run: "
                f"had ({existing['opening_cents']}, {existing['ending_cents']}), "
                f"now ({bounds['opening']}, {bounds['ending']})"
            )
        return

    repo.insert_statement(
        conn, month=month, opening_cents=bounds["opening"], ending_cents=bounds["ending"]
    )


def reconcile(conn: sqlite3.Connection, *, month: str, run_id: str | None = None) -> dict:
    gl_inserted, gl_already = reconcile_gl(conn)
    bank_inserted, bank_already = reconcile_bank(conn)
    reconcile_statement(conn, month=month)
    conn.commit()

    summary = {
        "gl_entries_inserted": gl_inserted,
        "gl_entries_already_present": gl_already,
        "bank_txns_inserted": bank_inserted,
        "bank_txns_already_present": bank_already,
    }
    log_event(
        conn,
        actor="system:ingest",
        action="reconcile",
        inputs={"month": month},
        output=summary,
        run_id=run_id,
    )
    return summary
