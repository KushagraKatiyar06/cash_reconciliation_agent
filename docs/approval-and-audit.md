# Journal entries, approval and audit log

## Validation (`recon/entries/validation.py`)

Shared by `propose_entry` (agent side) and posting (human side). Pure functions, raise
`EntryValidationError(reasons: list[str])`.

`validate_lines(lines)`:
- at least 2 lines; each line one-sided and > 0
- Σ debits == Σ credits
- every account is in `Account`
- at least one line on 1000 Cash (this is a cash reconciliation)

`validate_proposal_for_posting(conn, proposal)` = `validate_lines` plus:
- every evidence id exists in `bank_txn` or `gl_entry`
- `proposal.decision == 'pending'`
- no other proposal for the same `record_id` is already approved/posted
- the finding's category still has treatment `entry`

## Posting (`recon/entries/posting.py`)

```python
def post_proposal(conn, proposal_id: int, human: str, note: str) -> str:  # returns gl_entry id
```

- Refuses unless `human` starts with `human:`.
- Re-runs `validate_proposal_for_posting` (checks happen again at post time, not just at draft).
- In one transaction: insert `gl_entry` (`source='adjustment'`, `reference='ADJ-<proposal_id>'`,
  `proposal_id`, date = statement month end), insert `gl_line`s, update proposal
  (`decision='approved'`, `decided_by`, `decided_at`, `decision_note`, `posted_entry_id`),
  write audit rows for `decision` and `post`.
- `reject_proposal(conn, proposal_id, human, note)` — updates decision, writes audit. Nothing posts.
- `reverse_entry(conn, entry_id, human, note)` — creates a mirror entry with
  `reverses_entry_id`; the only way to "fix" a posted entry.

Only `recon/approve.py` imports this module.

## Approval CLI (`recon/approve.py`, wired in `cli.py`)

`recon approve --seed N [--user NAME]`
- `--user` defaults to the OS username; actor becomes `human:<name>`.
- For each pending proposal, render with `rich` side by side:
  - left: proposed entry lines (account code + name, Dr, Cr, totals)
  - middle: category, rationale, validation status (re-run now; show failures in red)
  - right: source records (the record + each evidence record, bank and GL, with dates/amounts/refs)
- Prompt: `[a]pprove / [r]eject / [s]kip`, then a required note for approve/reject.
- Non-interactive form for scripting by a person: `--id 3 --decision approve --note "..."`.
- Also lists open escalations read-only (a person resolves those outside the tool).

There is deliberately **no** `--approve-all`.

## Audit log (`recon/audit.py`)

```python
def log_event(conn, *, actor, action, inputs: dict, output: dict, run_id=None,
              model=None, prompt_version=None) -> None
```

- `time` = UTC ISO timestamp (audit time is real time; only generated *data* must be deterministic).
- Called for: generator summary, every match, every agent tool call (incl. errors), every
  proposal, every decision, every post, every report render.
- JSON-serialize with `sort_keys=True` so rows are diffable.
- Triggers make the table append-only (see `data-model.md`).

## Tests

- `test_validation.py`: balanced/unbalanced, zero line, two-sided line, unknown account, no cash
  line, missing evidence, already-posted record.
- `test_posting.py`: approve posts exactly one entry with correct lines; agent actor refused;
  reject posts nothing; approving twice fails; reverse creates mirror entry and leaves original
  untouched.
- `test_append_only.py`: UPDATE/DELETE on audit_log, gl_entry, gl_line all raise.
