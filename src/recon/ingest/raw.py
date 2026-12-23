"""The raw layer: load files exactly as received into `raw_file` + `raw_bkpf`
/ `raw_bseg` / `raw_bank`, with the filename and a content hash. Everything
is TEXT here -- no parsing, no typing, no sign applied; that's `clean.py`'s
job. Deduping by content hash (not filename) is what makes "the same bank
file delivered twice" a logged no-op instead of a double load -- see
docs/addons/01-ingestion.md.
"""

from __future__ import annotations

import csv
import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from recon.audit import log_event


@dataclass
class LoadResult:
    filename: str
    kind: str  # 'bkpf' | 'bseg' | 'bank'
    loaded: bool  # False means this exact content was already loaded before
    row_count: int
    source_file_id: int | None  # the raw_file.id, if newly loaded


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _kind_for(filename: str) -> str | None:
    upper = filename.upper()
    if upper.startswith("BKPF"):
        return "bkpf"
    if upper.startswith("BSEG"):
        return "bseg"
    if filename.lower().startswith("bank_"):
        return "bank"
    return None


def load_file(conn: sqlite3.Connection, path: Path, *, run_id: str | None = None) -> LoadResult:
    """Load one CSV file into its raw_* table, or log a no-op if a file with
    this exact content (by hash, regardless of name) was already loaded.
    """
    kind = _kind_for(path.name)
    if kind is None:
        raise ValueError(f"unrecognized ingestion filename: {path.name!r}")

    digest = _sha256(path)
    existing = conn.execute("SELECT id FROM raw_file WHERE sha256 = ?", (digest,)).fetchone()
    if existing is not None:
        log_event(
            conn,
            actor="system:ingest",
            action="raw_load_dedup",
            inputs={"filename": path.name, "kind": kind},
            output={"sha256": digest, "already_loaded_as": existing["id"]},
            run_id=run_id,
        )
        return LoadResult(
            filename=path.name, kind=kind, loaded=False, row_count=0, source_file_id=None
        )

    cur = conn.execute(
        "INSERT INTO raw_file (filename, kind, sha256, loaded_at) VALUES (?, ?, ?, ?)",
        (path.name, kind, digest, datetime.now(UTC).isoformat()),
    )
    file_id = cur.lastrowid

    with path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    for row_no, row in enumerate(rows, start=1):
        if kind == "bkpf":
            conn.execute(
                """
                INSERT INTO raw_bkpf
                    (source_file, row_no, bukrs, belnr, gjahr, budat, xblnr, stblg, bktxt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    file_id,
                    row_no,
                    row.get("BUKRS"),
                    row.get("BELNR"),
                    row.get("GJAHR"),
                    row.get("BUDAT"),
                    row.get("XBLNR"),
                    row.get("STBLG"),
                    row.get("BKTXT"),
                ),
            )
        elif kind == "bseg":
            conn.execute(
                """
                INSERT INTO raw_bseg
                    (source_file, row_no, bukrs, belnr, gjahr, buzei, hkont, wrbtr, shkzg)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    file_id,
                    row_no,
                    row.get("BUKRS"),
                    row.get("BELNR"),
                    row.get("GJAHR"),
                    row.get("BUZEI"),
                    row.get("HKONT"),
                    row.get("WRBTR"),
                    row.get("SHKZG"),
                ),
            )
        else:  # bank
            conn.execute(
                """
                INSERT INTO raw_bank
                    (source_file, row_no, seq, txn_date, amount_cents, reference, description,
                     opening_balance_cents, closing_balance_cents)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    file_id,
                    row_no,
                    row.get("seq"),
                    row.get("date"),
                    row.get("amount_cents"),
                    row.get("reference"),
                    row.get("description"),
                    row.get("opening_balance_cents"),
                    row.get("closing_balance_cents"),
                ),
            )
    conn.commit()

    log_event(
        conn,
        actor="system:ingest",
        action="raw_load",
        inputs={"filename": path.name, "kind": kind},
        output={"row_count": len(rows), "sha256": digest, "source_file_id": file_id},
        run_id=run_id,
    )
    return LoadResult(
        filename=path.name, kind=kind, loaded=True, row_count=len(rows), source_file_id=file_id
    )


def load_files(
    conn: sqlite3.Connection, files: list[Path], *, run_id: str | None = None
) -> list[LoadResult]:
    """Load every file, in a stable (filename) order -- order never affects
    the result (raw.py does no joining), but a stable order keeps audit_log
    diffable across runs.
    """
    return [load_file(conn, f, run_id=run_id) for f in sorted(files, key=lambda p: p.name)]
