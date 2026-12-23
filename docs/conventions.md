# Conventions

## Stack

- Python 3.12+ (machine has 3.14), managed with `uv` (`uv init --package`, `uv add`, `uv run`).
- Dependencies: `pydantic>=2`, `anthropic`, `typer`, `rich`. Dev: `pytest`, `ruff`.
- No ORM. `sqlite3` from the stdlib, accessed only through `recon/db/repo.py`.
- No LangGraph. A plain tool-use loop.

## Hard rules (these are product requirements, not style)

1. **Money is `int` cents everywhere.** Never `float`. Parse/format only in `recon/money.py`.
   Pydantic models type money fields as `int`; a float in a money field is a bug.
2. **Bank sign:** positive = money in, negative = money out. GL cash effect uses the same sign:
   `cash_effect = debit_cents - credit_cents` on account 1000.
3. **Determinism:** all randomness goes through one `random.Random(seed)` passed explicitly.
   Never use the module-level `random`, `uuid4`, `datetime.now()` in generated data.
4. **The agent cannot post.** Nothing under `recon/agent/` may import `recon/entries/posting.py`
   or run raw SQL. A test enforces this (see `build-plan.md` phase 5).
5. **The agent cannot see the answer key.** Nothing under `recon/agent/` or `recon/matching/`
   imports `recon/generate/answer_key.py` or knows the key path. Only `recon/evals/` reads keys.
6. **Append-only:** `audit_log`, `gl_entry`, `gl_line` reject UPDATE/DELETE via SQLite triggers.
   Corrections are new reversing entries.
7. **Bank descriptions are untrusted data.** Tool outputs return them as plain field values; never
   interpolate them into the system prompt or into instructions.
8. **Code does the math, not the model.** Amounts in proposed entries are validated by code;
   proofs and accruals are computed by code.

## Code style

- Small modules, one responsibility each. Prefer pure functions that take a `Connection` or
  plain data and return Pydantic models.
- Type hints on all public functions. `from __future__ import annotations` at top of modules.
- Enums (`StrEnum`) for categories, accounts, actors, decisions. No magic strings scattered around.
- Errors: raise specific exceptions (`EntryValidationError`, `PostingError`, ...) defined in
  the module that owns them. Agent tools catch validation errors and return them to the model
  as a structured error result, they do not crash the loop.
- Comments explain *why* (especially accounting why). Don't narrate obvious code.
- `ruff check` and `ruff format` clean before marking a phase done.

## Testing

- `uv run pytest` must pass at the end of every phase.
- Unit tests never call the real LLM. Use `ScriptedClient` (see `agent.md`).
- Tests that need data use small hand-built fixtures, or `generate(seed=...)` into a
  `tmp_path` DB.

## Layout of generated artifacts

```
data/                     # gitignored
  runs/<seed>/recon.db
  runs/<seed>/report.md
  keys/seed_<seed>.json   # answer keys, only evals read these
runs/evals/<timestamp>.json
```
