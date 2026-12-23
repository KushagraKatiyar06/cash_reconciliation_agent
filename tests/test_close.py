"""Add-on 3 (month-end close): docs/addons/03-month-end-close.md.

CLI wiring (`recon close`/`recon evidence`/`recon verify-evidence`) follows
this codebase's existing convention of testing the underlying functions
directly rather than the typer layer (no other command has a CLI-level
test either) -- it was also exercised manually end to end, including
`recon approve` posting the accrual and a second `recon evidence` snapshot.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from recon.accounts import Account
from recon.agent.tool_schemas import ALL_TOOLS
from recon.agent.tools import ToolContext, call_tool
from recon.close.accrual import (
    NOTE_ID,
    NOTE_PRINCIPAL_CENTS,
    build_accrual_lines,
    draft_accrual_proposal,
    monthly_interest_30_360,
)
from recon.close.checklist import Checklist, render_table, write_checklist
from recon.close.evidence import verify_evidence, write_evidence
from recon.db import repo
from recon.entries.posting import post_proposal
from recon.entries.validation import (
    EntryValidationError,
    validate_lines,
    validate_proposal_for_posting,
)
from recon.models import BankTxn, Category, Decision, JournalLine, Proposal

# ---------------------------------------------------------------------------
# accrual
# ---------------------------------------------------------------------------


def test_monthly_interest_matches_the_spec_worked_example():
    assert monthly_interest_30_360(NOTE_PRINCIPAL_CENTS, 500) == 416_667


def test_monthly_interest_rounds_half_up_at_the_boundary():
    # 1 cent at 600% annual: 1 * 60000/10000/12 = 0.5 exactly -> rounds to 1.
    assert monthly_interest_30_360(1, 60_000) == 1


def test_monthly_interest_rounds_down_below_the_boundary():
    assert monthly_interest_30_360(100, 1) == 0  # 100 * 0.0001 / 12, well under half a cent


def test_build_accrual_lines_balances_and_has_no_cash_line():
    lines = build_accrual_lines(416_667)
    assert sum(line.debit_cents for line in lines) == sum(line.credit_cents for line in lines)
    assert not any(line.account == Account.CASH for line in lines)
    assert {line.account for line in lines} == {Account.INTEREST_EXPENSE, Account.INTEREST_PAYABLE}


def test_draft_accrual_proposal_is_drafted_once_per_db(conn):
    first_id = draft_accrual_proposal(conn, run_id="r1", month="2026-11")
    assert first_id is not None

    proposal = repo.get_proposal(conn, first_id)
    assert proposal.category == Category.INTEREST_ACCRUAL
    assert proposal.record_id == NOTE_ID
    assert proposal.evidence == []
    assert proposal.decision == Decision.PENDING

    second_id = draft_accrual_proposal(conn, run_id="r1", month="2026-11")
    assert second_id is None
    assert len(repo.list_proposals_for_record(conn, NOTE_ID)) == 1


# ---------------------------------------------------------------------------
# validation is category-aware
# ---------------------------------------------------------------------------


def test_validate_lines_requires_cash_line_by_default():
    lines = build_accrual_lines(1000)
    with pytest.raises(EntryValidationError, match="Cash"):
        validate_lines(lines)  # no category given -> old, cash-requiring behavior


def test_validate_lines_allows_no_cash_line_for_interest_accrual():
    lines = build_accrual_lines(1000)
    validate_lines(lines, category=Category.INTEREST_ACCRUAL)  # must not raise


def test_validate_lines_still_requires_cash_line_for_other_categories():
    lines = build_accrual_lines(1000)
    with pytest.raises(EntryValidationError, match="Cash"):
        validate_lines(lines, category=Category.BANK_FEE)


def test_validate_proposal_for_posting_skips_finding_check_for_accrual(conn):
    proposal_id = draft_accrual_proposal(conn, run_id="r1", month="2026-11")
    proposal = repo.get_proposal(conn, proposal_id)
    validate_proposal_for_posting(conn, proposal)  # must not raise: no finding exists


def test_validate_proposal_for_posting_still_requires_a_finding_for_other_categories(conn):
    proposal = Proposal(
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        lines=build_accrual_lines(1000),
        rationale="x",
        decision=Decision.PENDING,
    )
    with pytest.raises(EntryValidationError, match="no finding"):
        validate_proposal_for_posting(conn, proposal)


# ---------------------------------------------------------------------------
# the agent can never choose interest_accrual
# ---------------------------------------------------------------------------


def test_interest_accrual_excluded_from_the_classify_tool_schema():
    classify_schema = next(t for t in ALL_TOOLS if t["name"] == "classify")
    category_enum = classify_schema["input_schema"]["properties"]["category"]["enum"]
    assert "interest_accrual" not in category_enum


def test_classify_tool_refuses_interest_accrual_even_if_passed_explicitly(conn):
    repo.insert_bank_txns(
        conn,
        [
            BankTxn(
                id="B0001", date="2026-11-01", amount_cents=-1000, description="x", reference=None
            )
        ],
    )
    ctx = ToolContext(conn=conn, run_id="r1", actor="agent:test-model")
    result = call_tool(
        ctx,
        "classify",
        {
            "record_id": "B0001",
            "category": "interest_accrual",
            "evidence_ids": ["B0001"],
            "rationale": "trying to sneak it in",
        },
    )
    assert result["ok"] is False
    assert "interest_accrual" in result["error"]


# ---------------------------------------------------------------------------
# checklist
# ---------------------------------------------------------------------------


def test_checklist_add_and_all_done_or_waiting():
    checklist = Checklist(period="2026-11", seed=1)
    checklist.add("match", "done", "32 exceptions")
    checklist.add("approval", "waiting_for_approval", "1 pending")
    assert checklist.all_done_or_waiting is True

    checklist.add("agent", "failed", "boom")
    assert checklist.all_done_or_waiting is False


def test_checklist_renders_and_writes_json(tmp_path):
    checklist = Checklist(period="2026-11", seed=1, run_id="r1")
    checklist.add("match", "done", "ok")
    table = render_table(checklist)
    assert table.row_count == 1

    path = tmp_path / "checklist.json"
    write_checklist(checklist, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["period"] == "2026-11"
    assert data["steps"][0]["name"] == "match"


# ---------------------------------------------------------------------------
# evidence
# ---------------------------------------------------------------------------


def _db_path_of(conn: sqlite3.Connection) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()[2])


def _seed_two_proposals(conn: sqlite3.Connection) -> tuple[int, int | None]:
    repo.insert_bank_txns(
        conn,
        [
            BankTxn(
                id="B0001", date="2026-11-01", amount_cents=-1000, description="fee", reference=None
            )
        ],
    )
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        rationale="fee",
    )
    p1 = repo.insert_proposal(
        conn,
        run_id="r1",
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        lines=[
            JournalLine(account=Account.BANK_FEES, debit_cents=1000),
            JournalLine(account=Account.CASH, credit_cents=1000),
        ],
        rationale="fee",
    )
    p2 = draft_accrual_proposal(conn, run_id="r1", month="2026-11")
    return p1, p2


def test_write_evidence_then_verify_evidence_is_clean(tmp_path, conn):
    db_path = _db_path_of(conn)
    _seed_two_proposals(conn)
    out_dir = tmp_path / "evidence"
    write_evidence(conn, period="2026-11", run_id="r1", seed=1, out_dir=out_dir, db_path=db_path)

    assert (out_dir / "manifest.json").exists()
    assert (out_dir / "proposals.json").exists()
    assert (out_dir / "recon.db").exists()

    assert verify_evidence(out_dir) == []


def test_verify_evidence_catches_a_tampered_file(tmp_path, conn):
    db_path = _db_path_of(conn)
    _seed_two_proposals(conn)
    out_dir = tmp_path / "evidence"
    write_evidence(conn, period="2026-11", run_id="r1", seed=1, out_dir=out_dir, db_path=db_path)

    # Tamper a file that was actually part of the write (and so is in
    # manifest.json) -- report.md is only copied in when a report_path is
    # given, which this test doesn't do.
    (out_dir / "proposals.json").write_text("tampered", encoding="utf-8")
    problems = verify_evidence(out_dir)
    assert any("proposals.json" in p for p in problems)


def test_verify_evidence_catches_a_posted_entry_whose_lines_were_altered(tmp_path, conn):
    db_path = _db_path_of(conn)
    p1, _p2 = _seed_two_proposals(conn)
    posted_id = post_proposal(conn, p1, actor="human:tester", note="approved")

    out_dir = tmp_path / "evidence"
    write_evidence(conn, period="2026-11", run_id="r1", seed=1, out_dir=out_dir, db_path=db_path)
    assert verify_evidence(out_dir) == []  # clean before tampering

    # Tamper the evidence DB COPY directly. The backup API also copies the
    # append-only triggers, so a direct UPDATE is correctly refused there
    # too (a second layer of defense); drop the trigger first to simulate
    # an attacker working around that, which is the scenario
    # verify_evidence's cross-check exists to catch.
    copy_conn = sqlite3.connect(out_dir / "recon.db")
    copy_conn.execute("DROP TRIGGER gl_line_no_update")
    copy_conn.execute(
        "UPDATE gl_line SET debit_cents = 999999 WHERE entry_id = ? AND debit_cents > 0",
        (posted_id,),
    )
    copy_conn.commit()
    copy_conn.close()

    problems = verify_evidence(out_dir)
    assert any("posted lines differ" in p for p in problems)
