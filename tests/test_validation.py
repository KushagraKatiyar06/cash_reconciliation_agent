from __future__ import annotations

import pytest

from recon.accounts import Account
from recon.db import repo
from recon.entries.validation import (
    EntryValidationError,
    parse_lines,
    validate_lines,
    validate_proposal_for_posting,
)
from recon.models import BankTxn, Category, Decision, JournalLine


def _line(account, debit=0, credit=0):
    return JournalLine(account=account, debit_cents=debit, credit_cents=credit)


def test_balanced_entry_with_cash_line_is_valid():
    lines = [_line(Account.CASH, debit=1000), _line(Account.ACCOUNTS_RECEIVABLE, credit=1000)]
    validate_lines(lines)  # must not raise


def test_unbalanced_entry_rejected():
    lines = [_line(Account.CASH, debit=1000), _line(Account.ACCOUNTS_RECEIVABLE, credit=900)]
    with pytest.raises(EntryValidationError) as exc:
        validate_lines(lines)
    assert any("debits" in r for r in exc.value.reasons)


def test_single_line_entry_rejected():
    lines = [_line(Account.CASH, debit=1000)]
    with pytest.raises(EntryValidationError) as exc:
        validate_lines(lines)
    assert any("at least 2 lines" in r for r in exc.value.reasons)


def test_entry_with_no_cash_line_rejected():
    lines = [
        _line(Account.ACCOUNTS_RECEIVABLE, debit=1000),
        _line(Account.ACCOUNTS_PAYABLE, credit=1000),
    ]
    with pytest.raises(EntryValidationError) as exc:
        validate_lines(lines)
    assert any("Cash" in r for r in exc.value.reasons)


def test_parse_lines_rejects_unknown_account():
    with pytest.raises(EntryValidationError):
        parse_lines([{"account": "9999", "debit_cents": 100}])


def test_parse_lines_rejects_two_sided_line():
    with pytest.raises(EntryValidationError):
        parse_lines([{"account": "1000", "debit_cents": 100, "credit_cents": 100}])


def test_parse_lines_rejects_zero_line():
    with pytest.raises(EntryValidationError):
        parse_lines([{"account": "1000"}])


def test_parse_lines_collects_every_error_not_just_the_first():
    with pytest.raises(EntryValidationError) as exc:
        parse_lines([{"account": "9999"}, {"account": "1000", "debit_cents": 1, "credit_cents": 1}])
    assert len(exc.value.reasons) == 2


def _seed_record_and_finding(conn, record_id, category):
    repo.insert_bank_txns(
        conn,
        [
            BankTxn(
                id=record_id, date="2026-11-05", amount_cents=-1000, description="x", reference=None
            )
        ],
    )
    repo.insert_finding(
        conn,
        run_id=None,
        record_id=record_id,
        category=category,
        evidence=[record_id],
        rationale="r",
    )


def test_validate_proposal_for_posting_happy_path(conn):
    _seed_record_and_finding(conn, "B0001", Category.BANK_FEE)
    lines = [_line(Account.BANK_FEES, debit=1000), _line(Account.CASH, credit=1000)]
    pid = repo.insert_proposal(
        conn,
        run_id=None,
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        lines=lines,
        rationale="r",
    )
    proposal = repo.get_proposal(conn, pid)
    validate_proposal_for_posting(conn, proposal)  # must not raise


def test_validate_proposal_for_posting_rejects_missing_evidence(conn):
    _seed_record_and_finding(conn, "B0001", Category.BANK_FEE)
    lines = [_line(Account.BANK_FEES, debit=1000), _line(Account.CASH, credit=1000)]
    pid = repo.insert_proposal(
        conn,
        run_id=None,
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001", "B9999"],
        lines=lines,
        rationale="r",
    )
    proposal = repo.get_proposal(conn, pid)
    with pytest.raises(EntryValidationError) as exc:
        validate_proposal_for_posting(conn, proposal)
    assert any("B9999" in r for r in exc.value.reasons)


def test_validate_proposal_for_posting_rejects_already_approved(conn):
    _seed_record_and_finding(conn, "B0001", Category.BANK_FEE)
    lines = [_line(Account.BANK_FEES, debit=1000), _line(Account.CASH, credit=1000)]
    pid = repo.insert_proposal(
        conn,
        run_id=None,
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        lines=lines,
        rationale="r",
    )
    repo.update_proposal_decision(
        conn,
        pid,
        decision=Decision.APPROVED,
        decided_by="human:x",
        decided_at="2026-11-30T00:00:00Z",
        decision_note="ok",
    )
    proposal = repo.get_proposal(conn, pid)
    with pytest.raises(EntryValidationError) as exc:
        validate_proposal_for_posting(conn, proposal)
    assert any("already" in r for r in exc.value.reasons)


def test_validate_proposal_for_posting_rejects_escalate_category(conn):
    _seed_record_and_finding(conn, "B0001", Category.UNKNOWN_BANK_ITEM)
    lines = [_line(Account.CASH, debit=1000), _line(Account.ACCOUNTS_PAYABLE, credit=1000)]
    pid = repo.insert_proposal(
        conn,
        run_id=None,
        record_id="B0001",
        category=Category.UNKNOWN_BANK_ITEM,
        evidence=["B0001"],
        lines=lines,
        rationale="r",
    )
    proposal = repo.get_proposal(conn, pid)
    with pytest.raises(EntryValidationError) as exc:
        validate_proposal_for_posting(conn, proposal)
    assert any("escalated" in r for r in exc.value.reasons)
