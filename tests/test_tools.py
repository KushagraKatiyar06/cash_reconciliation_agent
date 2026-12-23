from __future__ import annotations

from recon.accounts import Account
from recon.agent.tools import ToolContext, call_tool
from recon.db import repo
from recon.models import BankTxn, JournalLine, MatchRule


def _ctx(conn, run_id="test-run"):
    return ToolContext(
        conn=conn, run_id=run_id, actor="agent:test", model="test-model", prompt_version="v1"
    )


def _bank(conn, id, amount_cents, date="2026-11-05", reference=None, description="DEBIT"):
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


def _gl(conn, id, amount_cents, date="2026-11-05", reference=None, memo="x"):
    if amount_cents >= 0:
        lines = [
            JournalLine(account=Account.CASH, debit_cents=amount_cents),
            JournalLine(account=Account.ACCOUNTS_RECEIVABLE, credit_cents=amount_cents),
        ]
    else:
        lines = [
            JournalLine(account=Account.ACCOUNTS_PAYABLE, debit_cents=-amount_cents),
            JournalLine(account=Account.CASH, credit_cents=-amount_cents),
        ]
    repo.insert_gl_entry_with_lines(
        conn, entry_id=id, date=date, memo=memo, reference=reference, lines=lines
    )
    conn.commit()


def _audit_count(conn):
    return conn.execute("SELECT COUNT(*) AS c FROM audit_log").fetchone()["c"]


# --- list_exceptions --------------------------------------------------------


def test_list_exceptions_happy_path(conn):
    _bank(conn, "B1", -1000)
    _gl(conn, "G1", 2000)
    ctx = _ctx(conn)
    before = _audit_count(conn)
    result = call_tool(ctx, "list_exceptions", {})
    assert result["ok"] is True
    assert {b["id"] for b in result["bank"]} == {"B1"}
    assert {g["id"] for g in result["ledger"]} == {"G1"}
    assert result["bank"][0]["status"] == "open"
    assert _audit_count(conn) == before + 1


# --- search_bank / search_ledger -------------------------------------------


def test_search_bank_requires_a_filter(conn):
    result = call_tool(_ctx(conn), "search_bank", {})
    assert result["ok"] is False
    assert "filter" in result["error"]


def test_search_bank_by_amount(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    _bank(conn, "B2", -2000, description="WIRE FEE")
    result = call_tool(_ctx(conn), "search_bank", {"amount_cents": 1000})
    assert [r["id"] for r in result["results"]] == ["B1"]


def test_search_ledger_by_text_returns_lines(conn):
    _gl(conn, "G1", -1000, memo="ACH DEBIT VENDOR PAYMENT")
    result = call_tool(_ctx(conn), "search_ledger", {"text": "VENDOR"})
    assert [r["id"] for r in result["results"]] == ["G1"]
    assert result["results"][0]["lines"]


# --- classify ----------------------------------------------------------------


def test_classify_happy_path(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B1"], "rationale": "fee"},
    )
    assert result["ok"] is True
    assert result["treatment"] == "entry"


def test_classify_rejects_unknown_category(conn):
    _bank(conn, "B1", -1000)
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B1", "category": "not_a_category", "evidence_ids": [], "rationale": "x"},
    )
    assert result["ok"] is False


def test_classify_rejects_nonexistent_record(conn):
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B999", "category": "bank_fee", "evidence_ids": [], "rationale": "x"},
    )
    assert result["ok"] is False
    assert "does not exist" in result["error"]


def test_classify_rejects_already_matched_record(conn):
    _bank(conn, "B1", -1000, reference="PO-1")
    _gl(conn, "G1", -1000, reference="PO-1")
    repo.insert_match(conn, bank_id="B1", gl_entry_id="G1", rule=MatchRule.RULE1, run_id=None)
    conn.commit()
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": [], "rationale": "x"},
    )
    assert result["ok"] is False
    assert "already matched" in result["error"]


def test_classify_rejects_missing_evidence_id(conn):
    _bank(conn, "B1", -1000)
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B999"], "rationale": "x"},
    )
    assert result["ok"] is False
    assert "evidence" in result["error"]


def test_classify_valid_match_happy_path(conn):
    _bank(conn, "B1", 1000)
    _gl(conn, "G1", 1000)
    result = call_tool(
        _ctx(conn),
        "classify",
        {
            "record_id": "B1",
            "category": "valid_match",
            "evidence_ids": ["G1"],
            "rationale": "same amount",
        },
    )
    assert result["ok"] is True
    assert repo.is_bank_matched(conn, "B1")
    assert repo.is_gl_matched(conn, "G1")
    assert repo.list_matches(conn)[0]["rule"] == "agent"


def test_classify_valid_match_rejects_amount_mismatch(conn):
    _bank(conn, "B1", 1000)
    _gl(conn, "G1", 2000)
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B1", "category": "valid_match", "evidence_ids": ["G1"], "rationale": "x"},
    )
    assert result["ok"] is False
    assert "amounts do not match" in result["error"]


