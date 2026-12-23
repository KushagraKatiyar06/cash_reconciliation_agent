# Data model

SQLite, one file per seed: `data/runs/<seed>/recon.db`. Money in integer cents. Dates as ISO
`YYYY-MM-DD` text. JSON columns stored as text, parsed via Pydantic.

The spec's tables are the minimum; columns marked *(added)* are needed for clean design.

## IDs

- Bank: `B0001`…, GL: `G0001`…, proposals: integer autoincrement.
- Assign ids **after** sorting all records by (date, random tiebreak from the seeded RNG), so a
  planted record's id gives no hint that it is planted.

## Schema (`recon/db/schema.sql`)

```sql
CREATE TABLE run (                       -- (added) one row per pipeline/agent run
  run_id TEXT PRIMARY KEY, seed INTEGER, month TEXT, started_at TEXT,
  model TEXT, prompt_version TEXT
);

CREATE TABLE statement (
  month TEXT PRIMARY KEY, opening_cents INTEGER NOT NULL, ending_cents INTEGER NOT NULL
);

CREATE TABLE bank_txn (
  id TEXT PRIMARY KEY, date TEXT NOT NULL, amount_cents INTEGER NOT NULL,
  description TEXT NOT NULL, reference TEXT            -- NULL/'' = no reference
);

CREATE TABLE gl_entry (
  id TEXT PRIMARY KEY, date TEXT NOT NULL, memo TEXT NOT NULL, reference TEXT,
  status TEXT NOT NULL DEFAULT 'posted',               -- only 'posted' exists; never updated
  source TEXT NOT NULL DEFAULT 'ledger',               -- (added) 'opening' | 'ledger' | 'adjustment'
  proposal_id INTEGER REFERENCES proposal(id),         -- (added) set for adjustments
  reverses_entry_id TEXT REFERENCES gl_entry(id)       -- (added) for reversing entries
);

CREATE TABLE gl_line (
  entry_id TEXT NOT NULL REFERENCES gl_entry(id), line_no INTEGER NOT NULL,
  account TEXT NOT NULL, debit_cents INTEGER NOT NULL DEFAULT 0,
  credit_cents INTEGER NOT NULL DEFAULT 0,
  CHECK (debit_cents >= 0 AND credit_cents >= 0 AND (debit_cents = 0) <> (credit_cents = 0)),
  PRIMARY KEY (entry_id, line_no)
);

CREATE TABLE match (
  bank_id TEXT NOT NULL UNIQUE REFERENCES bank_txn(id),
  gl_entry_id TEXT NOT NULL UNIQUE REFERENCES gl_entry(id),   -- UNIQUE = matched only once
  rule TEXT NOT NULL,                                          -- 'rule1' | 'rule2' | 'agent'
  run_id TEXT
);

CREATE TABLE finding (                   -- (added) output of classify()
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, record_id TEXT NOT NULL,
  category TEXT NOT NULL, evidence TEXT NOT NULL,      -- JSON list of record ids
  rationale TEXT NOT NULL, created_at TEXT
);

CREATE TABLE proposal (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, record_id TEXT NOT NULL,
  category TEXT NOT NULL, evidence TEXT NOT NULL,      -- JSON list of record ids
  lines TEXT NOT NULL,                                 -- JSON list of JournalLine
  rationale TEXT NOT NULL,
  decision TEXT NOT NULL DEFAULT 'pending',            -- pending | approved | rejected
  decided_by TEXT, decided_at TEXT, decision_note TEXT,
  posted_entry_id TEXT REFERENCES gl_entry(id)
);

CREATE TABLE escalation (                -- (added) output of escalate()
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, record_id TEXT NOT NULL,
  reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT
);

CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, run_id TEXT,
  actor TEXT NOT NULL,          -- 'system:generator' | 'system:matcher' | 'agent:<model>' | 'human:<name>'
  action TEXT NOT NULL,         -- 'match' | 'tool_call' | 'proposal' | 'decision' | 'post' | ...
  inputs TEXT NOT NULL,         -- JSON
  output TEXT NOT NULL,         -- JSON
  model TEXT, prompt_version TEXT
);

-- Cash view used by matching and exceptions: one row per ledger entry touching Cash.
CREATE VIEW gl_cash AS
SELECT e.id AS entry_id, e.date, e.memo, e.reference, e.source,
       SUM(CASE WHEN l.account = '1000' THEN l.debit_cents - l.credit_cents ELSE 0 END) AS amount_cents
FROM gl_entry e JOIN gl_line l ON l.entry_id = e.id
GROUP BY e.id
HAVING SUM(CASE WHEN l.account = '1000' THEN 1 ELSE 0 END) > 0;

-- Append-only enforcement
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER gl_entry_no_update BEFORE UPDATE ON gl_entry BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;
CREATE TRIGGER gl_entry_no_delete BEFORE DELETE ON gl_entry BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;
CREATE TRIGGER gl_line_no_update  BEFORE UPDATE ON gl_line  BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;
CREATE TRIGGER gl_line_no_delete  BEFORE DELETE ON gl_line  BEGIN SELECT RAISE(ABORT, 'posted entries are immutable'); END;
```

Note: `gl_entry.proposal_id` is set at INSERT time by posting, so the immutability trigger
never blocks it. `proposal.posted_entry_id` *is* updated after posting — proposals are workflow
records, not ledger records, so updates are allowed (and audited).

## Pydantic models (`recon/models.py`)

```python
class JournalLine(BaseModel):
    account: Account
    debit_cents: int = 0
    credit_cents: int = 0
    # validator: exactly one side > 0, both >= 0

class BankTxn(BaseModel): id: str; date: date; amount_cents: int; description: str; reference: str | None
class GLCash(BaseModel):  entry_id: str; date: date; memo: str; reference: str | None; amount_cents: int
class Finding(BaseModel): record_id: str; category: Category; evidence: list[str]; rationale: str
class Proposal(BaseModel): id: int | None; record_id: str; category: Category; evidence: list[str];
                           lines: list[JournalLine]; rationale: str; decision: Decision; ...
class Escalation(BaseModel): record_id: str; reason: str
```

## Answer key (`data/keys/seed_<n>.json`, `recon/generate/answer_key.py`)

```json
{
  "seed": 4, "month": "2026-11",
  "clean_record_ids": ["B0001", "G0002", "..."],
  "collision_pairs": [{"bank_id": "B0107", "gl_entry_id": "G0110"}],
  "planted": [
    {"problem_id": "P01", "category": "book_amount_error", "treatment": "entry",
     "records": ["B0213", "G0219"], "amount_cents": 9000,
     "expected_lines": [{"account": "1000", "debit_cents": 9000, "credit_cents": 0},
                        {"account": "2000", "debit_cents": 0, "credit_cents": 9000}]}
  ]
}
```
