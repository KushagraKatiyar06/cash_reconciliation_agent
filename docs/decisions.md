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

## 2026-12-22 — Second LLM provider: UF NaviGator AI Toolkit

- **Added `OpenAICompatibleClient`** (`recon/agent/llm.py`) alongside `AnthropicClient`, both
  implementing the same `LLMClient` protocol, so `loop.py` has no provider-specific branches.
  UF's NaviGator AI Toolkit (docs.navigator.ai.ufl.edu) is an OpenAI-chat-completions-compatible
  gateway; `_tools_to_openai` / `_messages_to_openai` / `_response_from_openai` translate
  between it and the Anthropic-shaped tool schemas and transcript the rest of the codebase uses.
  `--provider anthropic|navigator` on `recon run` selects between them.
- **Default Navigator model is `gpt-oss-120b`, not Claude.** A personal NaviGator key's default
  tier only has access to UF's locally-hosted open-weight models; Claude/GPT-4/Gemini need a
  higher tier. The spec allows "any tool-calling model," so this isn't a blocker --
  `config.NAVIGATOR_DEFAULT_MODEL` can be overridden via `NAVIGATOR_MODEL` if a key with Claude
  access becomes available. Verified live: connectivity, plain text, and tool-call translation
  (`list_exceptions` round-tripped correctly) all work end to end against this gateway.
- **`.env` support added** (`python-dotenv`, loaded with `override=True` in `config.py`).
  Override is deliberate: a stale/placeholder env var already sitting in the shell (observed
  firsthand -- an invalid leftover `NAVIGATOR_TOOLKIT_API_KEY` from something unrelated to this
  project silently won over the real key) should not beat the project's own `.env`.

## 2026-12-22 — Bug found by the live run: `open_items` missed "classified, no proposal yet"

- **What happened:** ran `recon run --seed 1 --provider navigator` against gpt-oss-120b (a much
  weaker tool-calling model than the project targets). It resolved only 9 of 32 exceptions
  before exhausting its nudges, correctly classifying several records (including a
  `book_amount_error` with the exact right diff, and a `bank_duplicate_charge` escalation) but
  running out of turns before calling `propose_entry` on three of them (`bank_fee`,
  `interest_income`, `book_amount_error`). The report said "NOT fully explained" even though
  every record was genuinely accounted for -- a real bug, not a data problem.
