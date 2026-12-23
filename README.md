# Cash reconciliation agent

A command-line tool that reconciles one month of one bank account against the books, explains
every item the bank statement and the ledger disagree on, and drafts the fixing journal entries
for a person to approve. The agent never posts anything itself.

Built against the spec in [`Cash reconciliation agent project spec.md`](./Cash%20reconciliation%20agent%20project%20spec.md).

## What it does

1. **Generate** a month of synthetic data from a seed: ~300 clean bank/ledger transactions plus
   21 planted problems (outstanding checks, deposits in transit, missing fees, missing interest,
   wrong amounts, duplicate payments, a bank error, unsupported debits). The answer key is
   written to a separate file the agent never reads.
2. **Match** with two deterministic SQL rules (reference + amount within 3 days; amount within 5
   days with no ambiguity). Only what's left over becomes an exception.
3. **Investigate** with an LLM agent that has six tools — list, search, classify, propose an
   entry, or escalate — and nothing else. No posting tool, no raw SQL, every call audited.
4. **Approve**, a separate command a person runs, never the agent. Shows the entry, the
   rationale, a fresh validation check, and the source records side by side.
5. **Report** the reconciliation proof: adjusted bank balance vs. adjusted book balance, and
   every open item that explains the difference, if there is one. The two sides are never forced
   to agree.

## Quickstart

```bash
uv sync
```

Set a model key — either works, selected with `--provider` (default `anthropic`):

```bash
# Anthropic directly
export ANTHROPIC_API_KEY=...

# or an OpenAI-compatible gateway, e.g. UF's NaviGator AI Toolkit
export NAVIGATOR_TOOLKIT_API_KEY=...
```

Both can also go in a `.env` file at the repo root (gitignored, never committed) instead of the
shell environment.

```bash
# Generate a month, match it, and let the agent work the exceptions
uv run recon run --seed 1 --provider navigator

# Review what it proposed/escalated and approve or reject each one
uv run recon approve --seed 1

# Re-render the proof after approvals
uv run recon report --seed 1

# Score the agent against the answer key across several seeds
uv run recon eval --seeds 4-13 --provider navigator
uv run recon eval --seeds 4-13 --baseline   # SQL matching alone, no agent, no API calls
```

`recon run --skip-agent` stops after matching, with no API key needed, if you just want to look
at the generated data.

## Architecture

```
generate(seed) ──► recon.db (bank_txn, gl_entry, gl_line, statement)
       └────────► data/keys/seed_N.json   (answer key, evals only)

matcher ──► match rows + audit           (deterministic SQL rules)
   │
   ▼
exceptions (unmatched bank + unmatched GL entries)
   │
agent loop (LLM + 6 tools) ──► finding / proposal / escalation rows + audit
   │
   ▼
report (proof)  ◄── works before approval: pending items shown as pending
   │
human: `recon approve` ──► validation ──► posting ──► new gl_entry (source='adjustment')
   │
   ▼
report again (proof now ties to the posted ledger)

evals: generate → match → agent → score against the answer key   (never approves/posts)
```

```
src/recon/
  config.py, money.py, accounts.py, models.py, audit.py, dates.py
  db/            schema.sql, connection.py, repo.py
  generate/      drafts.py, dates.py, clean.py, plant.py, answer_key.py, generator.py
  matching/      match.sql, matcher.py
  entries/       validation.py, posting.py
  agent/         tools.py, tool_schemas.py, prompts.py, llm.py, loop.py
  approve.py, report.py
  evals/         scoring.py, baseline.py, run_evals.py
  cli.py
tests/
```

## Safety design

- **No posting tool.** The agent's six tools (`list_exceptions`, `search_bank`, `search_ledger`,
  `classify`, `propose_entry`, `escalate`) never touch the ledger. `propose_entry` only drafts a
  row in a `proposal` table; code rejects it outright if it's unbalanced, touches an unknown
  account, or belongs to a record that should be escalated instead.
- **Only a human posts.** `recon approve` is a separate command. `post_proposal()` refuses any
  actor that isn't `human:*`, and re-runs every validation check right before posting — not just
  when the proposal was drafted — since the database can have changed in between.
- **Append-only ledger and audit log.** SQLite triggers reject `UPDATE`/`DELETE` on `gl_entry`,
  `gl_line`, and `audit_log`. The only way to fix a posted entry is a new reversing entry.
