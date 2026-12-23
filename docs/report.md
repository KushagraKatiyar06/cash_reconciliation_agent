# Reconciliation report and proof

`recon/report.py`:

```python
def compute_proof(conn) -> Proof          # pure computation, Pydantic model
def render_markdown(proof, summary) -> str
def write_report(conn, out_path) -> Proof # computes, renders, writes, audits
```

## Proof model

```
bank_ending_cents
deposits_in_transit:   list[Item]   (+)
outstanding_checks:    list[Item]   (−)
bank_errors:           list[Item]   (+ amount added back; bank_duplicate_charge)
adjusted_bank_cents

book_balance_cents     (cash GL, source in ('opening','ledger'))
book_adjustments:      list[Item with status pending|approved|rejected]
adjusted_book_cents    (book_balance + approved + pending adjustments; rejected excluded)
adjusted_book_approved_only_cents

open_items:            list[Item]   (unknown_bank_item, rejected adjustments, uncovered exceptions)
unexplained_difference_cents = adjusted_bank − adjusted_book
explained_by_open_items: bool        (difference == −Σ open unknown debits ± rejected)

posted_cash_balance_cents  (all posted entries incl. adjustments)
posting_crosscheck_ok: posted_cash_balance == adjusted_book_approved_only
```

Sign rules and category → side mapping: see `accounting.md` → "The proof". Items come from
findings (timing, bank errors) and proposals (book side). Book adjustment amount = Cash line
`debit − credit` of the proposal.

## Report contents (`data/runs/<seed>/report.md`)

1. Header: month, seed, run id, model, prompt version.
2. Matching summary: matched by rule1 / rule2 / agent, exceptions count.
3. The proof, laid out like the spec's formula, with every line item listed (id, date, desc, amount).
4. Result line: either "Adjusted bank equals adjusted book" or
   "Unexplained difference: $X — open items: ..." (never forced to zero).
5. Proposed entries table with status.
6. Escalations table.
7. Agent stats: turns, tokens, wall time.

Also print the proof block to the terminal at the end of `recon run` and `recon report`.

## Tests (`test_report.py`)

Build a fixture DB with one of each item type and known amounts; assert every proof number,
the difference equals −unknown debits, and the cross-check flips to OK after posting approved
proposals.
