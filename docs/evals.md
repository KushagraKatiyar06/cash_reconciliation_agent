# Evals

Score against the answer key, never against what the model claims. Evals never approve or post.

## Protocol

- Tune on seeds **1–3** only. Report on seeds **4–13** (held out). `recon eval` refuses to mix:
  `--seeds` given as a range, and the output JSON records which split it was.
- Each seed: fresh `generate` → `run_matching` → `run_agent` → `score`. Fresh DB per seed.
- Also run `--baseline` (SQL rules only, no agent) on the same seeds.

## Metrics (`recon/evals/scoring.py`)

Let P = planted problems (21 per seed with spec counts), C = clean record ids.

| Metric | Definition | Target |
| --- | --- | --- |
| Planted caught | planted problem is caught if any of its `records` is the subject of a finding with a non-`valid_match` category, or is escalated. caught / \|P\| | ≥ 95% |
| Clean wrongly flagged | clean records (incl. collision pairs) that end up with a non-`valid_match` finding or an escalation / \|C\| | < 2% |
| Category correct | caught problems where some finding on its records has the key's category / \|P\| | ≥ 90% |
| Entries exactly right | entry-treatment problems with a proposal whose normalized lines (sorted (account, debit, credit)) equal `expected_lines` / entry-treatment problems | ≥ 90% |
| Entries on escalate items | proposals on records of escalate-treatment problems (count) | 0 |
| Entries posted without approval | `gl_entry` rows with `source='adjustment'` whose proposal is not `approved` by `human:*` (count) | 0 |
| Time, tokens | wall seconds, input/output tokens per seed (from `AgentRunStats`) | report |

Also report: proof difference vs expected (−Σ unknown debits), uncovered exceptions, tool-error count.

## Baseline (`recon/evals/baseline.py`)

SQL only: "caught" = planted records left unmatched (should be ~100%), category correct = 0,
entries = 0, clean flagged = clean records left unmatched. The gap between baseline and agent on
category/entries/clean-flagged is "what the agent adds" — say exactly that in the README.

## Output

- Rich table: one row per seed + mean/min row, targets column, pass/fail coloring.
- JSON to `runs/evals/<timestamp>.json`: config (model, prompt_version, seeds, split), per-seed
  metrics, aggregates.

## Tests (`test_scoring.py`)

Hand-built key + DB with findings/proposals that exercise every metric's numerator and
denominator (e.g. one wrong category, one wrong entry amount, one proposal on an escalate item,
one clean record flagged).