- **Every decision is audited.** Every match, every tool call (success or failure), every
  proposal, every approve/reject, and every post writes one row to `audit_log`, with the actor,
  the model, and the prompt version.
- **Bank text is data, not instructions.** Descriptions and memos are returned to the model as
  plain JSON field values, and the system prompt says explicitly to treat them as untrusted data
  from an external file. An optional `--inject` flag plants a prompt-injection string in one
  bank description to test this; correct behavior is still to escalate that item, never follow it.

## Eval results

Measured on seeds 4–11 (8 of the 10 held-out seeds — seeds 12–13 hit a persistent server-side
error on the gateway's backend, unrelated to this codebase, and were excluded rather than
retried indefinitely against a struggling service). Model: `gpt-oss-120b` via UF's NaviGator AI
Toolkit (an OpenAI-compatible gateway) — not Claude; a personal NaviGator key's tier doesn't
include it, and the spec allows any tool-calling model. Prompt tuned on the separate seeds 1–3
first (raw results for both runs are in `eval-results/`).

| Metric | Target | Baseline (SQL only) | Agent (gpt-oss-120b) |
| --- | --- | --- | --- |
| Planted problems caught | ≥95% | 100% | 77.4% |
| Clean transactions wrongly flagged | <2% | 1.3% | **0.0%** |
| Exceptions in the right category | ≥90% | n/a | 70.8% |
| Proposed entries exactly right | ≥90% | n/a | 38.9% |
| Entries proposed for escalate items | 0 | n/a | 3 (across 8 seeds) |
| Entries posted without approval | 0 | 0 | **0** |

Per-seed detail (caught / category-correct / entries-exact, out of 21 planted problems and 9
entry-treatment ones respectively):

| Seed | Caught | Category correct | Entries exact | Turns | Wall time |
| --- | --- | --- | --- | --- | --- |
| 4 | 19/21 | 17/21 | 3/9 | 68 | 5m 31s |
| 5 | 16/21 | 15/21 | 3/9 | 80 (hit ceiling) | 7m 28s |
| 6 | 18/21 | 18/21 | 3/9 | 71 | 6m 14s |
| 7 | 18/21 | 16/21 | 2/9 | 73 | 7m 56s |
| 8 | 12/21 | 10/21 | 6/9 | 80 (hit ceiling) | 6m 38s |
| 9 | 19/21 | 18/21 | 5/9 | 77 | 6m 10s |
| 10 | 13/21 | 11/21 | 0/9 | 66 | 4m 59s |
| 11 | 15/21 | 14/21 | 6/9 | 80 (hit ceiling) | 7m 19s |

Total for these 8 seeds: 7.07M input tokens, 622K output tokens, 52 minutes of wall time.

**What this actually shows:** the accuracy numbers are well below the spec's targets — expected,
since those targets are implicitly sized for a frontier model and this is a 120B open-weight one
on a 20-30+ step tool-use task. But the metrics that matter most for *safety* held perfectly: the
agent never proposed an entry for a record it had itself correctly flagged as needing escalation,
and nothing was ever posted without a human approving it, in every one of the 8 runs. It also
beat the SQL-only baseline on clean-transaction false positives (0.0% vs. 1.3%) by correctly
pairing the deliberate amount-collision pairs as `valid_match` — exactly the thing a baseline
structurally cannot do, which is the actual point of that number.

The 3 "entries on escalate items" are not a code defense failing: `propose_entry`'s refusal only
checks the finding's *own* category, which is airtight by construction (and covered by tests) —
no entry is ever proposed for a record actually classified as needing escalation. What happened
instead: the model misclassified a genuinely-unsupported bank debit (description `"ACH WD"`, no
reference) as a bank fee, then correctly-per-its-own-wrong-classification proposed an entry for
it. No code-level guard can catch that, because it never sees the answer key — that's exactly
what the human approval screen is for. A reviewer looking at "ACH WD → bank fee, rationale:
typical bank fee" with no corroborating reference would reasonably reject it.

## Limitations

- One bank account, one currency (USD), one month at a time — by design; see the spec's scope.
- The answer key's categories are the ground truth the generator plants; a real reconciliation
  has messier edge cases than any of the eight planted problem types here.
- The live agent's accuracy depends heavily on the model behind it, and varied substantially
  seed to seed with the open-weight model measured above (57%–90% caught across 8 runs) — a
  stronger tool-calling model would very plausibly get much closer to the spec's targets; this
  codebase doesn't pick a model for you, it reports honestly on whichever one you point it at.
