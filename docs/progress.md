# Progress

Update when a phase's checkpoint passes (tests green, ruff clean, committed).

| Phase | Status | Notes |
| --- | --- | --- |
| 0 Scaffold | done | uv project, package tree, config/money/accounts/models, CLI stub, tests green |
| 1 Database and audit | done | schema.sql (tables, gl_cash view, append-only triggers), connection.py, repo.py, audit.py; test_append_only.py green |
| 2 Generator and answer key | done | drafts/clean/plant/generator/answer_key; opening entry G0000; collision + cross-planted amount guards; 21 planted problems/seed |
| 3 SQL matching | done | match.sql (rule1/rule2) + matcher.py; Day-1 checkpoint passes exactly for seeds 1-3 (unmatched == planted ∪ collisions) |
| 4 Validation and tools | done | entries/validation.py (validate_lines, validate_proposal_for_posting); agent/tools.py (6 tools + call_tool dispatcher, 1 audit row/call guaranteed); agent/tool_schemas.py; repo.py extended with finding/proposal/escalation CRUD + search |
| 5 Agent loop | done | prompts.py (v1), llm.py (AnthropicClient + OpenAICompatibleClient/UF NaviGator + ScriptedClient), loop.py (run_agent, uncovered_exceptions, nudges); `recon run` wired end to end with `--provider`; **live smoke test passed** (`recon run --seed 1 --provider navigator`, gpt-oss-120b) -- resolved 9/32 exceptions correctly before exhausting nudges, which exposed and led to fixing a real bug in report.py's open_items (see decisions.md) |
| 6 Approval and posting | done | entries/posting.py (post_proposal/reject_proposal/reverse_entry, human-only, re-validates at post time, dated statement month-end); approve.py (rich side-by-side screen, interactive + --id/--decision/--note); `recon approve` wired; manual end-to-end smoke test passed |
| 7 Report and proof | done | report.py (compute_proof, build_summary, render_markdown, write_report); `recon run`/`recon report` wired and print the proof; Day-2 checkpoint passed manually end to end (run -> approve x7 + reject x2 -> report) AND with the real live agent (seed 1 via Navigator); posting cross-check OK; open_items bug found by the live run fixed (see decisions.md) |
| 8 Evals | done | evals/scoring.py, evals/baseline.py, evals/run_evals.py; `recon eval --seeds N-M [--baseline] [--provider --model]`; tuning/report seed-range mixing refused; baseline verified across all 13 seeds (100% caught, 1.3% clean flagged, consistent); **real held-out eval run (seeds 4-11, 8/10 -- 12-13 hit a persistent server-side error, excluded) completed on prompt v2, gpt-oss-120b**: 77.4% caught, 70.8% category correct, 38.9% entries exact, 0.0% clean wrongly flagged (beat baseline), 0 posted without approval. Full numbers + the escalate-item finding in decisions.md and README. |
| 9 README | done | What it does, quickstart, architecture, safety design, real eval results table (8 held-out seeds) + per-seed detail + honest discussion, limitations. "Accounting in my own words" left as a TODO per the spec's requirement that it be the user's own words. |
| Add-on 1 Ingestion | not started | |
| Add-on 2 Skill + MCP | not started | |
| Add-on 3 Month-end close | not started | |
| Add-on 4 Databricks | not started | |
