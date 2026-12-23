# Build plan (execute top to bottom)

Each phase: build → tests → checkpoint → `ruff` clean → update `progress.md` → commit.
Don't start a phase until the previous checkpoint passes. Read the linked doc before each phase.

---

## Phase 0 — Scaffold

- `uv init --package --name recon` (or equivalent) at repo root; Python ≥ 3.12.
- `uv add pydantic anthropic typer rich`; `uv add --dev pytest ruff`.
- Create the package tree from `architecture.md` with empty modules.
- `pyproject.toml`: console script `recon = "recon.cli:app"`, ruff config (line length 100).
- `.gitignore`: `data/`, `runs/`, `.venv/`, `__pycache__/`, `.env`.
- `recon/config.py`: `DATA_DIR`, `KEYS_DIR`, `RUNS_DIR`, `DEFAULT_MONTH="2026-11"`,
  `MODEL` (env `RECON_MODEL`), `PROMPT_VERSION`, `MAX_TURNS=80`.
- `recon/money.py` (`to_cents(str)`, `fmt(cents)`), `recon/accounts.py`, `recon/models.py`
  (enums + models from `data-model.md` and `accounting.md`).

**Checkpoint:** `uv run recon --help` works; `test_money.py` and a models smoke test pass.

## Phase 1 — Database and audit  (`data-model.md`, `approval-and-audit.md`)

- `db/schema.sql` exactly as specified incl. view and triggers.
- `db/connection.py`: `connect(path)` (foreign keys ON, row factory), `init_db(conn)`.
- `db/repo.py`: insert/read helpers for every table. Start with what phase 2–3 need; add as you go.
- `audit.py`: `log_event`.

**Checkpoint:** `test_append_only.py` passes.

## Phase 2 — Generator and answer key  (`accounting.md`, `data-model.md`)

- `generate/clean.py`: `make_clean_pairs(rng, month, n=300, collisions=2)` → in-memory records.
- `generate/plant.py`: one function per problem type, each returning
  `(bank_rows, gl_entries, PlantedProblem)`. Counts from a `PLANT_COUNTS` dict (spec defaults).
  `--inject` support for the prompt-injection description.
- Amount collision guard: re-draw any planted amount that equals a clean amount within ±5 days.
- `generate/generator.py`: `generate(seed, month, db_path, key_path, inject=False)`:
  build all records → sort + assign ids → write opening entry, statement (opening, ending =
  opening + Σ bank) → insert → write key JSON → audit summary.
- `generate/answer_key.py`: `AnswerKey` model, `write_key`, `read_key`.

Tests (`test_generator.py`): same seed → byte-identical key and identical table contents;
different seed → different data; planted counts match; every GL entry balances; statement
ending = opening + Σ bank amounts; all bank dates inside the month; no float anywhere
(check column types via `typeof()`).

**Checkpoint:** generator tests pass.

## Phase 3 — SQL matching  (`matching.md`)

- `matching/match.sql`, `matching/matcher.py`.
- Wire a temporary `recon run` that does generate + match and prints the summary.

**Checkpoint (Day-1 from spec):** for seeds 1–3, unmatched ids == planted-unmatched ids ∪
collision pairs, exactly. Encode as a test.

## Phase 4 — Entry validation and agent tools  (`approval-and-audit.md`, `agent.md`)

- `entries/validation.py`.
- `agent/tools.py`, `agent/tool_schemas.py` with dispatch table and `ToolContext`.

**Checkpoint:** `test_validation.py`, `test_tools.py` pass.

## Phase 5 — Agent loop  (`agent.md`)

- `agent/prompts.py` (v1), `agent/llm.py` (`AnthropicClient`, `ScriptedClient`), `agent/loop.py`.
- `test_boundaries.py` (import/AST guard), `test_agent_loop.py`.
- Manual smoke: `ANTHROPIC_API_KEY` set → `recon run --seed 1` produces findings/proposals.

**Checkpoint:** tests pass; on seed 1 the live agent covers all exceptions.

## Phase 6 — Approval and posting  (`approval-and-audit.md`)

- `entries/posting.py`, `approve.py`, `recon approve` command.

**Checkpoint:** `test_posting.py` passes; manually approve seed-1 proposals end to end.

## Phase 7 — Report and proof  (`report.md`)

- `report.py`; `recon run` ends by writing `report.md` and printing the proof; `recon report`.

**Checkpoint (Day-2 from spec):** `recon run --seed 1` → `recon approve --seed 1` →
`recon report --seed 1` shows the proof with the difference fully explained by open items, and the
posting cross-check OK. `test_report.py` passes.

## Phase 8 — Evals  (`evals.md`)

- `evals/scoring.py`, `evals/baseline.py`, `evals/run_evals.py`, `recon eval`.
- Tune prompt on seeds 1–3 only (bump `PROMPT_VERSION` on each change, log in `decisions.md`).
- Final run on 4–13, agent and baseline; save JSON.

**Checkpoint:** `test_scoring.py` passes; eval table prints for 4–13.

## Phase 9 — README

Write `README.md`: what it does, quickstart (`uv sync`, set key, the three commands), architecture
diagram (copy from `architecture.md`), safety design (no posting tool, approval, append-only,
untrusted text), eval results table from the real JSON, baseline comparison, limitations.

Leave a clearly marked `## The accounting, in my own words` section with a TODO for the user to
write — the spec requires it be in their words. You may add bullet prompts from `accounting.md`.

**Checkpoint = spec "Done means":** all six boxes true.

---

## Add-ons (only after Phase 9) — see `addons/`

1. `addons/01-ingestion.md`
2. `addons/02-skill-and-mcp.md`
3. `addons/03-month-end-close.md`
4. `addons/04-databricks.md`

If behind schedule: cut add-ons from 4 backwards, then reduce problem types. Never cut approval
or evals.
