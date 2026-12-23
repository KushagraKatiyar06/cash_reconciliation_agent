# Add-on 1 — SAP-style ingestion pipeline

Goal: the generator writes export-shaped files; a layered pipeline loads them into the core
tables. Core matching/agent/report code must not change — ingestion just becomes a new way to
populate `bank_txn`, `gl_entry`, `gl_line`, `statement`.

## New modules

```
recon/ingest/
  exporters.py     # core records -> BKPF.csv, BSEG.csv, bank_YYYYMMDD.csv (+ messy cases)
  raw.py           # load files as-is into raw_* tables with filename, file_hash, loaded_at
  clean.py         # types, header-line join, sign (S=debit, H=credit), rejects table
  reconcile.py     # cleaned -> bank_txn / gl_entry / gl_line / statement
  checks.py        # stop-the-run checks; raise IngestionHalt(reason)
  pipeline.py      # run_ingestion(files_dir, conn) orchestrates layers
```

## Mappings

- BKPF: BUKRS (company, fixed `1000`), BELNR (doc no → `gl_entry.id`), GJAHR (year), BUDAT
  (posting date), XBLNR (reference), STBLG (reversal doc no; non-empty = reversed).
- BSEG: BUZEI (line no), HKONT (account), WRBTR (amount, positive), SHKZG (`S` debit / `H` credit).
- Bank daily file: value date, signed amount, reference, description, opening, closing.
  Statement month opening = first file opening; ending = last file closing.

## Messy cases (generator flag `--messy`)

- Same bank file delivered twice → dedupe by file hash at raw layer (second load is a no-op, logged).
- Late entry: a BKPF doc with BUDAT in month but delivered in a later file batch → still loaded.
- Reversed document: original + reversal doc (STBLG links) → both loaded; net zero; neither
  should produce an exception (exclude reversed pairs from matching or let them net out — record choice in decisions.md).
- Bad row (non-numeric WRBTR or unknown SHKZG) → `rejects` table with reason; run continues.

## Halt conditions

- A document's debits ≠ credits after cleaning.
- A bank file's opening ≠ previous file's closing, or opening + Σ amounts ≠ closing.
- Row/amount totals differ between raw → cleaned → reconciliation (excluding rejects, which are
  counted explicitly).

## Done when

Loading the same files twice yields identical tables (test: load, snapshot all tables, load
again, compare). Plus: matching results on ingested data equal matching results on directly
generated data for the same seed.
