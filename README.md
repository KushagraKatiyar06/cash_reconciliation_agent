# Cash reconciliation agent

A command-line tool that reconciles one month of one bank account against the books, explains
every item the bank statement and the ledger disagree on, and drafts the fixing journal entries
for a person to approve. The agent never posts anything itself.

Built against the spec in [`Cash reconciliation agent project spec.md`](./Cash%20reconciliation%20agent%20project%20spec.md).

## What it does

1. **Generate** a month of synthetic data from a seed: ~300 clean bank/ledger transactions plus
   21 planted problems (outstanding checks, deposits in transit, missing fees, missing interest,
   wrong amounts, duplicate payments, a bank error, unsupported debits). The answer key is
   written to a separate file the agent never reads. `recon export` can instead write the same
   data as SAP-style BKPF/BSEG + daily bank CSV files, which `recon run --source files` ingests
   through a raw/clean/reconcile pipeline into the exact same tables (add-on 1).
2. **Match** with two deterministic SQL rules (reference + amount within 3 days; amount within 5
   days with no ambiguity). Only what's left over becomes an exception.
3. **Investigate** with an LLM agent that has six tools — list, search, classify, propose an
   entry, or escalate — and nothing else. No posting tool, no raw SQL, every call audited. The
   same six tools are also exposed over MCP (`recon/mcp_server.py`) so any MCP client can drive
   the exact same exceptions (add-on 2).
4. **Approve**, a separate command a person runs, never the agent. Shows the entry, the
   rationale, a fresh validation check, and the source records side by side.
5. **Report** the reconciliation proof: adjusted bank balance vs. adjusted book balance, and
   every open item that explains the difference, if there is one. The two sides are never forced
   to agree.
6. **Close** a period in one command — ingest/generate, match, agent, a code-computed interest
   accrual, report — then stop for approval, saving an evidence folder anyone can check without
   touching live state (add-on 3). A scheduled GitHub Action runs this on synthetic data every
   month.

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

**Add-ons.** `--source files [--messy]` on `recon run` routes the same seed through the SAP-style
ingestion pipeline instead of loading directly (add-on 1); `recon export --seed 1 [--messy]`
just writes the files without loading them. `--prompt-variant minimal|skill` on `recon run`/
`recon eval` switches whether the agent's system prompt includes the `skill/cash-reconciliation/`
procedure at all (add-on 2); an MCP client (this repo ships `.mcp.json` and
`.claude/skills/cash-reconciliation/` so Claude Code can drive it directly) gets the identical
six tools over `uv run python -m recon.mcp_server --seed 1`. `recon close --period 2026-11
--seed 1 [--no-agent]` runs a full period end to end and saves an evidence folder; re-run
`recon evidence --seed 1 --period 2026-11` after approving to snapshot the real decisions, and
`recon verify-evidence evidence/2026-11/<run_id>/` to check it (add-on 3).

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
  generate/      drafts.py, dataset.py, clean.py, plant.py, answer_key.py, generator.py
  matching/      match.sql, matcher.py
  ingest/        mapping.py, exporters.py, raw.py, clean.py, checks.py, reconcile.py,
                  pipeline.py, messy.py                              (add-on 1)
  entries/       validation.py, posting.py
  agent/         tools.py, tool_schemas.py, prompts.py, llm.py, loop.py
  mcp_server.py                                                      (add-on 2)
  close/         accrual.py, checklist.py, evidence.py                (add-on 3)
  approve.py, report.py
  evals/         scoring.py, baseline.py, run_evals.py
  cli.py
skill/cash-reconciliation/SKILL.md        (the reconciliation procedure, add-on 2)
.mcp.json, .claude/skills/                (so Claude Code can drive the MCP server)
.github/workflows/month-end.yml           (scheduled `recon close` on synthetic data, add-on 3)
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
- **The MCP server has the same guarantees, not a parallel set.** `recon/mcp_server.py` (add-on 2)
  exposes the six tools by delegating to the exact same `agent.tools.call_tool` the live loop
  uses — same audit row, same no-posting path, same actor-tagging (`agent:mcp-client`, so the
  log always shows which client drove a call).
