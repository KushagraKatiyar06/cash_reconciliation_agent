"""Fixture DB with one of each item type and known amounts -- see
docs/report.md "Tests".
"""

from __future__ import annotations

from recon.accounts import Account
from recon.db import repo
from recon.entries.posting import post_proposal
from recon.models import BankTxn, Category, GLSource, JournalLine
from recon.report import compute_proof


def _bank(conn, id, amount_cents, description="x", reference=None, date="2026-11-10"):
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


def _gl(
    conn, id, amount_cents, date="2026-11-10", reference=None, memo="x", source=GLSource.LEDGER
):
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
        conn, entry_id=id, date=date, memo=memo, reference=reference, lines=lines, source=source
    )
    conn.commit()


def _build_fixture(conn, run_id="r1"):
    """One of each category, with deliberately simple round amounts so the
    expected proof numbers are easy to check by hand.
    """
    repo.create_run(conn, run_id=run_id, seed=1, month="2026-11", started_at="2026-11-01T00:00:00Z")
    # ending_cents must equal opening + sum(bank_txn amounts) for the proof's
    # numbers to be internally consistent, exactly as the real generator
    # builds it -- here that's 1,000,000 + (-2000 - 1000 + 500 - 1500).
    repo.insert_statement(conn, month="2026-11", opening_cents=1_000_000, ending_cents=996_000)

    # Opening balance: $10,000.00
    _gl(conn, "G0000", 1_000_000, date="2026-10-31", source=GLSource.OPENING)

    # --- outstanding check: GL -$50.00, no bank row ---
    _gl(conn, "G0001", -5000, date="2026-11-28")
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id="G0001",
        category=Category.OUTSTANDING_CHECK,
        evidence=["G0001"],
        rationale="not yet cleared",
    )

    # --- deposit in transit: GL +$30.00, no bank row ---
    _gl(conn, "G0002", 3000, date="2026-11-29")
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id="G0002",
        category=Category.DEPOSIT_IN_TRANSIT,
        evidence=["G0002"],
        rationale="not yet shown at bank",
    )

    # --- bank duplicate charge: bank -$20.00 left over, escalated ---
    _bank(conn, "B0001", -2000, description="ACH DEBIT DUP")
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id="B0001",
        category=Category.BANK_DUPLICATE_CHARGE,
        evidence=["B0001"],
        rationale="charged twice",
    )
    repo.insert_escalation(conn, run_id=run_id, record_id="B0001", reason="charged twice")

    # --- bank fee: bank -$10.00, proposal approved ---
    _bank(conn, "B0002", -1000, description="SERVICE CHARGE")
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id="B0002",
        category=Category.BANK_FEE,
        evidence=["B0002"],
        rationale="fee",
    )
    pid_fee = repo.insert_proposal(
        conn,
        run_id=run_id,
        record_id="B0002",
        category=Category.BANK_FEE,
        evidence=["B0002"],
        lines=[
            JournalLine(account=Account.BANK_FEES, debit_cents=1000),
            JournalLine(account=Account.CASH, credit_cents=1000),
        ],
        rationale="book the fee",
    )
    post_proposal(conn, pid_fee, actor="human:tester", note="approved")

    # --- interest income: bank +$5.00, proposal left pending ---
    _bank(conn, "B0003", 500, description="INTEREST CREDIT")
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id="B0003",
        category=Category.INTEREST_INCOME,
        evidence=["B0003"],
        rationale="interest",
    )
    repo.insert_proposal(
        conn,
        run_id=run_id,
        record_id="B0003",
        category=Category.INTEREST_INCOME,
        evidence=["B0003"],
        lines=[
            JournalLine(account=Account.CASH, debit_cents=500),
            JournalLine(account=Account.INTEREST_INCOME, credit_cents=500),
        ],
        rationale="book interest",
    )

    # --- unknown bank item: bank -$15.00, escalated, never adjusted ---
    _bank(conn, "B0004", -1500, description="DEBIT 88412")
    repo.insert_finding(
        conn,
        run_id=run_id,
        record_id="B0004",
        category=Category.UNKNOWN_BANK_ITEM,
        evidence=[],
        rationale="no support",
    )
    repo.insert_escalation(conn, run_id=run_id, record_id="B0004", reason="no support")


def test_proof_numbers_match_hand_calculation(conn):
    _build_fixture(conn)
    proof = compute_proof(conn)

    # Adjusted bank = 996,000 (ending) - 5,000 (outstanding check) + 3,000
    # (deposit in transit) + 2,000 (bank error added back) = 996,000
    assert proof.adjusted_bank_cents == 996_000

    # Book balance = opening 1,000,000 + outstanding check (-5,000, already
    # posted) + deposit in transit (+3,000, already posted) = 998,000
    assert proof.book_balance_cents == 998_000

    # Adjusted book = book balance + approved fee (-1,000) + pending interest
    # (+500) = 997,500
    assert proof.adjusted_book_cents == 997_500
    assert proof.adjusted_book_approved_only_cents == 998_000 - 1000  # only the fee is approved

    # Unexplained difference = 996,000 - 997,500 = -1,500 -- exactly the
    # unknown bank item below, which is the only thing truly unaccounted for.
    assert proof.unexplained_difference_cents == -1_500


def test_unexplained_difference_equals_sum_of_open_items(conn):
    _build_fixture(conn)
    proof = compute_proof(conn)
    open_total = sum(item.amount_cents for item in proof.open_items)
    assert open_total == proof.unexplained_difference_cents
    assert proof.explained_by_open_items is True


