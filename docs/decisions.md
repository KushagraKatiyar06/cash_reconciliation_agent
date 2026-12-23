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
