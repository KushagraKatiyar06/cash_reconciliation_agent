# Docs index (read this first)

These docs are the build plan for the cash reconciliation agent. The source of truth for
*what* to build is `../Cash reconciliation agent project spec.md`. These docs decide *how*.
When a doc and the spec disagree, the spec wins on scope; flag the conflict in
`docs/decisions.md` instead of silently picking one.

## Read order for a build agent

1. `conventions.md` — code style, layering rules, things you must never do.
2. `architecture.md` — module map, data flow, trust boundaries.
3. `accounting.md` — every planted problem, its records, its correct treatment, and the proof.
4. `data-model.md` — SQLite schema, ids, sign conventions.
5. `build-plan.md` — **the phased task list. Work it top to bottom.**
6. Per-component detail, read when you reach that phase:
   - `matching.md`
   - `agent.md`
   - `approval-and-audit.md`
   - `report.md`
   - `evals.md`
7. `addons/` — only after the core runs end to end (spec: "finish each one before starting the next").

## Keeping these docs alive

- `decisions.md` is an append-only log. Any time you deviate from these docs, or resolve an
  ambiguity, add a dated entry: what, why, alternatives.
- `progress.md` tracks phase status. Update it when you finish a phase (checkpoint passed,
  tests green), not before.
