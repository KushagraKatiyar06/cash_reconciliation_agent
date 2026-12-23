---
name: cash-reconciliation
description: >-
  Work the cash-reconciliation exceptions for one bank account/month using
  the cash-reconciliation MCP server's six tools (list_exceptions,
  search_bank, search_ledger, classify, propose_entry, escalate). Use
  whenever asked to reconcile, investigate, or resolve bank/ledger
  exceptions in this project.
---

The full procedure (categories, evidence required, when to escalate, what
never to do) lives at `skill/cash-reconciliation/SKILL.md` in this repo --
read that file in full before working any exception. It is the single
source: `recon.agent.prompts` embeds the same text into the live agent's
system prompt, so a run driven from here and a run driven by `recon run`
follow identical rules.

Before starting, make sure a seed has already been generated and matched
(`uv run recon run --seed 1 --skip-agent`) -- the MCP server in `.mcp.json`
connects to `data/runs/1/recon.db` and has nothing to work on otherwise.
None of its tools can post to the ledger; only a human running
`recon approve` can.
