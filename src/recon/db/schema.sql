-- SQLite schema for the cash reconciliation agent.
-- See docs/data-model.md for the full rationale behind each table and column.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS run (
  run_id TEXT PRIMARY KEY,
  seed INTEGER NOT NULL,
  month TEXT NOT NULL,
  started_at TEXT NOT NULL,
  model TEXT,
  prompt_version TEXT
);

CREATE TABLE IF NOT EXISTS statement (
  month TEXT PRIMARY KEY,
  opening_cents INTEGER NOT NULL,
  ending_cents INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_txn (
  id TEXT PRIMARY KEY,
  date TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  description TEXT NOT NULL,
  reference TEXT
);

CREATE TABLE IF NOT EXISTS gl_entry (
  id TEXT PRIMARY KEY,
  date TEXT NOT NULL,
  memo TEXT NOT NULL,
  reference TEXT,
  status TEXT NOT NULL DEFAULT 'posted',
  source TEXT NOT NULL DEFAULT 'ledger',               -- 'opening' | 'ledger' | 'adjustment'
  proposal_id INTEGER REFERENCES proposal (id),
  reverses_entry_id TEXT REFERENCES gl_entry (id)
);

CREATE TABLE IF NOT EXISTS gl_line (
  entry_id TEXT NOT NULL REFERENCES gl_entry (id),
  line_no INTEGER NOT NULL,
  account TEXT NOT NULL,
  debit_cents INTEGER NOT NULL DEFAULT 0,
  credit_cents INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (entry_id, line_no),
  CHECK (debit_cents >= 0 AND credit_cents >= 0 AND (debit_cents = 0) <> (credit_cents = 0))
);

CREATE TABLE IF NOT EXISTS match (
  bank_id TEXT NOT NULL UNIQUE REFERENCES bank_txn (id),
  gl_entry_id TEXT NOT NULL UNIQUE REFERENCES gl_entry (id),
  rule TEXT NOT NULL,                                  -- 'rule1' | 'rule2' | 'agent'
  run_id TEXT
);

CREATE TABLE IF NOT EXISTS finding (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  record_id TEXT NOT NULL,
  category TEXT NOT NULL,
  evidence TEXT NOT NULL,                              -- JSON list of record ids
  rationale TEXT NOT NULL,
  created_at TEXT
);

CREATE TABLE IF NOT EXISTS proposal (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  record_id TEXT NOT NULL,
  category TEXT NOT NULL,
  evidence TEXT NOT NULL,                              -- JSON list of record ids
  lines TEXT NOT NULL,                                 -- JSON list of JournalLine
  rationale TEXT NOT NULL,
  decision TEXT NOT NULL DEFAULT 'pending',             -- pending | approved | rejected
  decided_by TEXT,
  decided_at TEXT,
  decision_note TEXT,
  posted_entry_id TEXT REFERENCES gl_entry (id)
);

CREATE TABLE IF NOT EXISTS escalation (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  record_id TEXT NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  created_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  time TEXT NOT NULL,
  run_id TEXT,
  actor TEXT NOT NULL,          -- 'system:generator' | 'system:matcher' | 'agent:<model>' | 'human:<name>'
  action TEXT NOT NULL,         -- 'match' | 'tool_call' | 'proposal' | 'decision' | 'post' | ...
  inputs TEXT NOT NULL,         -- JSON
  output TEXT NOT NULL,         -- JSON
  model TEXT,
  prompt_version TEXT
);

-- One row per ledger entry that has a line touching Cash (1000), with that
-- line's net cash effect precomputed. Matching and exception-listing both
-- read through this view instead of joining gl_entry/gl_line by hand.
--
-- A reversed document and its reversal (gl_entry.reverses_entry_id) are both
-- excluded: their net cash effect is zero by construction, so including both
-- or excluding both leaves every SUM() in report.py unchanged, but excluding
-- them means a reversal never shows up as a brand-new unexplained exception
-- -- see docs/decisions.md, add-on 1 (ingestion's "reversed document" messy
-- case is what first required this; it also improves the core "fix a mistake
-- with a reversing entry" flow in entries.posting.reverse_entry the same way).
CREATE VIEW IF NOT EXISTS gl_cash AS
SELECT
  e.id AS entry_id,
  e.date AS date,
  e.memo AS memo,
  e.reference AS reference,
  e.source AS source,
  SUM(CASE WHEN l.account = '1000' THEN l.debit_cents - l.credit_cents ELSE 0 END) AS amount_cents
FROM gl_entry e
JOIN gl_line l ON l.entry_id = e.id
WHERE e.reverses_entry_id IS NULL
  AND e.id NOT IN (
    SELECT reverses_entry_id FROM gl_entry WHERE reverses_entry_id IS NOT NULL
  )
GROUP BY e.id
HAVING SUM(CASE WHEN l.account = '1000' THEN 1 ELSE 0 END) > 0;

-- Append-only enforcement: audit_log and the posted ledger are never edited
-- or deleted. Corrections are new reversing entries (see docs/approval-and-audit.md).
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TRIGGER IF NOT EXISTS gl_entry_no_update BEFORE UPDATE ON gl_entry
BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;

CREATE TRIGGER IF NOT EXISTS gl_entry_no_delete BEFORE DELETE ON gl_entry
BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;

CREATE TRIGGER IF NOT EXISTS gl_line_no_update BEFORE UPDATE ON gl_line
BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;

CREATE TRIGGER IF NOT EXISTS gl_line_no_delete BEFORE DELETE ON gl_line
BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;

-- ===========================================================================
-- Add-on 1: SAP-style ingestion (docs/addons/01-ingestion.md). Three layers:
-- raw (files as received, verbatim text), clean (typed, sign applied, header
-- joined to lines, bad rows pulled into ingest_reject), and reconciliation
-- (bank_txn/gl_entry/gl_line/statement -- the same core tables everything
-- else reads). Nothing outside recon/ingest/ reads these tables.
-- ===========================================================================

CREATE TABLE IF NOT EXISTS raw_file (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT NOT NULL,
  kind TEXT NOT NULL,            -- 'bkpf' | 'bseg' | 'bank'
  sha256 TEXT NOT NULL UNIQUE,    -- dedupe key: identical content is a no-op, whatever it's named
  loaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_bkpf (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_file INTEGER NOT NULL REFERENCES raw_file (id),
  row_no INTEGER NOT NULL,
  bukrs TEXT, belnr TEXT, gjahr TEXT, budat TEXT, xblnr TEXT, stblg TEXT, bktxt TEXT
);

CREATE TABLE IF NOT EXISTS raw_bseg (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_file INTEGER NOT NULL REFERENCES raw_file (id),
  row_no INTEGER NOT NULL,
  bukrs TEXT, belnr TEXT, gjahr TEXT, buzei TEXT, hkont TEXT, wrbtr TEXT, shkzg TEXT
);

CREATE TABLE IF NOT EXISTS raw_bank (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_file INTEGER NOT NULL REFERENCES raw_file (id),
  row_no INTEGER NOT NULL,
  seq TEXT, txn_date TEXT, amount_cents TEXT, reference TEXT, description TEXT,
  opening_balance_cents TEXT, closing_balance_cents TEXT
);

-- Cleaned doc lines: one row per BSEG line successfully joined to its BKPF
-- header, typed, with SHKZG's sign already applied to a single signed amount
-- (S = debit = positive, H = credit = negative -- docs/addons/01-ingestion.md).
CREATE TABLE IF NOT EXISTS clean_doc_line (
  belnr TEXT NOT NULL,
  gjahr TEXT NOT NULL,
  buzei INTEGER NOT NULL,
  bukrs TEXT NOT NULL,
  budat TEXT NOT NULL,
  xblnr TEXT,
  stblg TEXT,
  bktxt TEXT NOT NULL,
  hkont TEXT NOT NULL,
  signed_amount_cents INTEGER NOT NULL,  -- +debit / -credit, see above
  PRIMARY KEY (belnr, gjahr, buzei)
);

CREATE TABLE IF NOT EXISTS clean_bank (
  seq INTEGER PRIMARY KEY,
  txn_date TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  reference TEXT,
  description TEXT NOT NULL,
  opening_balance_cents INTEGER NOT NULL,
  closing_balance_cents INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_reject (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_file INTEGER REFERENCES raw_file (id),
  layer TEXT NOT NULL,      -- 'clean' | 'reconcile'
  row_no INTEGER,
  raw TEXT NOT NULL,        -- JSON of the offending raw row
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);