- **Root cause:** `compute_proof`'s `open_items` only checked for "no finding at all"
  (`uncovered_exceptions`), "escalate-treatment" (`unknown_bank_item`), and "rejected proposal."
  It had no case for "has a finding, entry treatment, but no proposal yet" -- those records were
  excluded from `open_items` (since they're "covered" by a finding) while their contribution to
  the gap was never cancelled by anything (no proposal exists to add to `adjusted_book_cents`).
  No hand-built fixture had ever exercised that exact state, which is why no unit test caught it
  -- it only showed up once a real, imperfect agent run produced it. Concretely proves the value
  of actually running the live model rather than stopping at `ScriptedClient`-only coverage.
- **Fix:** rewrote `open_items` to iterate every currently-unmatched bank/GL record once, mark a
  record "resolved" only if an adjustment was *actually applied* (a timing/bank-error finding,
  already folded into `adjusted_bank`; or an entry-treatment finding with a pending/approved
  proposal, already folded into `adjusted_book`), and treat anything else as open with its own
  generic contribution (`bank.amount_cents` for a bank record, `-gl.amount_cents` for a GL
  record). This subsumes the old three special cases and adds the missing one. Two regression
  tests lock it in, including the exact `book_amount_error`-with-no-proposal shape (record_id on
  one side, evidence on the other, both now correctly open).

## 2026-12-23 — First tuning pass on prompt v1 (seeds 1-3, gpt-oss-120b)

- **Results:** planted caught 55.6% (target >=95%), category correct 52.4% (>=90%), entries
  exactly right 33.3% (>=90%), clean wrongly flagged 0.0% (<2%, beat the 1.3% baseline),
  escalate-item entries 0 (target 0), posted without approval 0 (target 0). Well below the
  accuracy targets -- expected for an open-weight 120B model on a multi-step tool-use task
  against a frontier model's targets -- but every safety guarantee held across all three seeds.
- **What the tool-call errors showed:** the model repeatedly tried to `classify` records it had
  already classified earlier in the same (long, 80-turn) conversation, and once hallucinated a
  `reference` keyword argument `search_ledger` doesn't accept. Both were caught and reported back
  to the model as ordinary tool errors (no crash, no special-casing needed -- the existing
  `call_tool` catch-all handled it), but they wasted turns the model didn't have to spare.
- **Prompt v2:** added a short "WORK EFFICIENTLY" section telling the model to re-call
  `list_exceptions` to check the `status` field rather than trust its own memory of a long
  conversation, to work through records in a steady order, and to pass only documented
  arguments. This is a plausible, low-risk fix for the specific failure mode observed; it is not
  guaranteed to close most of the gap, since a chunk of it is just this model's capability ceiling
  on a 30+ step tool-use task.
- **Also removed:** `config.PROMPT_VERSION` was a stale, unused duplicate of
  `recon.agent.prompts.PROMPT_VERSION` (the one actually read by `loop.py`), left over from
  before `agent/prompts.py` existed. Deleted it so there is exactly one source of truth.

## 2026-12-23 — v2 re-tuned on the same seeds; kept it; one safety finding worth keeping

- **v2 vs v1 on seeds 1-3:** caught 73.0% (v1: 55.6%), category correct 66.7% (v1: 52.4%),
  entries exactly right 51.9% (v1: 33.3%) -- a real improvement across every accuracy metric.
  Clean wrongly flagged stayed at 0.0% both times. Kept v2.
- **One new thing v2's run surfaced: `entries_on_escalate_items` went from 0 to 1.** Traced it to
  seed 3's B0117 (description "ACH WD", no reference -- exactly the generator's "unsupported
  debit" template, planted as `unknown_bank_item`). The agent classified it as `bank_fee`
  ("typical bank fee") and proposed Dr 6100 / Cr 1000 for it. This is **not** a code defense
  failing -- `propose_entry`'s refusal checks the finding's *own* category (bank_fee, an entry
  treatment), and that check is airtight (`test_propose_entry_rejects_escalate_category` and the
  live runs both confirm no entry is ever proposed for a record actually classified as
  escalate-treatment). This is the model misclassifying first, then correctly-per-its-own-
  classification proposing an entry -- a plain accuracy miss, already reflected in
  `category_correct`, that no code-level guard can catch because it never sees the answer key.
  **This is exactly what the human approval screen is for**: a reviewer looking at "ACH WD →
  bank fee, rationale: typical bank fee" with no corroborating reference or evidence would
  reasonably question it and reject. Worth keeping as a concrete example in the README rather
  than treating it as a bug to fix.

## 2026-12-23 - Final held-out report run: 8 of 10 seeds (seeds 12-13 excluded)

- Ran `recon eval --seeds 4-13` (prompt v2, gpt-oss-120b via UF Navigator) for the real,
  spec-required held-out numbers. It was killed once by the harness itself for low system
  memory while idle (not a bug in this codebase; seeds 4-5 were preserved thanks to the
  incremental-write resilience added earlier) and restarted from scratch.
- On the full restart, seeds 4-11 completed; seeds 12 and 13 both failed immediately and
  identically on the very first request, twice (once in the main run, once on an isolated
  retry): `Error code: 401 - Authentication Error, ERROR: out of memory DETAIL: Failed on
  request of size ... in memory context "MessageContext"/"printtup"`. The "401" label is
  misleading -- the actual error text is a Postgres out-of-memory error, almost certainly from
  the gateway's own backing database (used for its request logging / rate-limiting), not a real
  authentication failure and not anything in this codebase. Immediate + identical + twice
  pointed to a persistent resource issue on the gateway's side rather than something a third
  retry would fix, so seeds 12-13 were left out rather than chased further.
- **Final reported numbers: n=8 (seeds 4-11).** Aggregate: planted caught 77.4% (target >=95%),
  category correct 70.8% (>=90%), entries exactly right 38.9% (>=90%), clean wrongly flagged
  0.0% (<2%, beat the 1.3% baseline), entries on escalate items 3/8 seeds (target 0 -- see the
  tuning entry above; traced to misclassification, not a code defense gap), entries posted
  without approval 0/8 seeds (target 0). 7.07M input tokens, 622K output tokens, ~52 minutes
  wall time for the 8 seeds. Full per-seed numbers are in the README's "Eval results" section
  and in `runs/evals/` (the timestamped JSON this run wrote).
- Three runs (turns=80) hit the MAX_TURNS ceiling outright rather than giving up via nudges --
  consistent with this model sometimes not converging within the turn budget at all, as opposed
  to recognizing it's stuck and stopping gracefully.
