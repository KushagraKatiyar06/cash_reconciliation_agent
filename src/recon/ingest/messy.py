"""The four "messy" test cases from docs/addons/01-ingestion.md, added to an
already-written export directory (`exporters.write_export`) when `--messy`
is passed. Called with the *same* `random.Random(seed)` instance
`generate.build_dataset` was given, continuing that one seeded stream
(CLAUDE.md "all generated data comes from one seeded random.Random") -- so
running with `--messy` can only add extra files; it never changes the core
dataset or the answer key those core files encode.

- **Duplicate bank file:** an exact byte-for-byte copy of one day's bank file
  under a different name. `raw.load_file` dedupes by content hash, not
  filename, so loading both is a logged no-op the second time.
- **Late entry:** one GL document is pulled out of `BKPF.csv`/`BSEG.csv` and
  written to its own `BKPF_late.csv`/`BSEG_late.csv` instead, standing in for
  a document that arrived in a later delivery batch.
- **Reversed document:** a synthetic original + reversal pair, linked by
  STBLG, written to their own files. Its net cash effect is zero and the
  core `gl_cash` view (docs/decisions.md) excludes both legs, so neither
  becomes a false exception.
- **Bad row:** one extra BSEG line with a non-numeric WRBTR, attached to the
  opening entry (`remaining[0]` is always the opening entry -- see below).
  `clean.py` rejects it; the opening entry's two real lines still balance.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from recon.accounts import Account
from recon.dates import month_bounds
from recon.generate.dataset import Dataset, GLEntryRecord
from recon.ingest.exporters import BKPF_FIELDS, BSEG_FIELDS, bkpf_bseg_rows, write_csv
from recon.ingest.mapping import belnr_to_gl_id
from recon.models import GLSource, JournalLine

# Base BELNR for the synthetic reversed-document pair: deliberately outside
# the 4-digit id space `generate._assign_ids` ever produces, so it can never
# collide with a real generated entry (see docs/decisions.md).
_REVERSAL_BELNR_BASE = 9_000_000_000


@dataclass
class MessyManifest:
    duplicated_bank_file: str | None = None
    late_entry_gl_id: str | None = None
    late_entry_files: list[str] = field(default_factory=list)
    reversed_pair_ids: tuple[str, str] | None = None
    bad_row_attached_to: str | None = None


def _duplicate_a_bank_file(out_dir: Path, rng: random.Random, manifest: MessyManifest) -> None:
    bank_files = sorted(out_dir.glob("bank_*.csv"))
    if not bank_files:
        return
    chosen = rng.choice(bank_files)
    dup_path = chosen.with_name(chosen.stem + "_resend.csv")
    dup_path.write_bytes(chosen.read_bytes())
    manifest.duplicated_bank_file = chosen.name


def _split_late_entry_and_bad_row(
    ds: Dataset, out_dir: Path, rng: random.Random, manifest: MessyManifest
) -> None:
    candidates = [e for e in ds.gl_entries if e.id != "G0000"]
    if not candidates:
        return
    late_entry = rng.choice(candidates)
    remaining = [e for e in ds.gl_entries if e.id != late_entry.id]

    # remaining[0] is always the opening entry: it's never a `candidates`
    # member, so it's never the one pulled out above.
    bkpf_rows, bseg_rows = bkpf_bseg_rows(remaining, extra_bad_bseg_row=True)
    write_csv(out_dir / "BKPF.csv", BKPF_FIELDS, bkpf_rows)
    write_csv(out_dir / "BSEG.csv", BSEG_FIELDS, bseg_rows)
    manifest.bad_row_attached_to = remaining[0].id

    late_bkpf, late_bseg = bkpf_bseg_rows([late_entry])
    write_csv(out_dir / "BKPF_late.csv", BKPF_FIELDS, late_bkpf)
    write_csv(out_dir / "BSEG_late.csv", BSEG_FIELDS, late_bseg)
    manifest.late_entry_gl_id = late_entry.id
    manifest.late_entry_files = ["BKPF_late.csv", "BSEG_late.csv"]


def _add_reversed_document_pair(
    ds: Dataset, out_dir: Path, rng: random.Random, manifest: MessyManifest
) -> None:
    start, end = month_bounds(ds.month)
    gl_date = start + timedelta(days=rng.randint(0, (end - start).days))
    rev_date = min(gl_date + timedelta(days=1), end)
    amount = rng.randint(1500, 500_000)
    ref = f"PO-{rng.randint(10000, 99999)}"

    original_id = belnr_to_gl_id(str(_REVERSAL_BELNR_BASE + 1))
    reversal_id = belnr_to_gl_id(str(_REVERSAL_BELNR_BASE + 2))

    original = GLEntryRecord(
        id=original_id,
        date=gl_date,
        memo="ACH DEBIT VENDOR PAYMENT",
        reference=ref,
        lines=[
            JournalLine(account=Account.ACCOUNTS_PAYABLE, debit_cents=amount),
            JournalLine(account=Account.CASH, credit_cents=amount),
        ],
        source=GLSource.LEDGER,
    )
    reversal = GLEntryRecord(
        id=reversal_id,
        date=rev_date,
        memo=f"Reversal of {original_id}",
        reference=ref,
        lines=[
            JournalLine(account=Account.CASH, debit_cents=amount),
            JournalLine(account=Account.ACCOUNTS_PAYABLE, credit_cents=amount),
        ],
        source=GLSource.LEDGER,
    )
    bkpf_rows, bseg_rows = bkpf_bseg_rows(
        [original, reversal], stblg_by_id={reversal.id: original.id}
    )
    write_csv(out_dir / "BKPF_reversed.csv", BKPF_FIELDS, bkpf_rows)
    write_csv(out_dir / "BSEG_reversed.csv", BSEG_FIELDS, bseg_rows)
    manifest.reversed_pair_ids = (original_id, reversal_id)


def add_messy_cases(ds: Dataset, out_dir: Path, rng: random.Random) -> MessyManifest:
    """Mutates `out_dir` (already populated by `exporters.write_export`),
    adding/rewriting files for all four messy cases. `rng` must be the same
    instance passed to `generate.build_dataset(rng=...)` for this seed.
    """
    manifest = MessyManifest()
    _duplicate_a_bank_file(out_dir, rng, manifest)
    _split_late_entry_and_bad_row(ds, out_dir, rng, manifest)
    _add_reversed_document_pair(ds, out_dir, rng, manifest)
    return manifest