def test_unknown_bank_item_is_the_only_open_item_here(conn):
    _build_fixture(conn)
    proof = compute_proof(conn)
    assert [item.record_id for item in proof.open_items] == ["B0004"]
    assert proof.open_items[0].amount_cents == -1500


def test_posting_crosscheck_holds_with_a_pending_item_still_outstanding(conn):
    _build_fixture(conn)
    proof = compute_proof(conn)
    # The interest proposal is still pending (not posted). The cross-check
    # only compares against APPROVED adjustments, so it holds regardless --
    # it's an identity (posted ledger == book + approved), not something
    # that depends on whether anything else is still pending.
    assert proof.posted_cash_balance_cents == proof.adjusted_book_approved_only_cents
    assert proof.posting_crosscheck_ok is True


def test_posting_crosscheck_still_ok_after_approving_the_pending_item(conn):
    _build_fixture(conn)
    pending = [p for p in repo.list_proposals(conn) if p.record_id == "B0003"][0]
    post_proposal(conn, pending.id, actor="human:tester", note="approved too")

    proof = compute_proof(conn)
    assert proof.posting_crosscheck_ok is True
    assert proof.adjusted_book_approved_only_cents == proof.adjusted_book_cents
    assert proof.posted_cash_balance_cents == proof.adjusted_book_cents


def test_rejected_proposal_becomes_an_open_item(conn):
    _build_fixture(conn)
    pending = [p for p in repo.list_proposals(conn) if p.record_id == "B0003"][0]
    from recon.entries.posting import reject_proposal

    reject_proposal(conn, pending.id, actor="human:tester", note="not convinced")

    proof = compute_proof(conn)
    rejected_items = [item for item in proof.open_items if item.status == "rejected"]
    assert len(rejected_items) == 1
    assert rejected_items[0].amount_cents == 500  # same cash effect as if it had been approved

    open_total = sum(item.amount_cents for item in proof.open_items)
    assert open_total == proof.unexplained_difference_cents
    assert proof.explained_by_open_items is True


def test_render_markdown_runs_without_error(conn):
    from recon.report import build_summary, render_markdown

    _build_fixture(conn)
    proof = compute_proof(conn)
    summary = build_summary(conn)
    markdown = render_markdown(proof, summary)
    assert "Reconciliation report" in markdown
    assert "Unexplained difference" in markdown
    assert "B0004" in markdown  # the unknown item shows up as an open item


def test_classified_but_not_yet_proposed_is_an_open_item(conn):
    """Regression test: a finding with an entry-treatment category but no
    proposal yet (e.g. the agent ran out of turns before calling
    propose_entry) must still show up as open -- it is "covered" by a
    finding but nothing has actually cancelled its contribution to the gap.
    Caught live: an open-weight model via UF NaviGator classified several
    exceptions and then ran out of turns before proposing entries for them;
    the proof initially (wrongly) excluded them from open_items entirely,
    making "fully explained" false even though every record was accounted
    for.
    """
    repo.create_run(conn, run_id="r1", seed=1, month="2026-11", started_at="2026-11-01T00:00:00Z")
    repo.insert_statement(conn, month="2026-11", opening_cents=0, ending_cents=-5151)

    # A bank fee, classified but never proposed.
    _bank(conn, "B0001", -5151, description="SERVICE CHARGE")
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        rationale="fee, ran out of turns before proposing",
    )

    proof = compute_proof(conn)
    classified_items = [item for item in proof.open_items if item.status == "classified"]
    assert len(classified_items) == 1
    assert classified_items[0].record_id == "B0001"
    assert classified_items[0].amount_cents == -5151

    open_total = sum(item.amount_cents for item in proof.open_items)
    assert open_total == proof.unexplained_difference_cents
    assert proof.explained_by_open_items is True


def test_book_amount_error_classified_without_proposal_counts_both_sides(conn):
    """The trickiest case: book_amount_error's finding.record_id is one
    side (bank) and its evidence is the other side (a GL entry) -- with no
    proposal yet, BOTH must show up as open items, each with its own raw
    contribution (not some combined "diff" amount, which doesn't exist
    without a proposal to compute it from).
    """
    repo.create_run(conn, run_id="r1", seed=1, month="2026-11", started_at="2026-11-01T00:00:00Z")
    # actual (bank) = -1846.61, booked (GL, overstated) = -1870.81; diff = 24.20
    repo.insert_statement(conn, month="2026-11", opening_cents=0, ending_cents=-184661)
    _bank(conn, "B0001", -184661, description="ACH DEBIT VENDOR PAYMENT", reference="PO-1")
    _gl(conn, "G0001", -187081, reference="PO-1", memo="ACH DEBIT VENDOR PAYMENT")
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0001",
        category=Category.BOOK_AMOUNT_ERROR,
        evidence=["G0001"],
        rationale="overstated outflow, no proposal yet",
    )

    proof = compute_proof(conn)
    statuses = {item.record_id: item.status for item in proof.open_items}
    amounts = {item.record_id: item.amount_cents for item in proof.open_items}
    assert statuses == {"B0001": "classified", "G0001": "uncovered"}
    assert amounts["B0001"] == -184661
    assert amounts["G0001"] == 187081  # -gl.amount_cents

    open_total = sum(item.amount_cents for item in proof.open_items)
    assert open_total == proof.unexplained_difference_cents
    assert proof.explained_by_open_items is True