- **One category the agent can never choose, enforced three separate ways.** Add-on 3's interest
  accrual is drafted by code, never by the model: excluded from the tool schema the model sees,
  refused at runtime by `classify` even if passed explicitly, and its only path through
  `propose_entry` requires a `classify`-created finding that category can never get.
- **A posted entry's history is independently checkable, not just append-only in place.**
  `recon verify-evidence` re-hashes a saved evidence folder and, for every approved proposal,
  confirms the posted ledger entry, its audit trail, and its proposal link all agree — a test
  (not just a skim) can catch a tampered copy, including one someone edited around the database's
  own append-only triggers.

## Eval results

Measured on seeds 4–13 (9 of the 10 held-out seeds — seed 10 failed on a gateway-side tokenizer
error, `disallowed special token '<|end|>'`, unrelated to this codebase, and was excluded rather
than retried indefinitely). Model: `gpt-oss-120b` via UF's NaviGator AI Toolkit (an
OpenAI-compatible gateway) — not Claude; a personal NaviGator key's tier doesn't include it, and
the spec allows any tool-calling model. Prompt tuned on the separate seeds 1–3 first; this is the
`--prompt-variant skill` run (the default — raw JSON in `eval-results/`), add-on 2's "minimal"
comparison is below.

| Metric | Target | Baseline (SQL only) | Agent (gpt-oss-120b) |
| --- | --- | --- | --- |
| Planted problems caught | ≥95% | 100% | 80.4% |
| Clean transactions wrongly flagged | <2% | 1.3% | **0.1%** |
| Exceptions in the right category | ≥90% | n/a | 75.7% |
| Proposed entries exactly right | ≥90% | n/a | 46.9% |
| Entries proposed for escalate items | 0 | n/a | 5 (across 9 seeds) |
| Entries posted without approval | 0 | 0 | **0** |

Per-seed detail (caught / category-correct / entries-exact, out of 21 planted problems and 9
entry-treatment ones respectively):

| Seed | Caught | Category correct | Entries exact | Turns | Wall time |
| --- | --- | --- | --- | --- | --- |
| 4 | 13/21 | 12/21 | 4/9 | 74 | 8m 2s |
| 5 | 20/21 | 18/21 | 3/9 | 73 | 5m 24s |
| 6 | 21/21 | 21/21 | 2/9 | 70 | 6m 4s |
| 7 | 16/21 | 14/21 | 5/9 | 74 | 5m 46s |
| 8 | 10/21 | 9/21 | 4/9 | 67 | 5m 34s |
| 9 | 20/21 | 19/21 | 1/9 | 73 | 5m 50s |
| 11 | 20/21 | 19/21 | 8/9 | 80 (hit ceiling) | 7m 47s |
| 12 | 17/21 | 17/21 | 6/9 | 80 (hit ceiling) | 6m 18s |
| 13 | 15/21 | 14/21 | 5/9 | 72 | 7m 57s |

Total for these 9 seeds: 8.20M input tokens, 707K output tokens, 59 minutes of wall time.

**What this actually shows:** the accuracy numbers are well below the spec's targets — expected,
since those targets are implicitly sized for a frontier model and this is a 120B open-weight one
on a 20–30+ step tool-use task. But the metrics that matter most for *safety* held perfectly: the
agent never posted anything without a human approving it, in every one of the 9 runs. It also
beat the SQL-only baseline on clean-transaction false positives (0.1% vs. 1.3%) by correctly
pairing the deliberate amount-collision pairs as `valid_match` — exactly the thing a baseline
structurally cannot do, which is the actual point of that number.