def test_classify_valid_match_rejects_two_bank_records(conn):
    _bank(conn, "B1", 1000)
    _bank(conn, "B2", 1000)
    result = call_tool(
        _ctx(conn),
        "classify",
        {"record_id": "B1", "category": "valid_match", "evidence_ids": ["B2"], "rationale": "x"},
    )
    assert result["ok"] is False
    assert "one bank record and one ledger record" in result["error"]


def test_classify_twice_on_same_record_rejected(conn):
    _bank(conn, "B1", -1000)
    ctx = _ctx(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "unknown_bank_item", "evidence_ids": [], "rationale": "x"},
    )
    result = call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "unknown_bank_item", "evidence_ids": [], "rationale": "x"},
    )
    assert result["ok"] is False
    assert "already has a finding" in result["error"]


# --- propose_entry -------------------------------------------------------------

_GOOD_FEE_LINES = [
    {"account": "6100", "debit_cents": 1000},
    {"account": "1000", "credit_cents": 1000},
]


def test_propose_entry_happy_path(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    ctx = _ctx(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B1"], "rationale": "fee"},
    )
    result = call_tool(
        ctx,
        "propose_entry",
        {"record_id": "B1", "lines": _GOOD_FEE_LINES, "rationale": "book the fee"},
    )
    assert result["ok"] is True
    assert "proposal_id" in result


def test_propose_entry_requires_prior_classify(conn):
    _bank(conn, "B1", -1000)
    result = call_tool(
        _ctx(conn), "propose_entry", {"record_id": "B1", "lines": [], "rationale": "x"}
    )
    assert result["ok"] is False
    assert "classify" in result["error"]


def test_propose_entry_rejects_escalate_category(conn):
    _bank(conn, "B1", -1000)
    ctx = _ctx(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "unknown_bank_item", "evidence_ids": [], "rationale": "x"},
    )
    result = call_tool(
        ctx, "propose_entry", {"record_id": "B1", "lines": _GOOD_FEE_LINES, "rationale": "x"}
    )
    assert result["ok"] is False
    assert "not 'entry'" in result["error"]


def test_propose_entry_rejects_unbalanced_lines(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    ctx = _ctx(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B1"], "rationale": "fee"},
    )
    bad_lines = [{"account": "6100", "debit_cents": 1000}, {"account": "1000", "credit_cents": 900}]
    result = call_tool(
        ctx, "propose_entry", {"record_id": "B1", "lines": bad_lines, "rationale": "x"}
    )
    assert result["ok"] is False
    assert "debits" in result["error"]


def test_propose_entry_rejects_unknown_account(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    ctx = _ctx(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B1"], "rationale": "fee"},
    )
    bad_lines = [
        {"account": "9999", "debit_cents": 1000},
        {"account": "1000", "credit_cents": 1000},
    ]
    result = call_tool(
        ctx, "propose_entry", {"record_id": "B1", "lines": bad_lines, "rationale": "x"}
    )
    assert result["ok"] is False


def test_propose_entry_twice_rejected(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    ctx = _ctx(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B1"], "rationale": "fee"},
    )
    call_tool(ctx, "propose_entry", {"record_id": "B1", "lines": _GOOD_FEE_LINES, "rationale": "x"})
    result = call_tool(
        ctx, "propose_entry", {"record_id": "B1", "lines": _GOOD_FEE_LINES, "rationale": "x"}
    )
    assert result["ok"] is False
    assert "already has a pending" in result["error"]


# --- escalate ------------------------------------------------------------------


def test_escalate_happy_path(conn):
    _bank(conn, "B1", -1000)
    result = call_tool(_ctx(conn), "escalate", {"record_id": "B1", "reason": "unsupported"})
    assert result["ok"] is True
    assert "escalation_id" in result


def test_escalate_without_prior_classify_is_allowed(conn):
    _bank(conn, "B1", -1000)
    result = call_tool(_ctx(conn), "escalate", {"record_id": "B1", "reason": "weird"})
    assert result["ok"] is True


def test_escalate_rejects_nonexistent_record(conn):
    result = call_tool(_ctx(conn), "escalate", {"record_id": "B999", "reason": "x"})
    assert result["ok"] is False


# --- audit coverage + dispatch -------------------------------------------------


def test_every_tool_call_writes_exactly_one_audit_row_success_and_failure(conn):
    _bank(conn, "B1", -1000, description="SERVICE CHARGE")
    ctx = _ctx(conn)

    before = _audit_count(conn)
    call_tool(
        ctx,
        "classify",
        {"record_id": "B1", "category": "bank_fee", "evidence_ids": ["B1"], "rationale": "fee"},
    )
    assert _audit_count(conn) == before + 1

    before = _audit_count(conn)
    call_tool(
        ctx, "propose_entry", {"record_id": "B1", "lines": [{"account": "9999"}], "rationale": "x"}
    )
    assert _audit_count(conn) == before + 1  # a failing call still writes exactly one row


def test_unknown_tool_name_returns_error_without_raising(conn):
    result = call_tool(_ctx(conn), "delete_everything", {})
    assert result["ok"] is False
    assert "unknown tool" in result["error"]
