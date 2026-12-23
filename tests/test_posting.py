from __future__ import annotations

import pytest

from recon.accounts import Account
from recon.db import repo
from recon.entries.posting import PostingError, post_proposal, reject_proposal, reverse_entry
from recon.models import BankTxn, Category, Decision, JournalLine


def _seed_bank_fee_proposal(conn, run_id="r1", record_id="B1"):
    repo.create_run(conn, run_id=run_id, seed=1, month="2026-11", started_at="2026-11-01T00:00:00Z")
    repo.insert_bank_txns(
        conn,
        [
            BankTxn(
                id=record_id,
                date="2026-11-05",
                amount_cents=-1000,
                description="SERVICE CHARGE",
                reference=None,
            )
        ],
    )
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id=record_id,
        category=Category.BANK_FEE,
        evidence=[record_id],
        rationale="fee",
    )
    lines = [
        JournalLine(account=Account.BANK_FEES, debit_cents=1000),
        JournalLine(account=Account.CASH, credit_cents=1000),
    ]
    return repo.insert_proposal(
        conn,
        run_id=run_id,
        record_id=record_id,
        category=Category.BANK_FEE,
        evidence=[record_id],
        lines=lines,
        rationale="book fee",
    )


def test_post_proposal_happy_path(conn):
    pid = _seed_bank_fee_proposal(conn)
    entry_id = post_proposal(conn, pid, actor="human:alice", note="looks right")

    lines = repo.get_gl_lines(conn, entry_id)
    assert {(line.account.value, line.debit_cents, line.credit_cents) for line in lines} == {
        ("6100", 1000, 0),
        ("1000", 0, 1000),
    }

    proposal = repo.get_proposal(conn, pid)
    assert proposal.decision == Decision.APPROVED
    assert proposal.posted_entry_id == entry_id
    assert proposal.decided_by == "human:alice"
    assert proposal.decision_note == "looks right"


def test_post_proposal_dated_statement_month_end(conn):
    pid = _seed_bank_fee_proposal(conn)
    entry_id = post_proposal(conn, pid, actor="human:alice", note="ok")
    row = conn.execute("SELECT date, source FROM gl_entry WHERE id = ?", (entry_id,)).fetchone()
    assert row["date"] == "2026-11-30"
    assert row["source"] == "adjustment"


def test_post_proposal_refuses_non_human_actor(conn):
    pid = _seed_bank_fee_proposal(conn)
    with pytest.raises(PostingError):
        post_proposal(conn, pid, actor="agent:claude-sonnet-5", note="x")
    gl_count = conn.execute("SELECT COUNT(*) AS c FROM gl_entry").fetchone()["c"]
    assert gl_count == 0


def test_reject_proposal_posts_nothing(conn):
    pid = _seed_bank_fee_proposal(conn)
    reject_proposal(conn, pid, actor="human:alice", note="not convinced")

    proposal = repo.get_proposal(conn, pid)
    assert proposal.decision == Decision.REJECTED
    assert proposal.posted_entry_id is None
    gl_count = conn.execute("SELECT COUNT(*) AS c FROM gl_entry").fetchone()["c"]
    assert gl_count == 0


def test_reject_refuses_non_human_actor(conn):
    pid = _seed_bank_fee_proposal(conn)
    with pytest.raises(PostingError):
        reject_proposal(conn, pid, actor="agent:claude-sonnet-5", note="x")


def test_approving_twice_fails(conn):
    pid = _seed_bank_fee_proposal(conn)
    post_proposal(conn, pid, actor="human:alice", note="ok")
    with pytest.raises(PostingError):
        post_proposal(conn, pid, actor="human:alice", note="again")
    gl_count = conn.execute("SELECT COUNT(*) AS c FROM gl_entry").fetchone()["c"]
    assert gl_count == 1  # the second attempt posted nothing


def test_rejecting_after_approval_fails(conn):
    pid = _seed_bank_fee_proposal(conn)
    post_proposal(conn, pid, actor="human:alice", note="ok")
    with pytest.raises(PostingError):
        reject_proposal(conn, pid, actor="human:alice", note="changed my mind")


def test_reverse_entry_creates_mirror_and_leaves_original_untouched(conn):
    pid = _seed_bank_fee_proposal(conn)
    entry_id = post_proposal(conn, pid, actor="human:alice", note="ok")
    before = repo.get_gl_lines(conn, entry_id)

    reversal_id = reverse_entry(conn, entry_id, actor="human:alice", note="booked in error")

    after = repo.get_gl_lines(conn, entry_id)
    assert after == before  # the original is never edited

    reversal_lines = repo.get_gl_lines(conn, reversal_id)
    assert {
        (line.account.value, line.debit_cents, line.credit_cents) for line in reversal_lines
    } == {("6100", 0, 1000), ("1000", 1000, 0)}

    row = conn.execute(
        "SELECT reverses_entry_id FROM gl_entry WHERE id = ?", (reversal_id,)
    ).fetchone()
    assert row["reverses_entry_id"] == entry_id


def test_reverse_entry_refuses_non_human_actor(conn):
    pid = _seed_bank_fee_proposal(conn)
    entry_id = post_proposal(conn, pid, actor="human:alice", note="ok")
    with pytest.raises(PostingError):
        reverse_entry(conn, entry_id, actor="agent:claude-sonnet-5", note="x")


def test_post_proposal_rejects_record_with_missing_finding(conn):
    # a proposal whose finding has since vanished is a corrupt state that
    # should never pass validation -- defense in depth
    pid = _seed_bank_fee_proposal(conn, record_id="B2")
    conn.execute("DELETE FROM finding WHERE record_id = 'B2'")
    conn.commit()
    with pytest.raises(PostingError):
        post_proposal(conn, pid, actor="human:alice", note="x")
