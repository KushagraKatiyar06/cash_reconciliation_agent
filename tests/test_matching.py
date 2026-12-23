"""Hand-built fixtures for the matching rules -- see docs/matching.md."""

from __future__ import annotations

from pathlib import Path

import pytest

from recon.accounts import Account
from recon.db import repo
from recon.db.connection import connect, init_db
from recon.generate.answer_key import read_key
from recon.generate.generator import generate
from recon.matching.matcher import run_matching
from recon.models import BankTxn, GLSource, JournalLine


def _insert_bank(conn, id, date, amount_cents, reference=None, description="x"):
    txn = BankTxn(
        id=id,
        date=date,
        amount_cents=amount_cents,
        description=description,
        reference=reference,
    )
    repo.insert_bank_txns(
        conn,
        [txn],
    )


def _insert_gl(conn, id, date, amount_cents, reference=None, memo="x"):
    # amount_cents > 0 means a net debit to Cash (money in); < 0 a net credit.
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


def test_rule1_matches_at_gap_0_and_3(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference="PO-1")
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference="PO-1")
    _insert_bank(conn, "B2", "2026-11-10", -2000, reference="PO-2")
    _insert_gl(conn, "G2", "2026-11-07", -2000, reference="PO-2")

    summary = run_matching(conn)
    assert summary.rule1_count == 2
    matches = {m["bank_id"]: m["gl_entry_id"] for m in repo.list_matches(conn)}
    assert matches == {"B1": "G1", "B2": "G2"}


def test_rule1_does_not_match_at_gap_4(conn):
    _insert_bank(conn, "B1", "2026-11-09", -1000, reference="PO-1")
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference="PO-1")

    summary = run_matching(conn)
    assert summary.rule1_count == 0
    # amount+ref match but date gap is only 4, under rule 2's 5-day window and
    # not conflicting on reference, so rule 2 should still pick it up.
    assert summary.rule2_count == 1


def test_rule1_does_not_match_amount_off_by_one_cent(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference="PO-1")
    _insert_gl(conn, "G1", "2026-11-05", -1001, reference="PO-1")

    summary = run_matching(conn)
    assert summary.rule1_count == 0
    assert summary.rule2_count == 0  # amounts differ, rule 2 also requires equal amount
    assert summary.exception_count == 2


def test_rule1_duplicate_gl_picks_lower_gap_then_lower_id(conn):
    # Two GL candidates for one bank row (a payment booked twice). The lower
    # date-gap candidate should win; here G1 is closer in time to B1.
    _insert_bank(conn, "B1", "2026-11-10", -1000, reference="PO-1")
    _insert_gl(conn, "G1", "2026-11-09", -1000, reference="PO-1")  # gap 1
    _insert_gl(conn, "G2", "2026-11-05", -1000, reference="PO-1")  # gap 5, out of rule1 window

    summary = run_matching(conn)
    assert summary.rule1_count == 1
    matches = repo.list_matches(conn)
    assert len(matches) == 1
    assert matches[0]["gl_entry_id"] == "G1"
    assert repo.is_gl_matched(conn, "G2") is False


def test_rule1_duplicate_tiebreak_by_id_when_gap_equal(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference="PO-1")
    _insert_gl(conn, "G2", "2026-11-05", -1000, reference="PO-1")
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference="PO-1")

    summary = run_matching(conn)
    assert summary.rule1_count == 1
    matches = repo.list_matches(conn)
    assert matches[0]["gl_entry_id"] == "G1"  # lower id wins the tie
    assert repo.is_gl_matched(conn, "G2") is False


def test_rule2_matches_blank_reference_at_gap_5(conn):
    _insert_bank(conn, "B1", "2026-11-10", -1000, reference=None)
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference=None)

    summary = run_matching(conn)
    assert summary.rule1_count == 0
    assert summary.rule2_count == 1


def test_rule2_does_not_match_at_gap_6(conn):
    _insert_bank(conn, "B1", "2026-11-11", -1000, reference=None)
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference=None)

    summary = run_matching(conn)
    assert summary.exception_count == 2


def test_rule2_refuses_two_gl_candidates_for_one_bank(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference=None)
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference=None)
    _insert_gl(conn, "G2", "2026-11-06", -1000, reference=None)

    summary = run_matching(conn)
    assert summary.rule1_count == 0
    assert summary.rule2_count == 0
    assert summary.exception_count == 3


def test_rule2_refuses_two_bank_candidates_for_one_gl(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference=None)
    _insert_bank(conn, "B2", "2026-11-06", -1000, reference=None)
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference=None)

    summary = run_matching(conn)
    assert summary.rule2_count == 0
    assert summary.exception_count == 3


def test_rule2_refuses_conflicting_references(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference="A")
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference="B")

    summary = run_matching(conn)
    assert summary.exception_count == 2


def test_rule2_accepts_one_blank_one_set_reference(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference=None)
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference="PO-1")

    summary = run_matching(conn)
    assert summary.rule1_count == 0
    assert summary.rule2_count == 1


def test_no_record_matched_twice(conn):
    _insert_bank(conn, "B1", "2026-11-05", -1000, reference="PO-1")
    _insert_gl(conn, "G1", "2026-11-05", -1000, reference="PO-1")
    _insert_gl(conn, "G2", "2026-11-05", -1000, reference="PO-1")
    _insert_bank(conn, "B2", "2026-11-05", -1000, reference="PO-1")

    run_matching(conn)
    matches = repo.list_matches(conn)
    bank_ids = [m["bank_id"] for m in matches]
    gl_ids = [m["gl_entry_id"] for m in matches]
    assert len(bank_ids) == len(set(bank_ids))
    assert len(gl_ids) == len(set(gl_ids))


def test_opening_entry_never_matched(conn):
    repo.insert_gl_entry_with_lines(
        conn,
        entry_id="G0000",
        date="2026-10-31",
        memo="Opening cash balance",
        lines=[JournalLine(account=Account.CASH, debit_cents=500000)],
        source=GLSource.OPENING,
    )
    conn.commit()
    _insert_bank(conn, "B1", "2026-11-01", 500000, reference=None)

    summary = run_matching(conn)
    assert summary.rule1_count == 0
    assert summary.rule2_count == 0
    assert summary.exception_bank_count == 1
    assert summary.exception_gl_count == 0  # opening entry is source='opening', not an exception


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_day1_checkpoint_only_planted_items_left_unmatched(tmp_path, seed):
    """docs/build-plan.md Phase 3 checkpoint: for seeds 1-3, the set of
    unmatched records equals exactly the planted-unmatched records plus the
    deliberate clean-amount collision pairs.
    """
    db_path = Path(tmp_path) / f"seed{seed}.db"
    key_path = Path(tmp_path) / f"seed{seed}.json"
    c = connect(db_path)
    init_db(c)
    summary = generate(c, seed=seed, month="2026-11", key_path=key_path)
    run_matching(c, run_id=summary.run_id)

    key = read_key(key_path)
    unmatched_bank = {b.id for b in repo.list_unmatched_bank_txns(c)}
    unmatched_gl = {g.entry_id for g in repo.list_unmatched_gl_cash(c)}
    unmatched = unmatched_bank | unmatched_gl

    expected: set[str] = set()
    for cp in key.collision_pairs:
        expected.add(cp.bank_id)
        expected.add(cp.gl_entry_id)
    for problem in key.planted:
        if problem.category.value in ("duplicate_book_entry", "bank_duplicate_charge"):
            # exactly one sibling is left as the exception; accept whichever.
            expected.update(r for r in problem.records if r in unmatched)
        else:
            expected.update(problem.records)

    assert unmatched == expected
    c.close()
