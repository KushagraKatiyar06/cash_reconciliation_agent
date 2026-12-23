from __future__ import annotations

from recon.accounts import Account
from recon.agent.llm import LLMResponse, ScriptedClient, TextBlock, ToolUseBlock
from recon.agent.loop import run_agent, uncovered_exceptions
from recon.db import repo
from recon.models import BankTxn, JournalLine


def _bank(conn, id, amount_cents, description="x", reference=None, date="2026-11-05"):
    repo.insert_bank_txns(
        conn,
        [
            BankTxn(
                id=id,
                date=date,
                amount_cents=amount_cents,
                description=description,
                reference=reference,
            )
        ],
    )


def _tool_use(call_id, name, **input_):
    return LLMResponse(
        content=[ToolUseBlock(id=call_id, name=name, input=input_)], stop_reason="tool_use"
    )


def _end_turn(text="done"):
    return LLMResponse(content=[TextBlock(text=text)], stop_reason="end_turn")


def test_uncovered_exceptions_starts_as_every_unmatched_record(conn):
    _bank(conn, "B1", -1000)
    _bank(conn, "B2", -2000)
    assert uncovered_exceptions(conn) == ["B1", "B2"]


def test_full_scripted_session_resolves_every_exception(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    _bank(conn, "B2", -2000, description="ACH WD")

    responses = [
        _tool_use("t1", "list_exceptions"),
        _tool_use(
            "t2",
            "classify",
            record_id="B1",
            category="bank_fee",
            evidence_ids=["B1"],
            rationale="fee",
        ),
        _tool_use(
            "t3",
            "propose_entry",
            record_id="B1",
            lines=[
                {"account": "6100", "debit_cents": 1000},
                {"account": "1000", "credit_cents": 1000},
            ],
            rationale="book the fee",
        ),
        _tool_use(
            "t4",
            "classify",
            record_id="B2",
            category="unknown_bank_item",
            evidence_ids=[],
            rationale="no support",
        ),
        _tool_use("t5", "escalate", record_id="B2", reason="unsupported debit"),
        _end_turn(),
    ]
    client = ScriptedClient(responses, model="scripted-test")

    stats = run_agent(conn, client, run_id="r1", month="2026-11")

    assert stats.turns == 6
    assert stats.tool_calls == 5
    assert stats.nudges_sent == 0
    assert stats.uncovered_record_ids == []

    findings = repo.list_findings(conn)
    assert {f.record_id for f in findings} == {"B1", "B2"}
    assert len(repo.list_proposals(conn)) == 1
    assert len(repo.list_escalations(conn)) == 1


def test_nudge_sent_when_items_remain_uncovered(conn):
    _bank(conn, "B1", -1000)  # the model never resolves this one
    client = ScriptedClient([_end_turn()] * 5)

    stats = run_agent(conn, client, run_id="r1", month="2026-11")

    assert stats.nudges_sent == 2
    assert stats.uncovered_record_ids == ["B1"]
    assert len(client.calls) == 3  # initial call + 2 nudges, then it gives up


def test_no_nudge_when_nothing_is_uncovered(conn):
    client = ScriptedClient([_end_turn()])
    stats = run_agent(conn, client, run_id="r1", month="2026-11")
    assert stats.nudges_sent == 0
    assert stats.uncovered_record_ids == []
    assert len(client.calls) == 1


def test_valid_match_evidence_counts_as_covering_both_records(conn):
    _bank(conn, "B1", 1000)
    repo.insert_gl_entry_with_lines(
        conn,
        entry_id="G1",
        date="2026-11-05",
        memo="x",
        lines=[
            JournalLine(account=Account.CASH, debit_cents=1000),
            JournalLine(account=Account.ACCOUNTS_RECEIVABLE, credit_cents=1000),
        ],
    )
    conn.commit()
    client = ScriptedClient(
        [
            _tool_use(
                "t1",
                "classify",
                record_id="B1",
                category="valid_match",
                evidence_ids=["G1"],
                rationale="same amount",
            ),
            _end_turn(),
        ]
    )
    stats = run_agent(conn, client, run_id="r1", month="2026-11")
    assert stats.uncovered_record_ids == []


def test_stats_record_token_usage(conn):
    responses = [
        LLMResponse(
            content=[TextBlock(text="done")],
            stop_reason="end_turn",
            input_tokens=100,
            output_tokens=20,
        )
    ]
    client = ScriptedClient(responses)
    stats = run_agent(conn, client, run_id="r1", month="2026-11")
    assert stats.input_tokens == 100
    assert stats.output_tokens == 20
    assert stats.wall_seconds >= 0
