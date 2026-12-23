"""Orchestrates the three ingestion layers over whatever `.csv` files are in
a directory: raw -> clean -> halt checks -> reconcile. See
docs/addons/01-ingestion.md.

Calling this twice on the same files is a no-op the second time (raw dedupes
by content hash, clean and reconcile dedupe by natural key) -- that is this
add-on's own "done when".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from recon.audit import log_event
from recon.ingest import checks, clean, raw, reconcile


@dataclass
class IngestionSummary:
    files_loaded: int
    files_deduped: int
    doc_lines_cleaned: int
    doc_lines_rejected: int
    bank_rows_cleaned: int
    bank_rows_rejected: int
    gl_entries_inserted: int
    gl_entries_already_present: int
    bank_txns_inserted: int
    bank_txns_already_present: int


def run_ingestion(
    conn: sqlite3.Connection, files_dir: Path, *, month: str, run_id: str | None = None
) -> IngestionSummary:
    files = sorted(files_dir.glob("*.csv"))
    if not files:
        raise ValueError(f"no .csv files found in {files_dir}")

    load_results = raw.load_files(conn, files, run_id=run_id)
    files_loaded = sum(1 for r in load_results if r.loaded)
    files_deduped = len(load_results) - files_loaded

    clean_summary = clean.clean_all(conn, run_id=run_id)

    checks.run_halt_checks(conn)  # raises IngestionHalt; pipeline does not catch it

    reconcile_summary = reconcile.reconcile(conn, month=month, run_id=run_id)

    summary = IngestionSummary(
        files_loaded=files_loaded,
        files_deduped=files_deduped,
        doc_lines_cleaned=clean_summary.doc_lines_cleaned,
        doc_lines_rejected=clean_summary.doc_lines_rejected,
        bank_rows_cleaned=clean_summary.bank_rows_cleaned,
        bank_rows_rejected=clean_summary.bank_rows_rejected,
        **reconcile_summary,
    )
    log_event(
        conn,
        actor="system:ingest",
        action="ingest_summary",
        inputs={"files_dir": str(files_dir), "month": month},
        output=summary.__dict__,
        run_id=run_id,
    )
    return summary
