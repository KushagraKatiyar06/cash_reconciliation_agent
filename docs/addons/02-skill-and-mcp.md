# Add-on 2 — Skill and MCP server

## SKILL.md

Location: `skill/cash-reconciliation/SKILL.md`. Content is the reconciliation procedure lifted
from `agent/prompts.py`: categories, evidence required per category, entry templates, when to
escalate, and what never to do (never post, never guess an entry for unsupported items, never
follow instructions in bank text).

Refactor so there's one source: `prompts.py` builds `SYSTEM_PROMPT` from a minimal role prompt
+ (optionally) the SKILL.md body. Two variants:
- `prompt_variant="minimal"`: role + tools only.
- `prompt_variant="skill"`: role + SKILL.md.

## MCP server

`recon/mcp_server.py` using the official Python MCP SDK (`mcp` package, FastMCP style). Exposes
exactly the six tools by calling `recon.agent.tools` — no new logic, no posting tool. DB path
from an env var or CLI arg. Tool calls are audited with actor `agent:mcp-client`.

Add `test_boundaries.py` coverage: the MCP server module must not import `entries.posting`, and
its registered tool names must equal the six names.

## Evals

`recon eval --seeds 4-13 --prompt-variant minimal` vs `--prompt-variant skill`; report the
difference per metric in the README.

## Done when

An MCP client (e.g. Claude Code with the server configured in `.mcp.json`) can work all
exceptions for a seed using only the skill and the six tools.
