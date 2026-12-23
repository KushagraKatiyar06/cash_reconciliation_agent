"""The in-memory result of `build_dataset`: everything `load_dataset` needs to
populate the core tables directly, and everything `recon.ingest.exporters`
needs to write the same data out as SAP/bank-style files.

Splitting "build the data" from "load it into a database" (see
docs/addons/01-ingestion.md) means the direct-load path and the ingested
path both start from exactly one `Dataset`, so they cannot drift apart --
the ingestion add-on's done-when (loading files gives the same tables as
generating directly) falls out of this for free rather than needing to be
maintained by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_

from recon.generate.answer_key import AnswerKey
from recon.models import BankTxn, GLSource, JournalLine


@dataclass
class GLEntryRecord:
    """A fully-resolved GL entry (final id, not a draft's temp_id) -- what
    `load_dataset` inserts directly, and what `exporters.py` turns into one
    BKPF row + its BSEG rows. Includes the opening entry.
    """

    id: str
    date: date_
    memo: str
    reference: str | None
    lines: list[JournalLine]
    source: GLSource


@dataclass
class Dataset:
    """Pure, in-memory. No database, no file I/O -- see `build_dataset`."""

    seed: int
    month: str
    run_id: str
    started_at: str
    bank_txns: list[BankTxn]  # final ids, in final (date, sort_key) order
    gl_entries: list[GLEntryRecord]  # final ids, includes the opening entry
    opening_cents: int
    ending_cents: int
    answer_key: AnswerKey