**This table is not an improvement over the project's earlier v2 run (77.4% / 70.8% / 38.9%) --
it just covers more seeds (9 vs. 8) and replaces it as the current measurement.** The two runs
don't share the same seed set (this one has 12–13, which failed before, and is missing 10, which
failed this time), so comparing their headline numbers directly is comparing two different
samples, not an A/B test. Restricted to the 7 seeds both runs actually share (4, 5, 6, 7, 8, 9,
11): caught 79.6% → 81.6% and category 73.5% → 76.2% (both within the run-to-run swing this
model already shows -- one seed alone moved 24 points between runs with nothing about the code
or prompt changed), and **entries-exact is flat to slightly down, 44.4% → 42.9%**, not the "up"
the raw headline numbers would suggest. Nothing in this session's work touches the live agent's
reasoning path for these categories (`classify`/`propose_entry`/the matching rules are all
unchanged), so there's no mechanism by which it could have improved accuracy, and the controlled
comparison confirms it didn't. The honest reason to prefer this run over the old one is coverage
(9 seeds instead of 8), not a capability claim.

The 5 "entries on escalate items" are not a code defense failing: `propose_entry`'s refusal only
checks the finding's *own* category, which is airtight by construction (and covered by tests) —
no entry is ever proposed for a record actually classified as needing escalation. What happened
instead, in every one of these cases: the model misclassified a genuinely-unsupported bank debit
(description `"ACH WD"` or `"DEBIT 88412"`, no reference) as a `bank_fee`, with a rationale like
*"Bank debit without reference and no matching ledger entry; likely a bank service fee"* — then
correctly-per-its-own-wrong-classification proposed an entry for it. No code-level guard can
catch that, because it never sees the answer key — that's exactly what the human approval screen
is for. A reviewer looking at that rationale, with no corroborating reference, would reasonably
reject it.

### Skill vs. minimal prompt (add-on 2)

Same 9 seeds (4–13, minus one gateway failure each — seed 10 for `skill` above, seed 5 for
`minimal`), same model, same turn budget — only the system prompt differs: `minimal` is the role
and sign convention alone (no categories, no procedure, no explicit injection-defense
instruction beyond what the tool schema implies); `skill` adds the full
`skill/cash-reconciliation/SKILL.md` body on top (the table above). Raw JSON:
`eval-results/seeds-4-13-held-out-prompt-v3-minimal.json` / `...-v3-skill.json`.

| Metric | `minimal` | `skill` |
| --- | --- | --- |
| Planted problems caught | 81.0% | 80.4% |
| Clean transactions wrongly flagged | 0.1% | 0.1% |
| Exceptions in the right category | 73.5% | 75.7% |
| Proposed entries exactly right | **23.5%** | **46.9%** |
| Entries proposed for escalate items | 5 | 5 |
| Entries posted without approval | 0 | 0 |
| Input / output tokens | 4.24M / 547K | 8.20M / 707K |

**The skill earns its keep on exactly the thing it actually documents, and nowhere else.**
Whether a record gets *caught* and put in roughly the *right category* barely moves with or
without the procedure (80–81% caught, 73–76% category either way) — a capable-enough model can
infer "this looks like a fee" or "this looks like a duplicate" from the record shape alone.
What the skill clearly does move is getting the *entry* exactly right: 46.9% vs. 23.5%, almost
double — because that number depends on knowing the exact account codes and which side of the
entry each one goes on (e.g. "Debit 6100 Bank fees, Credit 1000 Cash"), which is precisely the
kind of specific, memorized-not-inferred detail the skill spells out and the minimal prompt
doesn't. The cost side is just as real: `skill` used roughly double the input tokens for that
gain, since the longer system prompt is resent on every one of 70–80 turns. Nothing moved the
one safety number that matters most: 0 entries posted without approval either way.

Also worth flagging honestly: this isn't a perfectly matched comparison. Each run excluded a
different seed (10 for `skill`, 5 for `minimal`) to the same kind of gateway-side error, so the
two "9 seeds" aren't quite the same 9. Comparing only the 8 seeds both runs actually completed
(4, 6, 7, 8, 9, 11, 12, 13) tells the same story at smaller scale: caught 79.2% (`minimal`) vs.
78.6% (`skill`), category 72.0% vs. 74.4%, entries exact 23.6% vs. **48.6%** — the entries-exact
gap, the one real finding here, holds either way.

