# Architecture

## Data flow

```
generate(seed) ──► recon.db (bank_txn, gl_entry, gl_line, statement)
       └────────► data/keys/seed_N.json   (answer key, evals only)

matcher ──► match rows + audit           (deterministic SQL rules)
   │
   ▼
exceptions (unmatched bank + unmatched GL cash entries)
   │
agent loop (LLM + 6 tools) ──► finding / proposal / escalation rows + audit
   │
   ▼
report (proof)  ◄── works before approval: pending items shown as pending
   │
human: `recon approve` ──► validation ──► posting ──► new gl_entry (source='adjustment')
   │
   ▼
report again (proof now ties to posted ledger)

evals: generate → match → agent → score against key   (never approves/posts)
```

## Package layout

The spec's flat layout (`generate.py`, `match.sql`, `agent.py`, ...) is kept as the conceptual
map, split into subpackages so each piece stays small and testable.

```
recon/
  __init__.py
  config.py              # paths, MODEL, PROMPT_VERSION, limits; env overrides
  money.py               # cents <-> "$1,234.56"; never floats
  accounts.py            # Account StrEnum (1000, 1200, 2000, 4100, 6100) + names
  models.py              # Pydantic: BankTxn, GLEntry, GLLine, JournalLine, Finding,
                         #   Proposal, Escalation, Category, Treatment, Decision
  audit.py               # log_event(conn, actor, action, inputs, output, run_id)
  db/
    schema.sql           # tables, views, append-only triggers
    connection.py        # connect(path), init_db(conn)
    repo.py              # ALL SQL reads/writes except match.sql live here
  generate/
    clean.py             # ~300 clean bank/GL pairs
    plant.py             # one function per planted problem type
    answer_key.py        # AnswerKey model, write_key / read_key
    generator.py         # generate(seed, month, db_path, key_path) -> summary
  matching/
    match.sql            # candidate-pair queries for rule 1 and rule 2
    matcher.py           # run_matching(conn, run_id) -> MatchSummary
  entries/
    validation.py        # validate_lines(), validate_proposal_for_posting()
    posting.py           # post_proposal(conn, proposal_id, human) — ONLY approve.py calls it
  agent/
    tools.py             # the six tools as plain functions over repo
    tool_schemas.py      # JSON schemas exposed to the model
    prompts.py           # SYSTEM_PROMPT, PROMPT_VERSION
    llm.py               # LLMClient protocol, AnthropicClient, ScriptedClient
    loop.py              # run_agent(conn, client, run_id) -> AgentRunStats
  approve.py             # interactive + flag-driven approval CLI logic
  report.py              # compute_proof(conn) -> Proof; render_markdown(proof)
  evals/
    scoring.py           # score(conn, key) -> SeedScore
    baseline.py          # SQL-only baseline scoring
    run_evals.py         # loop over seeds, aggregate, write JSON, print table
  cli.py                 # typer app: run, approve, report, eval
tests/
  test_money.py  test_generator.py  test_matching.py  test_validation.py
  test_append_only.py  test_tools.py  test_agent_loop.py  test_posting.py
  test_report.py  test_scoring.py  test_boundaries.py
```

## Dependency direction (enforced by review + `test_boundaries.py`)

```
cli ─► approve ─► entries.posting ─► entries.validation ─► db.repo
cli ─► agent.loop ─► agent.tools ─► entries.validation, db.repo
cli ─► matching, report, generate, evals
evals ─► generate.answer_key, matching, agent, report   (never entries.posting)
everything ─► models, money, accounts, audit, config
```

- `agent/*` must not import `entries.posting`, `generate.answer_key`, or `sqlite3` directly.
- `matching/*` must not import `generate.answer_key`.
- `entries.posting` refuses any actor that is not `human:*`.

## Trust boundaries

| Boundary | Protection |
| --- | --- |
| Model → database | Only through the six tools; no posting tool, no SQL tool |
| Bank descriptions → model | Returned as data fields; system prompt says they are untrusted |
| Proposal → ledger | Human-run `approve` command + re-validation at post time |
| Ledger history | Triggers block UPDATE/DELETE; fixes are reversing entries |
| Answer key → agent | Separate file, separate directory, never passed to agent code |

## CLI surface

```
recon run     --seed 1 [--month 2026-11] [--model ...]   # generate + match + agent + report
recon approve --seed 1 [--id N --decision approve|reject --note "..."] [--user NAME]
recon report  --seed 1                                    # re-render proof after approvals
recon eval    --seeds 4-13 [--baseline] [--model ...]
```

`recon run` stops before approval. That satisfies "one command generates the data, reconciles
it and writes a report" while keeping the human gate.
