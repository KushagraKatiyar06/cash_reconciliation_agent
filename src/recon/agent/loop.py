"""The agent's plain tool-use loop -- no framework, see docs/agent.md "Loop".

Calls the model, dispatches any tool_use blocks through
`recon.agent.tools.call_tool`, feeds the results back, and repeats until
every exception has been classified and (where required) proposed or
escalated, or MAX_TURNS is reached. At most two nudges are sent if the model
stops on its own with exceptions still uncovered.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from recon import config
from recon.agent.llm import LLMClient, LLMResponse, TextBlock, ToolUseBlock
from recon.agent.prompts import build_system_prompt
from recon.agent.tool_schemas import ALL_TOOLS
from recon.agent.tools import ToolContext, call_tool
from recon.db import repo

MAX_NUDGES = 2


@dataclass
class AgentRunStats:
    turns: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    wall_seconds: float = 0.0
    nudges_sent: int = 0
    uncovered_record_ids: list[str] = field(default_factory=list)


def uncovered_exceptions(conn: Any) -> list[str]:
    """Unmatched records not yet classified, escalated, or cited as evidence
    by some other finding -- what the loop still owes an answer on.
    """
    bank_ids = {b.id for b in repo.list_unmatched_bank_txns(conn)}
    gl_ids = {g.entry_id for g in repo.list_unmatched_gl_cash(conn)}
    all_ids = bank_ids | gl_ids

    covered: set[str] = set()
    for finding in repo.list_findings(conn):
        covered.add(finding.record_id)
        covered.update(finding.evidence)
    for escalation in repo.list_escalations(conn):
        covered.add(escalation.record_id)

    return sorted(all_ids - covered)


def _response_to_content_blocks(resp: LLMResponse) -> list[dict]:
    blocks: list[dict] = []
    for block in resp.content:
        if isinstance(block, TextBlock):
            blocks.append({"type": "text", "text": block.text})
        elif isinstance(block, ToolUseBlock):
            blocks.append(
                {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
            )
    return blocks


def _tool_result_block(tool_use_id: str, result: dict) -> dict:
    return {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": json.dumps(result, sort_keys=True, default=str),
    }


def run_agent(
    conn: Any,
    client: LLMClient,
    *,
    run_id: str | None,
    month: str,
    max_turns: int = config.MAX_TURNS,
    prompt_variant: str = "skill",
) -> AgentRunStats:
    system_prompt, prompt_version = build_system_prompt(prompt_variant)
    actor = f"agent:{client.model}"
    ctx = ToolContext(
        conn=conn, run_id=run_id, actor=actor, model=client.model, prompt_version=prompt_version
    )

    messages: list[dict] = [
        {
            "role": "user",
            "content": f"Reconcile the exceptions for {month}. Start by calling list_exceptions.",
        }
    ]
    stats = AgentRunStats()
    nudges = 0
    start = time.monotonic()

    for _ in range(max_turns):
        stats.turns += 1
        resp = client.create(system=system_prompt, tools=ALL_TOOLS, messages=messages)
        stats.input_tokens += resp.input_tokens
        stats.output_tokens += resp.output_tokens
        messages.append({"role": "assistant", "content": _response_to_content_blocks(resp)})

        tool_uses = resp.tool_uses
        if tool_uses:
            result_blocks = []
            for block in tool_uses:
                result = call_tool(ctx, block.name, block.input)
                stats.tool_calls += 1
                result_blocks.append(_tool_result_block(block.id, result))
            messages.append({"role": "user", "content": result_blocks})
            continue

        remaining = uncovered_exceptions(conn)
        if not remaining or nudges >= MAX_NUDGES:
            stats.uncovered_record_ids = remaining
            break

        nudges += 1
        stats.nudges_sent = nudges
        messages.append(
            {
                "role": "user",
                "content": (
                    "These records are still unresolved: "
                    f"{', '.join(remaining)}. Resolve each with classify, then "
                    "propose_entry or escalate as appropriate."
                ),
            }
        )
    else:
        stats.uncovered_record_ids = uncovered_exceptions(conn)

    stats.wall_seconds = time.monotonic() - start
    return stats