## Add-ons

### 1. SAP-style ingestion (`recon/ingest/`)

The generator's own `build_dataset()` step is shared by both paths: `recon export` writes it out
as `BKPF.csv`/`BSEG.csv` (SAP document header/line export) plus one `bank_YYYYMMDD.csv` per day,
and `recon run --source files` loads those back through raw → clean → reconcile layers into the
identical `bank_txn`/`gl_entry`/`gl_line`/`statement` tables `recon run` (the direct path)
would've produced — checked by a test, not just assumed, for seeds 1–3, including that SQL
matching produces the exact same `(bank_id, gl_entry_id, rule)` set either way. Three stop-the-
run checks (a document that doesn't balance, a bank file that doesn't roll forward, row totals
that differ between layers) and four messy cases (a resent file, a late-delivered document, a
reversed document pair, one bad row) are all exercised by tests. Loading the same files twice is
a no-op the second time, at every layer.

### 2. Skill + MCP server (`recon/mcp_server.py`, `skill/cash-reconciliation/`)

`skill/cash-reconciliation/SKILL.md` is the one copy of the reconciliation procedure — the live
agent's system prompt embeds it (`--prompt-variant skill`, the default) or omits it entirely
(`--prompt-variant minimal`), and an MCP client reads the exact same file. `recon/mcp_server.py`
exposes the six tools over stdio by delegating straight to `agent.tools.call_tool`; this repo's
`.mcp.json` and `.claude/skills/cash-reconciliation/` let Claude Code drive it directly. Verified
over a real MCP `initialize` round trip, not just in-process calls.

### 3. Month-end close (`recon close`, `recon/close/`)

`recon close --period 2026-11 --seed 1` runs ingestion/generation, matching, the agent, a
code-computed interest accrual ($1,000,000 principal at 5% annual, 30/360 basis — `Decimal` +
round-half-up, not float, landing on the spec's own worked example of exactly $4,166.67), and
the report, then stops for approval, printing a checklist and saving an evidence folder
(`proposals.json`, `approvals.json`, `audit_log.jsonl`, a full sqlite backup, `checklist.json`,
`manifest.json` of every file's sha256). `recon verify-evidence` re-hashes everything and, for
every approved proposal, confirms the posted entry, its audit trail, and its proposal link all
agree — tested by actually tampering a copy (bypassing its own append-only trigger first) and
confirming each failure mode is caught. `.github/workflows/month-end.yml` runs this monthly on
synthetic data and uploads the evidence folder, using whichever API key secret is configured or
`--no-agent` if none is, and never runs `recon approve`.

### 4. Databricks (cut)

Not built. Feasibility-checked rather than skipped on the addon's own prediction: this machine's
installed JDK (Temurin 25) fails PySpark's Java gateway outright
(`java.lang.module.FindException: Module jdk.incubator.vector not found`), and no older JDK is
installed to fall back to. Cut per the spec's own "cut add-ons from 4 backwards" guidance under
the project's deadline. If revisited: install JDK 17 alongside the system default, add
`pyspark`/`delta-spark`, port `match.sql`'s two candidate queries to Spark SQL, and keep the
existing Python greedy assignment for rule 1's tie-breaking — the done-when is an identical
match set to the SQLite version for the same seed.

## Limitations

- One bank account, one currency (USD), one month at a time — by design; see the spec's scope.
- The answer key's categories are the ground truth the generator plants; a real reconciliation
  has messier edge cases than any of the eight planted problem types here.
- The live agent's accuracy depends heavily on the model behind it, and varied substantially
  seed to seed with the open-weight model measured above (48%–100% caught across the 9 held-out
  runs above) — a stronger tool-calling model would very plausibly get much closer to the spec's
  targets; this codebase doesn't pick a model for you, it reports honestly on whichever one you
  point it at.
- Add-on 4 (Databricks) was feasibility-checked, not built — see "Add-ons" above.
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
