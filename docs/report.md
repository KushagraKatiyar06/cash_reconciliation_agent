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

open_items:            list[Item]   (every unmatched record not actually cancelled yet)
unexplained_difference_cents = adjusted_bank − adjusted_book
explained_by_open_items: bool        (difference == Σ open items' contributions)

posted_cash_balance_cents  (all posted entries incl. adjustments)
posting_crosscheck_ok: posted_cash_balance == adjusted_book_approved_only
```

Sign rules and category → side mapping: see `accounting.md` → "The proof". Items come from
findings (timing, bank errors) and proposals (book side). Book adjustment amount = Cash line
`debit − credit` of the proposal.

**`open_items` is computed per unmatched record, not per category.** A record is "resolved"
(excluded from `open_items`) only once an adjustment has actually been applied to it: a
timing/bank-error finding (already folded into `adjusted_bank`), or an entry-treatment finding
with a *pending or approved* proposal (already folded into `adjusted_book`) — in which case both
the finding's own record and its evidence are resolved together. Everything else — no finding at
all, a finding with no proposal yet, or a rejected proposal — stays open, with the record's own
generic contribution (`bank.amount_cents`, or `-gl.amount_cents` for a ledger record). This
matters because a record can be "covered" by a finding (the agent classified it) without being
resolved (no proposal exists yet) — caught live when a weaker model ran out of turns mid-run;
see `decisions.md`.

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
