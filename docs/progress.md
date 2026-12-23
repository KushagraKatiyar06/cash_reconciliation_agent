# Progress

Update when a phase's checkpoint passes (tests green, ruff clean, committed).

| Phase | Status | Notes |
| --- | --- | --- |
| 0 Scaffold | done | uv project, package tree, config/money/accounts/models, CLI stub, tests green |
| 1 Database and audit | done | schema.sql (tables, gl_cash view, append-only triggers), connection.py, repo.py, audit.py; test_append_only.py green |
| 2 Generator and answer key | done | drafts/clean/plant/generator/answer_key; opening entry G0000; collision + cross-planted amount guards; 21 planted problems/seed |
| 3 SQL matching | done | match.sql (rule1/rule2) + matcher.py; Day-1 checkpoint passes exactly for seeds 1-3 (unmatched == planted ∪ collisions) |
| 4 Validation and tools | done | entries/validation.py (validate_lines, validate_proposal_for_posting); agent/tools.py (6 tools + call_tool dispatcher, 1 audit row/call guaranteed); agent/tool_schemas.py; repo.py extended with finding/proposal/escalation CRUD + search |
| 5 Agent loop | not started | |
| 6 Approval and posting | not started | |
| 7 Report and proof | not started | |
| 8 Evals | not started | |
| 9 README | not started | |
| Add-on 1 Ingestion | not started | |
| Add-on 2 Skill + MCP | not started | |
| Add-on 3 Month-end close | not started | |
| Add-on 4 Databricks | not started | |
