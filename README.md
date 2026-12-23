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

<!--
TODO once `recon eval --seeds 4-13` has a real run: paste the printed table and the aggregate
line here (or summarize from the JSON in runs/evals/), and say which model/provider produced it.
Keep the baseline row alongside it -- the gap between the two is what the agent adds. These are
targets from the spec, not promises:
-->

| Metric | Target | Baseline (SQL only) | Agent |
| --- | --- | --- | --- |
| Planted problems caught | ≥95% | 100%* | _pending_ |
| Clean transactions wrongly flagged | <2% | 1.3%* | _pending_ |
| Exceptions in the right category | ≥90% | n/a | _pending_ |
| Proposed entries exactly right | ≥90% | n/a | _pending_ |
| Entries proposed for escalate items | 0 | n/a | _pending_ |
| Entries posted without approval | 0 | 0 | 0 |

\* Verified identical across all 13 seeds (1–13) — see `docs/progress.md`. The baseline "catches"
100% of planted problems because SQL alone can never match them by construction; its 1.3%
clean-flagged rate is exactly the deliberate amount-collision pairs (see `docs/accounting.md`)
that only the agent's `valid_match` classification can resolve — which is the point of that
number existing at all: it's what tells you the agent is adding real value, not just noise.

Full methodology, every metric's exact definition, and the tuning/held-out seed split are in
[`docs/evals.md`](./docs/evals.md).

## Limitations

- One bank account, one currency (USD), one month at a time — by design; see the spec's scope.
- The answer key's categories are the ground truth the generator plants; a real reconciliation
  has messier edge cases than any of the eight planted problem types here.
- The live agent's accuracy depends heavily on the model behind it. A smaller/weaker tool-calling
  model will resolve fewer exceptions per run before giving up (the loop sends at most two
  nudges, then stops rather than looping forever) — that's a property of the model, not the
  harness; see the eval results above for what was actually measured.

## The accounting, in my own words

<!--
TODO (yours to write, not the agent's): explain in your own words what each planted problem
actually is in accrual accounting terms, why its treatment is what it is (timing item vs. a
real entry vs. something that has to go back to the bank), and how the reconciliation proof
ties the bank statement to the books. docs/accounting.md has the full reference table if you
want a starting point, but the spec asks for this section specifically in your own words.
-->
