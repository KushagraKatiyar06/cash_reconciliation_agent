"""Turns a `Dataset` (from `recon.generate.generator.build_dataset`) into the
export-shaped files `recon.ingest.pipeline` reads back: `BKPF.csv`,
`BSEG.csv`, and one `bank_YYYYMMDD.csv` per day with bank activity.

Money stays integer cents in every exported field -- CLAUDE.md's "never
floats" rule applies at this boundary too, even though a real SAP export's
WRBTR would be a decimal. That's a deliberate deviation from the real
format, logged in docs/decisions.md, so parsing the files back never needs
float arithmetic.

`seq` on the bank file is the one field with no real-SAP equivalent: BELNR
already IS a stable document identity in SAP, so GL needs no extra tiebreak
column, but a bank statement's rows have no such global id. `seq` plays the
role a bank's own internal transaction sequence number would -- without it,
`reconcile.py` could not recover the exact (date, sort_key) order
`generator.build_dataset` used to assign final bank ids, and the ingested
and direct-load paths could disagree on ids even though every balance ties
out. See docs/addons/01-ingestion.md and docs/decisions.md.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from recon.generate.dataset import Dataset, GLEntryRecord
from recon.ingest.mapping import BUKRS, gl_id_to_belnr
from recon.models import BankTxn

BKPF_FIELDS = ["BUKRS", "BELNR", "GJAHR", "BUDAT", "XBLNR", "STBLG", "BKTXT"]
BSEG_FIELDS = ["BUKRS", "BELNR", "GJAHR", "BUZEI", "HKONT", "WRBTR", "SHKZG"]
BANK_FIELDS = [
    "seq",
    "date",
    "amount_cents",
    "reference",
    "description",
    "opening_balance_cents",
    "closing_balance_cents",
]


@dataclass
class ExportManifest:
    """What `write_export` actually wrote -- used by tests and by `recon
    export`'s printed summary. Paths are relative to the export directory.
    """

    bkpf_files: list[str] = field(default_factory=list)
    bseg_files: list[str] = field(default_factory=list)
    bank_files: list[str] = field(default_factory=list)


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8", newline="")


def bkpf_bseg_rows(
    entries: list[GLEntryRecord],
    *,
    extra_bad_bseg_row: bool = False,
    stblg_by_id: dict[str, str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Build the BKPF/BSEG rows for a set of GL entries. Shared by the core
    export and by `recon.ingest.messy`, which exports its synthetic
    reversed-document pair the same way (via `stblg_by_id`, mapping the
    reversal's gl id to the original's).

    `extra_bad_bseg_row`: appends one extra line to the *first* entry with a
    non-numeric WRBTR -- the "bad row" messy case. It is an extra line, not
    a replacement, so the entry's real lines still balance on their own and
    only the junk line is ever sent to `ingest_reject`.
    """
    stblg_by_id = stblg_by_id or {}
    bkpf_rows: list[dict] = []
    bseg_rows: list[dict] = []
    for entry in entries:
        belnr = gl_id_to_belnr(entry.id)
        gjahr = str(entry.date.year)
        stblg_id = stblg_by_id.get(entry.id)
        bkpf_rows.append(
            {
                "BUKRS": BUKRS,
                "BELNR": belnr,
                "GJAHR": gjahr,
                "BUDAT": entry.date.isoformat(),
                "XBLNR": entry.reference or "",
                "STBLG": gl_id_to_belnr(stblg_id) if stblg_id else "",
                "BKTXT": entry.memo,
            }
        )
        for buzei, line in enumerate(entry.lines, start=1):
            amount = line.debit_cents or line.credit_cents
            shkzg = "S" if line.debit_cents > 0 else "H"
            bseg_rows.append(
                {
                    "BUKRS": BUKRS,
                    "BELNR": belnr,
                    "GJAHR": gjahr,
                    "BUZEI": buzei,
                    "HKONT": line.account.value,
                    "WRBTR": amount,
                    "SHKZG": shkzg,
                }
            )

    if extra_bad_bseg_row and entries:
        belnr = gl_id_to_belnr(entries[0].id)
        gjahr = str(entries[0].date.year)
        next_buzei = len(entries[0].lines) + 1
        bseg_rows.append(
            {
                "BUKRS": BUKRS,
                "BELNR": belnr,
                "GJAHR": gjahr,
                "BUZEI": next_buzei,
                "HKONT": "1000",
                "WRBTR": "NOT-A-NUMBER",  # the bad row: clean.py rejects this, doc still balances
                "SHKZG": "S",
            }
        )

    return bkpf_rows, bseg_rows


def bank_rows_by_date(bank_txns: list[BankTxn], opening_cents: int) -> dict[str, list[dict]]:
    """One row list per calendar date, each row carrying that date's running
    opening/closing balance (repeated per row -- see module docstring on
    why there's no separate header/footer balance record).

    `bank_txns` must already be in final (date, sort_key) order -- `seq` is
    just its 1-based rank in that order, which is what lets `reconcile.py`
    recover the same order without ever seeing the sort_key itself.
    """
    by_date: dict[str, list[BankTxn]] = defaultdict(list)
    for txn in bank_txns:
        by_date[txn.date.isoformat()].append(txn)

    rows_by_date: dict[str, list[dict]] = {}
    running = opening_cents
    seq = 1
    for day in sorted(by_date):
        day_txns = by_date[day]
        day_opening = running
        day_rows = []
        for txn in day_txns:
            day_rows.append(
                {
                    "seq": seq,
                    "date": day,
                    "amount_cents": txn.amount_cents,
                    "reference": txn.reference or "",
                    "description": txn.description,
                }
            )
            running += txn.amount_cents
            seq += 1
        day_closing = running
        for row in day_rows:
            row["opening_balance_cents"] = day_opening
            row["closing_balance_cents"] = day_closing
        rows_by_date[day] = day_rows
    return rows_by_date


def write_export(ds: Dataset, out_dir: Path) -> ExportManifest:
    """Write the non-messy export: `BKPF.csv`, `BSEG.csv`, one
    `bank_YYYYMMDD.csv` per day. `recon.ingest.messy.add_messy_cases` adds
    to the same directory afterwards when `--messy` is passed.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = ExportManifest()

    bkpf_rows, bseg_rows = bkpf_bseg_rows(ds.gl_entries)
    write_csv(out_dir / "BKPF.csv", BKPF_FIELDS, bkpf_rows)
    write_csv(out_dir / "BSEG.csv", BSEG_FIELDS, bseg_rows)
    manifest.bkpf_files.append("BKPF.csv")
    manifest.bseg_files.append("BSEG.csv")

    rows_by_date = bank_rows_by_date(ds.bank_txns, ds.opening_cents)
    for day, rows in rows_by_date.items():
        filename = f"bank_{day.replace('-', '')}.csv"
        write_csv(out_dir / filename, BANK_FIELDS, rows)
        manifest.bank_files.append(filename)

    return manifest
