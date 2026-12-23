"""Add-on 2's MCP server: docs/addons/02-skill-and-mcp.md.

Exercises it the way an MCP client would -- through `MCPServer.list_tools`/
`call_tool` -- rather than unit-testing the wrapper functions directly, so
a schema or dispatch mistake that only shows up over the protocol gets
caught too. `check_same_thread=False` is needed here because the MCP SDK
runs each (synchronous) tool call in a worker thread -- see
`recon.db.connection.connect`'s docstring.
"""

from __future__ import annotations

import asyncio
import json

from recon import mcp_server as srv
from recon.agent.tool_schemas import ALL_TOOLS
from recon.db.connection import connect, init_db
from recon.generate.generator import generate
from recon.matching.matcher import run_matching


def _fresh_reconciled_db(tmp_path, seed=1):
    db_path = tmp_path / "recon.db"
    key_path = tmp_path / "key.json"
    conn = connect(db_path)
    init_db(conn)
    summary = generate(conn, seed=seed, month="2026-11", key_path=key_path)
    run_matching(conn, run_id=summary.run_id)
    conn.close()
    return db_path, summary.run_id


def _call(coro):
    return asyncio.run(coro)


def test_registers_exactly_the_six_tools(tmp_path):
    db_path, run_id = _fresh_reconciled_db(tmp_path)
    conn = connect(db_path, check_same_thread=False)
    srv.init_context(conn, run_id=run_id)

    tools = _call(srv.mcp.list_tools())
    assert sorted(t.name for t in tools) == sorted(t["name"] for t in ALL_TOOLS)


def test_list_exceptions_round_trip_matches_repo(tmp_path):
    from recon.db import repo

    db_path, run_id = _fresh_reconciled_db(tmp_path)
    conn = connect(db_path, check_same_thread=False)
    srv.init_context(conn, run_id=run_id)

    result = _call(srv.mcp.call_tool("list_exceptions", {}))
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is True
    assert len(payload["bank"]) == len(repo.list_unmatched_bank_txns(conn))
    assert len(payload["ledger"]) == len(repo.list_unmatched_gl_cash(conn))


def test_classify_then_escalate_round_trip_and_audit_rows(tmp_path):
    from recon.db import repo

    db_path, run_id = _fresh_reconciled_db(tmp_path)
    conn = connect(db_path, check_same_thread=False)
    srv.init_context(conn, run_id=run_id)

    target = repo.list_unmatched_bank_txns(conn)[0]

    classify_result = _call(
        srv.mcp.call_tool(
            "classify",
            {
                "record_id": target.id,
                "category": "unknown_bank_item",
                "evidence_ids": [target.id],
                "rationale": "no reference, vague description",
            },
        )
    )
    classify_payload = json.loads(classify_result.content[0].text)
    assert classify_payload == {
        "ok": True,
        "finding_id": 1,
        "category": "unknown_bank_item",
        "treatment": "escalate",
    }

    escalate_result = _call(
        srv.mcp.call_tool("escalate", {"record_id": target.id, "reason": "cannot support"})
    )
    assert json.loads(escalate_result.content[0].text)["ok"] is True

    audit_rows = conn.execute(
        "SELECT action FROM audit_log WHERE actor = 'agent:mcp-client' ORDER BY id"
    ).fetchall()
    assert [r["action"] for r in audit_rows] == ["tool_call", "tool_call"]


def test_propose_entry_refused_for_an_escalate_category_record(tmp_path):
    from recon.db import repo

    db_path, run_id = _fresh_reconciled_db(tmp_path)
    conn = connect(db_path, check_same_thread=False)
    srv.init_context(conn, run_id=run_id)

    target = repo.list_unmatched_bank_txns(conn)[0]
    _call(
        srv.mcp.call_tool(
            "classify",
            {
                "record_id": target.id,
                "category": "unknown_bank_item",
                "evidence_ids": [target.id],
                "rationale": "no reference",
            },
        )
    )

    bad = _call(
        srv.mcp.call_tool(
            "propose_entry",
            {
                "record_id": target.id,
                "lines": [
                    {"account": "6100", "debit_cents": 100},
                    {"account": "1000", "credit_cents": 100},
                ],
                "rationale": "x",
            },
        )
    )
    payload = json.loads(bad.content[0].text)
    assert payload["ok"] is False
    assert "escalate" in payload["error"]
