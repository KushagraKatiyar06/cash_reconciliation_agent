"""The clean layer: types, joins BSEG lines to their BKPF header, applies the
SHKZG sign, and sends anything it can't make sense of to `ingest_reject`
instead of raising -- a bad row never stops the run (docs/addons/01-ingestion.md
"Messy cases"). `clean_doc_line.signed_amount_cents` is `+debit_cents` or
`-credit_cents`, so a document balances iff its lines sum to zero.

Idempotent: every insert is keyed by a natural key (`(belnr, gjahr, buzei)`,
`seq`) with `INSERT OR IGNORE`, and a row already in `ingest_reject` for a
given raw row is never rejected a second time -- re-running `clean_all` on
the same raw rows changes nothing (needed for "loading the same files twice
gives identical tables").
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from recon.audit import log_event

VALID_SHKZG = {"S", "H"}


@dataclass
class CleanSummary:
    doc_lines_cleaned: int
    doc_lines_rejected: int
    bank_rows_cleaned: int
    bank_rows_rejected: int


def _already_rejected(conn: sqlite3.Connection) -> set[tuple[int, int]]:
    return {
        (r["source_file"], r["row_no"])
        for r in conn.execute("SELECT source_file, row_no FROM ingest_reject WHERE layer = 'clean'")
    }


def _reject(
    conn: sqlite3.Connection, *, source_file: int, row_no: int, raw: dict, reason: str
) -> None:
    conn.execute(
        """
        INSERT INTO ingest_reject (source_file, layer, row_no, raw, reason, created_at)
        VALUES (?, 'clean', ?, ?, ?, ?)
        """,
        (source_file, row_no, json.dumps(raw, default=str), reason, datetime.now(UTC).isoformat()),
    )


def clean_doc_lines(conn: sqlite3.Connection) -> tuple[int, int]:
    """raw_bkpf + raw_bseg -> clean_doc_line (or ingest_reject)."""
    headers: dict[tuple[str, str], sqlite3.Row] = {}
    for row in conn.execute("SELECT bukrs, belnr, gjahr, budat, xblnr, stblg, bktxt FROM raw_bkpf"):
        headers[(row["belnr"], row["gjahr"])] = row

    already_clean = {
        (r["belnr"], r["gjahr"], r["buzei"])
        for r in conn.execute("SELECT belnr, gjahr, buzei FROM clean_doc_line")
    }
    already_rejected = _already_rejected(conn)

    cleaned = 0
    rejected = 0
    for row in conn.execute("SELECT * FROM raw_bseg"):
        reject_key = (row["source_file"], row["row_no"])
        if reject_key in already_rejected:
            continue

        header = headers.get((row["belnr"], row["gjahr"]))
        if header is None:
            _reject(
                conn,
                source_file=row["source_file"],
                row_no=row["row_no"],
                raw=dict(row),
                reason=f"no BKPF header for BELNR={row['belnr']!r} GJAHR={row['gjahr']!r}",
            )
            rejected += 1
            continue

        try:
            buzei = int(row["buzei"])
        except (TypeError, ValueError):
            _reject(
                conn,
                source_file=row["source_file"],
                row_no=row["row_no"],
                raw=dict(row),
                reason=f"non-numeric BUZEI {row['buzei']!r}",
            )
            rejected += 1
            continue

        if (row["belnr"], row["gjahr"], buzei) in already_clean:
            continue  # already cleaned in an earlier call -- idempotent

        shkzg = (row["shkzg"] or "").strip().upper()
        if shkzg not in VALID_SHKZG:
            _reject(
                conn,
                source_file=row["source_file"],
                row_no=row["row_no"],
                raw=dict(row),
                reason=f"unknown SHKZG {row['shkzg']!r}",
            )
            rejected += 1
            continue

        try:
            amount = int(row["wrbtr"])
        except (TypeError, ValueError):
            _reject(
                conn,
                source_file=row["source_file"],
                row_no=row["row_no"],
                raw=dict(row),
                reason=f"non-numeric WRBTR {row['wrbtr']!r}",
            )
            rejected += 1
            continue

        signed = amount if shkzg == "S" else -amount
        conn.execute(
            """
            INSERT OR IGNORE INTO clean_doc_line
                (belnr, gjahr, buzei, bukrs, budat, xblnr, stblg, bktxt, hkont,
                 signed_amount_cents)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["belnr"],
                row["gjahr"],
                buzei,
                header["bukrs"],
                header["budat"],
                header["xblnr"],
                header["stblg"],
                header["bktxt"],
                row["hkont"],
                signed,
            ),
        )
        already_clean.add((row["belnr"], row["gjahr"], buzei))
        cleaned += 1

    return cleaned, rejected


def clean_bank_rows(conn: sqlite3.Connection) -> tuple[int, int]:
    """raw_bank -> clean_bank (or ingest_reject)."""
    already_clean = {r["seq"] for r in conn.execute("SELECT seq FROM clean_bank")}
    already_rejected = _already_rejected(conn)

    cleaned = 0
    rejected = 0
    for row in conn.execute("SELECT * FROM raw_bank"):
        reject_key = (row["source_file"], row["row_no"])
        if reject_key in already_rejected:
            continue
        try:
            seq = int(row["seq"])
            amount = int(row["amount_cents"])
            opening = int(row["opening_balance_cents"])
            closing = int(row["closing_balance_cents"])
        except (TypeError, ValueError):
            _reject(
                conn,
                source_file=row["source_file"],
                row_no=row["row_no"],
                raw=dict(row),
                reason="non-numeric bank field (seq/amount_cents/opening/closing)",
            )
            rejected += 1
            continue

        if seq in already_clean:
            continue  # idempotent

        conn.execute(
            """
            INSERT OR IGNORE INTO clean_bank
                (seq, txn_date, amount_cents, reference, description,
                 opening_balance_cents, closing_balance_cents)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                seq,
                row["txn_date"],
                amount,
                row["reference"] or None,
                row["description"],
                opening,
                closing,
            ),
        )
        already_clean.add(seq)
        cleaned += 1

    return cleaned, rejected


def clean_all(conn: sqlite3.Connection, *, run_id: str | None = None) -> CleanSummary:
    doc_cleaned, doc_rejected = clean_doc_lines(conn)
    bank_cleaned, bank_rejected = clean_bank_rows(conn)
    conn.commit()
    summary = CleanSummary(
        doc_lines_cleaned=doc_cleaned,
        doc_lines_rejected=doc_rejected,
        bank_rows_cleaned=bank_cleaned,
        bank_rows_rejected=bank_rejected,
    )
    log_event(
        conn,
        actor="system:ingest",
        action="clean",
        inputs={},
        output=summary.__dict__,
        run_id=run_id,
    )
    return summary
