"""Stop-the-run checks, applied after the clean layer and before reconcile.
Each one halts the whole ingestion run by raising `IngestionHalt` -- there is
no partial/best-effort reconciliation past a halt. See
docs/addons/01-ingestion.md "Halt conditions".
"""

from __future__ import annotations

import sqlite3

from recon.ingest.mapping import gl_id_to_belnr

# The opening-balance entry (G0000) is a single unbalanced seed line by
# design -- it establishes the prior month-end cash balance, not a
# double-entry transaction -- same exception `test_generator.py` carves out
# for the direct-load path. Its BELNR is excluded from the balance check.
_OPENING_BELNR = gl_id_to_belnr("G0000")


class IngestionHalt(Exception):
    """Raised to stop an ingestion run. The message is the reason, meant to
    be shown as-is -- `pipeline.py` does not catch this.
    """


def check_documents_balance(conn: sqlite3.Connection) -> None:
    """Every document's lines (across all its BSEG rows) must sum to zero,
    since `signed_amount_cents` is already +debit/-credit.
    """
    bad = conn.execute(
        """
        SELECT belnr, gjahr, SUM(signed_amount_cents) AS total
        FROM clean_doc_line
        WHERE belnr != ?
        GROUP BY belnr, gjahr
        HAVING total != 0
        """,
        (_OPENING_BELNR,),
    ).fetchall()
    if bad:
        detail = ", ".join(
            f"BELNR={r['belnr']} GJAHR={r['gjahr']} off by {r['total']}" for r in bad
        )
        raise IngestionHalt(f"document(s) do not balance: {detail}")


def check_bank_rollforward(conn: sqlite3.Connection) -> None:
    """Each day's opening + that day's activity must equal its closing, and
    each day's opening must equal the previous activity day's closing.
    """
    days = conn.execute(
        """
        SELECT txn_date,
               MIN(opening_balance_cents) AS opening_min,
               MAX(opening_balance_cents) AS opening_max,
               MIN(closing_balance_cents) AS closing_min,
               MAX(closing_balance_cents) AS closing_max,
               SUM(amount_cents) AS day_sum
        FROM clean_bank
        GROUP BY txn_date
        ORDER BY txn_date
        """
    ).fetchall()
    prev_closing = None
    for day in days:
        if day["opening_min"] != day["opening_max"] or day["closing_min"] != day["closing_max"]:
            raise IngestionHalt(
                f"{day['txn_date']}: rows disagree on that day's opening/closing balance"
            )
        opening, closing = day["opening_min"], day["closing_min"]
        if opening + day["day_sum"] != closing:
            raise IngestionHalt(
                f"{day['txn_date']}: opening {opening} + activity {day['day_sum']} "
                f"!= closing {closing}"
            )
        if prev_closing is not None and opening != prev_closing:
            raise IngestionHalt(
                f"{day['txn_date']}: opening {opening} != previous day's closing {prev_closing}"
            )
        prev_closing = closing


def check_layer_totals(conn: sqlite3.Connection) -> None:
    """Row counts must reconcile exactly between raw and clean, once rejects
    are counted explicitly: raw == clean + rejected, for both BSEG lines and
    bank rows. A mismatch means a row silently vanished -- a bug, not a
    legitimate messy case (those all produce an explicit reject row).
    """
    raw_bseg = conn.execute("SELECT COUNT(*) AS c FROM raw_bseg").fetchone()["c"]
    clean_doc = conn.execute("SELECT COUNT(*) AS c FROM clean_doc_line").fetchone()["c"]
    rejected_bseg = conn.execute(
        """
        SELECT COUNT(*) AS c FROM ingest_reject
        WHERE layer = 'clean'
          AND source_file IN (SELECT id FROM raw_file WHERE kind = 'bseg')
        """
    ).fetchone()["c"]
    if raw_bseg != clean_doc + rejected_bseg:
        raise IngestionHalt(
            f"BSEG row totals differ: raw={raw_bseg} clean={clean_doc} rejected={rejected_bseg}"
        )

    raw_bank = conn.execute("SELECT COUNT(*) AS c FROM raw_bank").fetchone()["c"]
    clean_bank = conn.execute("SELECT COUNT(*) AS c FROM clean_bank").fetchone()["c"]
    rejected_bank = conn.execute(
        """
        SELECT COUNT(*) AS c FROM ingest_reject
        WHERE layer = 'clean'
          AND source_file IN (SELECT id FROM raw_file WHERE kind = 'bank')
        """
    ).fetchone()["c"]
    if raw_bank != clean_bank + rejected_bank:
        raise IngestionHalt(
            f"bank row totals differ: raw={raw_bank} clean={clean_bank} rejected={rejected_bank}"
        )


def run_halt_checks(conn: sqlite3.Connection) -> None:
    """All three, in the order the spec lists them. Called by pipeline.py
    after `clean.clean_all`, before `reconcile.reconcile`.
    """
    check_documents_balance(conn)
    check_bank_rollforward(conn)
    check_layer_totals(conn)
