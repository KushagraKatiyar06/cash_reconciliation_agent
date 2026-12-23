# Matching

SQL finds candidate pairs; Python applies a deterministic one-to-one assignment. That keeps the
rules readable in SQL while guaranteeing "each record can be matched only once".

Inputs: `bank_txn` and `gl_cash` where `source = 'ledger'` (opening and adjustment entries are
never matched).

## Rule 1 — reference + amount + date within 3 days

Candidates: `bank.reference = gl.reference` (both non-empty), `bank.amount_cents = gl.amount_cents`,
`abs(julianday(bank.date) - julianday(gl.date)) <= 3`.

Assignment (greedy, deterministic): order candidates by
`(date_gap ASC, bank_id ASC, gl_entry_id ASC)`; take a pair if neither side is already taken.

This is what makes the duplicate cases work: two GL rows for one bank row (payment booked twice)
or two bank rows for one GL row (bank charged twice) → one pair matches, the extra record stays
unmatched for the agent.

## Rule 2 — amount + date within 5 days, unique both ways, references don't conflict

Run only over records still unmatched after rule 1.

Candidates: same amount, `date_gap <= 5`, and references don't conflict
(`bank.ref` empty OR `gl.ref` empty OR equal).

Keep a candidate only if the bank row has exactly one GL candidate **and** that GL row has exactly
one bank candidate. Implement the counts in SQL (`COUNT(*) OVER (PARTITION BY bank_id)` and
`... PARTITION BY gl_entry_id`). No greedy step needed: survivors are already one-to-one.

## Rule 3 — everything else is an exception

`list_exceptions()` = unmatched bank rows + unmatched `gl_cash` rows with `source='ledger'`.

## Files

- `recon/matching/match.sql` — two named queries (`-- name: rule1_candidates`,
  `-- name: rule2_candidates`). Load with a tiny parser in `matcher.py` that splits on
  `-- name:` markers.
- `recon/matching/matcher.py`
  - `run_matching(conn, run_id) -> MatchSummary` (counts per rule, exception counts)
  - Writes `match` rows and one `audit_log` row per match (`actor='system:matcher'`,
    `action='match'`, inputs = both ids + rule, output = {}).

## Tests (`tests/test_matching.py`), hand-built fixtures

- Rule 1 matches with date gap 0 and 3; does not match at gap 4.
- Rule 1 does not match when amounts differ by 1 cent.
- Rule 1 duplicate GL: two candidates → exactly one match, lower-gap / lower-id one wins.
- Rule 2 matches blank-reference pair at gap 5; not at gap 6.
- Rule 2 refuses when two GL candidates exist for one bank row (and vice versa).
- Rule 2 refuses when references conflict (`A` vs `B`).
- No record appears in two matches (assert via UNIQUE and via counts).
- Opening-balance entry is never matched.
- Integration: `generate(seed=1)` then match → the set of unmatched ids equals exactly the planted
  records that should remain unmatched (per `accounting.md`) plus the collision pairs.
  **This is the Day-1 checkpoint.**
