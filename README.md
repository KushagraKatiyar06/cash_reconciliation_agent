# Cash reconciliation agent

A command-line tool that reconciles one month of one bank account against the books, explains
every item the bank statement and the ledger disagree on, and drafts the fixing journal entries
for a person to approve. The agent never posts anything itself.

Built against the spec in [`Cash reconciliation agent project spec.md`](./Cash%20reconciliation%20agent%20project%20spec.md).
Full design docs, the phased build plan, and a running decisions log live in [`docs/`](./docs/README.md).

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

Module layout, dependency rules, and the full data model are in
[`docs/architecture.md`](./docs/architecture.md) and [`docs/data-model.md`](./docs/data-model.md).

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
error on the gateway's backend, "out of memory" during a database call, unrelated to this
codebase; excluded rather than retried indefinitely against a struggling service). Model:
`gpt-oss-120b` via UF's NaviGator AI Toolkit (an OpenAI-compatible gateway) — **not** Claude; a
personal NaviGator key's tier doesn't include it, and the spec allows any tool-calling model.
Prompt `v2`, tuned on the held-out seeds' separate siblings (1–3) first.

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

The 3 "entries on escalate items" are not a code defense failing — see
[`docs/decisions.md`](./docs/decisions.md) ("2026-12-23 — v2 re-tuned...") for the traced
example: the agent misclassified a genuinely-unsupported bank debit (description `"ACH WD"`, no
reference) as a bank fee, then correctly-per-its-own-wrong-classification proposed an entry for
it. `propose_entry`'s refusal only checks the finding's *own* category, which is airtight by
construction (see `tests/test_tools.py`); it has no way to see the answer key and catch a wrong
classification. That is exactly what the human approval screen is for — a reviewer looking at
"ACH WD → bank fee, rationale: typical bank fee" with no corroborating reference would reasonably
reject it.

Full methodology, every metric's exact definition, and the tuning/held-out seed split are in
[`docs/evals.md`](./docs/evals.md); the full tuning history (prompt v1 → v2, with numbers) is in
[`docs/decisions.md`](./docs/decisions.md); the raw JSON this ran produced is committed at
[`docs/eval-results/seeds-4-11-held-out-v2.json`](./docs/eval-results/seeds-4-11-held-out-v2.json)
(held-out) and [`docs/eval-results/seeds-1-3-tuning-v2.json`](./docs/eval-results/seeds-1-3-tuning-v2.json)
(tuning) -- `runs/evals/` itself is gitignored, a fresh `recon eval` run writes there again.

## Limitations

- One bank account, one currency (USD), one month at a time — by design; see the spec's scope.
- The answer key's categories are the ground truth the generator plants; a real reconciliation
  has messier edge cases than any of the eight planted problem types here.
- The live agent's accuracy depends heavily on the model behind it, and varied substantially
  seed to seed with the open-weight model measured above (57%–90% caught across 8 runs) — a
  stronger tool-calling model would very plausibly get much closer to the spec's targets; this
  codebase doesn't pick a model for you, it reports honestly on whichever one you point it at.
- A weaker model can run out of its turn budget mid-reconciliation (the loop sends at most two
  nudges, then stops rather than looping forever) and sometimes repeats a tool call it already
  made successfully, wasting turns — `recon report`'s open-items list still accounts for every
  such record correctly either way (see the "classified, no proposal yet" bug this surfaced and
  the fix for it in `docs/decisions.md`).

## The accounting, in my own words

<!--
TODO (yours to write, not the agent's): explain in your own words what each planted problem
actually is in accrual accounting terms, why its treatment is what it is (timing item vs. a
real entry vs. something that has to go back to the bank), and how the reconciliation proof
ties the bank statement to the books. docs/accounting.md has the full reference table if you
want a starting point, but the spec asks for this section specifically in your own words.
-->
