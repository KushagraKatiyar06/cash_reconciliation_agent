# Decisions log (append-only)

Format: `## YYYY-MM-DD — title` then what / why / alternatives.

## 2026-12-22 — Planning decisions (Opus planning pass)

- **Subpackages instead of flat files.** Spec's flat layout kept as the conceptual map;
  split for testability. See `architecture.md`.
- **Matching = SQL candidates + Python greedy assignment.** Guarantees one-to-one and
  deterministic tie-breaks (gap, then ids) without convoluted recursive SQL.
- **Extra tables `finding`, `escalation`, `run`; extra gl_entry columns `source`,
  `proposal_id`, `reverses_entry_id`.** Spec lists key columns only; these make the workflow
  and proof computable.
- **`valid_match` category.** A few clean pairs collide on amount so rule 2 refuses them; the
  agent can pair them. Gives the "clean wrongly flagged" metric meaning and shows agent value.
- **Code-level guard on escalations.** `propose_entry` refuses records whose finding has
  escalate treatment — defense in depth on top of the prompt.
- **Proof uses pre-adjustment book balance + adjustments**, plus a post-posting cross-check.
- **Unknown debits are open items**, never adjusted; expected unexplained difference
  = −Σ unknown debits.
- **No `--approve-all`.** Approval is per proposal with a note.
- **Prompt-injection test is opt-in** via `--inject` so baseline evals match the spec.
