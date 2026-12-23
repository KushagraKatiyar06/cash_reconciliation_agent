"""MCP server exposing exactly the six agent tools over stdio, for an MCP
client (e.g. Claude Code) to work a seed's exceptions directly -- add-on 2,
docs/addons/02-skill-and-mcp.md.

Deliberately lives outside `recon/agent/`: it needs `recon.db.connection`
(which opens sqlite directly), and `recon/agent/*` may never import sqlite3
(docs/conventions.md rule 4, enforced by test_boundaries.py). This module
itself still has no posting tool and no path to `entries.posting` -- every
tool call goes through `recon.agent.tools.call_tool`, the same dispatcher
the live agent loop uses, so the same audit row and the same safety checks
apply regardless of which client drove the call.

Usage (stdio, the default MCP transport):
    uv run python -m recon.mcp_server --seed 1
    # or: RECON_DB=data/runs/1/recon.db uv run python -m recon.mcp_server

Typically launched by an MCP client via `.mcp.json` at the repo root, not
run by hand -- see that file.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from recon import config
from recon.agent.tool_schemas import ALL_TOOLS
from recon.agent.tools import ToolContext, call_tool
from recon.db.connection import connect

_DESCRIPTIONS: dict[str, str] = {t["name"]: t["description"] for t in ALL_TOOLS}
TOOL_NAMES: list[str] = [t["name"] for t in ALL_TOOLS]

mcp = MCPServer(
    name="cash-reconciliation",
    instructions=(
        "Reconcile this seed's cash account exceptions using list_exceptions, "
        "search_bank, search_ledger, classify, propose_entry, and escalate. "
        "See the cash-reconciliation skill for the full procedure. No tool here "
        "can post to the ledger -- only a human running `recon approve` can."
    ),
)

_ctx: ToolContext | None = None


def init_context(conn: sqlite3.Connection, *, run_id: str | None = None) -> None:
    """Sets the one shared `ToolContext` every tool call below uses. Actor
    is always `agent:mcp-client`, distinct from the live agent loop's
    `agent:<model>` -- the audit log can always tell which client drove a
    given tool call.
    """
    global _ctx
    _ctx = ToolContext(conn=conn, run_id=run_id, actor="agent:mcp-client")


def _require_ctx() -> ToolContext:
    if _ctx is None:
        raise RuntimeError("mcp_server.init_context() was never called")
    return _ctx


def _call(name: str, args: dict[str, Any]) -> dict:
    return call_tool(_require_ctx(), name, args)


@mcp.tool(name="list_exceptions", description=_DESCRIPTIONS["list_exceptions"])
def list_exceptions() -> dict:
    return _call("list_exceptions", {})


@mcp.tool(name="search_bank", description=_DESCRIPTIONS["search_bank"])
def search_bank(
    amount_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
) -> dict:
    return _call(
        "search_bank",
        {"amount_cents": amount_cents, "date_from": date_from, "date_to": date_to, "text": text},
    )


@mcp.tool(name="search_ledger", description=_DESCRIPTIONS["search_ledger"])
def search_ledger(
    amount_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
) -> dict:
    return _call(
        "search_ledger",
        {"amount_cents": amount_cents, "date_from": date_from, "date_to": date_to, "text": text},
    )


@mcp.tool(name="classify", description=_DESCRIPTIONS["classify"])
def classify(record_id: str, category: str, evidence_ids: list[str], rationale: str) -> dict:
    return _call(
        "classify",
        {
            "record_id": record_id,
            "category": category,
            "evidence_ids": evidence_ids,
            "rationale": rationale,
        },
    )


@mcp.tool(name="propose_entry", description=_DESCRIPTIONS["propose_entry"])
def propose_entry(record_id: str, lines: list[dict[str, Any]], rationale: str) -> dict:
    return _call("propose_entry", {"record_id": record_id, "lines": lines, "rationale": rationale})


@mcp.tool(name="escalate", description=_DESCRIPTIONS["escalate"])
def escalate(record_id: str, reason: str) -> dict:
    return _call("escalate", {"record_id": record_id, "reason": reason})


def _resolve_db_path(args: argparse.Namespace) -> Path:
    if args.db:
        return Path(args.db)
    if os.environ.get("RECON_DB"):
        return Path(os.environ["RECON_DB"])
    if args.seed is not None:
        return config.db_path(args.seed)
    raise SystemExit("recon.mcp_server needs --seed, --db, or RECON_DB set")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=None, help="Use data/runs/<seed>/recon.db.")
    parser.add_argument("--db", type=str, default=None, help="Explicit DB path (overrides --seed).")
    parser.add_argument("--run-id", type=str, default=None, help="run_id to tag audit rows with.")
    args = parser.parse_args()

    db_path = _resolve_db_path(args)
    if not db_path.exists():
        raise SystemExit(f"no database at {db_path} -- run `recon run --seed N` first")

    # check_same_thread=False: see recon.db.connection.connect's docstring --
    # the MCP SDK runs each tool call in a worker thread, serialized but not
    # pinned to one OS thread.
    conn = connect(db_path, check_same_thread=False)
    init_context(conn, run_id=args.run_id)
    mcp.run()


if __name__ == "__main__":
    main()