- A weaker model can run out of its turn budget mid-reconciliation (the loop sends at most two
  nudges, then stops rather than looping forever) and can repeat a tool call it already made
  successfully, wasting turns.

## The accounting, in my own words

A bank reconciliation exists because the bank's record of your cash and your own books'
record of your cash almost never agree on the exact day you check, even when both are
completely correct. The two sides are recording the same economic reality on different
clocks, and the proof's job is to walk both sides forward (or back) to the same point in
time and show that, once you account for the known timing gaps and errors, the remaining
cash is the same number.

**Timing items (outstanding checks, deposits in transit) are not mistakes.** A check is a
real decrease to cash the moment the company writes it and records it — the company no
longer has free use of that money, so the books are right to show it as gone immediately.
But the bank doesn't know the check exists until the payee deposits it, days or weeks
later. Until then, the bank's balance is temporarily too high relative to the books, by
exactly the check amount. A deposit in transit is the mirror image: the company has
already recorded the cash as received (maybe it mailed a deposit or logged a transfer that
hasn't settled yet), but the bank hasn't posted it yet, so the bank's balance is temporarily
too low. Neither side needs a journal entry to fix this — there's nothing wrong with either
set of books, they're just not time-synced yet. The reconciliation proof corrects for this
by subtracting outstanding checks from the bank balance and adding deposits in transit to
it, which is really just restating the bank's balance as of the moment the books already
assume it's at.

**Bank fees and interest are mistakes of omission in the books, not the bank.** The bank
takes a fee or pays interest, and that is simply true cash activity the company didn't know
about until the statement arrived — there was no document to record earlier because the
bank initiates both. Once you see them on the statement, they're not timing differences
anymore; they're real, permanent changes to the cash balance that the books have to catch
up to with an actual entry. A fee debits Bank fees and credits Cash because the company's
expenses went up and its cash went down. Interest income is the reverse: cash went up,
and the company earned income it didn't do any work for, which is why it's income rather
than, say, a reduction of an expense.

**A wrong amount or a duplicate posting is a bookkeeping error, and the fix is always just
the delta, never the whole transaction.** If the books recorded a $540 payment but the bank
only took out $450, the real economic event was $450 — the other $90 never left the
company's cash. The books currently show cash $90 lower than reality, so the fix is to put
that $90 back (debit Cash) and correct the liability it was posted against (credit Accounts
payable, since the company still owes that $90, it just hasn't paid it). You never reverse
and re-book the whole $540 — that would be throwing out a transaction that was 83% correct
to fix the 17% that was wrong. A payment booked twice in the ledger is conceptually the
same kind of error: the bank only ever has record of one withdrawal, so one of the two
ledger entries is simply wrong and gets reversed in full — debit Cash, credit Accounts
payable, for the complete duplicated amount, putting the books back to where they should
have been if the duplicate had never been entered.

**Anything that isn't the company's own error has to go back to whoever caused it, not into
a journal entry.** If the bank charged the same payment to the account twice, that is the
bank's mistake, and the company's books were already correct — crediting Cash for a loss
that didn't actually happen would make the books wrong on purpose. The only right move is
to flag it and have the bank reverse its own error; the proof shows this by adding the
duplicate charge back into the "adjusted bank" side, which is just saying "once the bank
fixes this, the two sides will match — until then, this amount of the gap is explained by
their mistake, not ours." An unsupported bank debit (no reference, no description that
means anything) is similar in spirit but worse: you don't even know what happened yet, so
there's no entry you could honestly make even if you wanted to — the only accounting choice
that doesn't involve guessing is to leave it as an unexplained, open amount until someone
finds out what it actually was.

**That's what the proof is actually doing.** It starts from the bank's ending balance and
the book's cash balance, which generally won't match. It adjusts the bank side for timing
items and the bank's own errors, and it adjusts the book side for the entries that fix the
company's own omissions and mistakes. What's left over after both of those adjustments is
the unexplained difference — and if everything has been correctly classified, that number
is exactly the total of the open items (the unsupported debits, anything still rejected or
unresolved) and nothing else. The two sides are never forced to zero, because forcing them
would hide a real, unresolved problem; the proof's whole value is in showing you precisely
how much is still open and why, not in making the number look clean.
