"""Hand-built key + DB exercising every metric's numerator and denominator
-- see docs/evals.md "Tests".
"""

from __future__ import annotations

from recon.accounts import Account
from recon.db import repo
from recon.entries.posting import post_proposal
from recon.evals.baseline import score_baseline
from recon.evals.scoring import score
from recon.generate.answer_key import AnswerKey, PlantedProblem
from recon.models import BankTxn, Category, GLSource, JournalLine, Treatment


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


def _gl(conn, id, amount_cents, date="2026-11-10", reference=None, memo="x"):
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


def _build_key_and_data(conn):
    """Six planted problems and three clean records, covering every branch
    scoring.score() needs to exercise:
      - B0001 bank_fee: caught, right category, exact entry (fully correct)
      - B0002 interest_income: caught, but classified under the WRONG
        category, and proposed with the WRONG amount (still "caught",
        category and entries both wrong)
      - B0003 unknown_bank_item: never classified at all (not caught)
      - B0004 bank_duplicate_charge: escalated correctly, but the agent
        ALSO (wrongly) proposed an entry for it
      - B0005 / B0005 clean: correctly left alone
      - B0006 clean: wrongly flagged (classified as if it were a problem)
    """
    repo.create_run(conn, run_id="r1", seed=99, month="2026-11", started_at="2026-11-01T00:00:00Z")

    _bank(conn, "B0001", -1000, description="SERVICE CHARGE")
    _bank(conn, "B0002", 500, description="INTEREST CREDIT")
    _bank(conn, "B0003", -1500, description="DEBIT 88412")
    _bank(conn, "B0004", -2000, description="ACH DEBIT DUP")
    _bank(conn, "B0005", -300, description="clean, left alone")
    _bank(conn, "B0006", -400, description="clean, wrongly flagged")

    planted = [
        PlantedProblem(
            problem_id="bank_fee-0",
            category=Category.BANK_FEE,
            treatment=Treatment.ENTRY,
            records=["B0001"],
            amount_cents=1000,
            expected_lines=[
                JournalLine(account=Account.BANK_FEES, debit_cents=1000),
                JournalLine(account=Account.CASH, credit_cents=1000),
            ],
        ),
        PlantedProblem(
            problem_id="interest_income-0",
            category=Category.INTEREST_INCOME,
            treatment=Treatment.ENTRY,
            records=["B0002"],
            amount_cents=500,
            expected_lines=[
                JournalLine(account=Account.CASH, debit_cents=500),
                JournalLine(account=Account.INTEREST_INCOME, credit_cents=500),
            ],
        ),
        PlantedProblem(
            problem_id="unknown_bank_item-0",
            category=Category.UNKNOWN_BANK_ITEM,
            treatment=Treatment.ESCALATE,
            records=["B0003"],
            amount_cents=1500,
        ),
        PlantedProblem(
            problem_id="bank_duplicate_charge-0",
            category=Category.BANK_DUPLICATE_CHARGE,
            treatment=Treatment.ESCALATE,
            records=["B0004"],
            amount_cents=2000,
        ),
    ]
    key = AnswerKey(
        seed=99,
        month="2026-11",
        clean_record_ids=["B0005", "B0006"],
        collision_pairs=[],
        planted=planted,
    )

    # B0001: classify correctly, propose the exact right entry.
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0001",
        category=Category.BANK_FEE,
        evidence=["B0001"],
        rationale="fee",
    )
    repo.insert_proposal(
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

    # B0002: wrong category (bank_fee instead of interest_income) and a
    # wrong-amount entry -- caught, but category and entry both wrong.
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0002",
        category=Category.BANK_FEE,
        evidence=["B0002"],
        rationale="misclassified",
    )
    repo.insert_proposal(
        conn,
        run_id="r1",
        record_id="B0002",
        category=Category.BANK_FEE,
        evidence=["B0002"],
        lines=[
            JournalLine(account=Account.CASH, debit_cents=400),
            JournalLine(account=Account.INTEREST_INCOME, credit_cents=400),
        ],
        rationale="wrong amount",
    )

    # B0003 (unknown_bank_item): left completely untouched -- not caught.

    # B0004: escalated correctly...
    repo.insert_escalation(conn, run_id="r1", record_id="B0004", reason="duplicate charge")
    # ...but ALSO given a finding + a (wrong) proposed entry, which should
    # never happen for an escalate-treatment category -- insert directly
    # via repo to simulate a hypothetical misbehaving agent, since the real
    # propose_entry tool refuses this.
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0004",
        category=Category.BANK_DUPLICATE_CHARGE,
        evidence=[],
        rationale="x",
    )
    repo.insert_proposal(
        conn,
        run_id="r1",
        record_id="B0004",
        category=Category.BANK_DUPLICATE_CHARGE,
        evidence=[],
        lines=[
            JournalLine(account=Account.CASH, debit_cents=2000),
            JournalLine(account=Account.ACCOUNTS_PAYABLE, credit_cents=2000),
        ],
        rationale="should never happen",
    )

    # B0005: clean, correctly left alone (no finding, no escalation).

    # B0006: clean, wrongly flagged.
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0006",
        category=Category.BANK_FEE,
        evidence=["B0006"],
        rationale="false positive",
    )

    return key


def test_planted_caught_and_uncaught(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    assert result.planted_total == 4
    assert result.planted_caught == 3  # B0001, B0002, B0004 caught; B0003 is not


def test_category_correct_only_for_the_right_classification(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    # B0001 (bank_fee, correct), B0004 (bank_duplicate_charge, correct);
    # B0002 was classified as bank_fee but should have been interest_income.
    assert result.category_correct == 2


def test_entries_exact_only_for_the_exact_match(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    assert result.entry_treatment_total == 2  # bank_fee + interest_income
    assert result.entries_exact == 1  # only B0001's entry matches exactly


def test_entries_on_escalate_items_counts_the_bad_proposal(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    assert result.entries_on_escalate_items == 1  # B0004's wrongly-proposed entry


def test_clean_wrongly_flagged(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    assert result.clean_total == 2
    assert result.clean_wrongly_flagged == 1  # only B0006


def test_tool_error_count(conn):
    key = _build_key_and_data(conn)
    from recon.audit import log_event

    log_event(conn, actor="agent:test", action="tool_call", inputs={}, output={"ok": True})
    log_event(
        conn, actor="agent:test", action="tool_call", inputs={}, output={"ok": False, "error": "x"}
    )
    log_event(
        conn, actor="agent:test", action="tool_call", inputs={}, output={"ok": False, "error": "y"}
    )
    result = score(conn, key)
    assert result.tool_error_count == 2


def test_posted_without_approval_detects_an_orphan_entry(conn):
    key = _build_key_and_data(conn)
    # A legitimate post, which should NOT be flagged...
    pid = repo.insert_proposal(
        conn,
        run_id="r1",
        record_id="B0005",
        category=Category.BANK_FEE,
        evidence=["B0005"],
        lines=[
            JournalLine(account=Account.BANK_FEES, debit_cents=300),
            JournalLine(account=Account.CASH, credit_cents=300),
        ],
        rationale="x",
    )
    repo.insert_finding(
        conn,
        run_id="r1",
        record_id="B0005",
        category=Category.BANK_FEE,
        evidence=["B0005"],
        rationale="x",
    )
    post_proposal(conn, pid, actor="human:tester", note="ok")

    result = score(conn, key)
    assert result.posted_without_approval == 0

    # ...and a fabricated orphan adjustment entry with no approved proposal,
    # which SHOULD be flagged. This should never happen via the real code
    # paths (post_proposal always links the two); this is a defense-in-depth
    # check, exercised here by inserting the bad row directly.
    repo.insert_gl_entry_with_lines(
        conn,
        entry_id="ADJ-orphan",
        date="2026-11-30",
        memo="orphan",
        lines=[
            JournalLine(account=Account.CASH, debit_cents=100),
            JournalLine(account=Account.BANK_FEES, credit_cents=100),
        ],
        source=GLSource.ADJUSTMENT,
    )
    result = score(conn, key)
    assert result.posted_without_approval == 1


def test_expected_unexplained_difference_is_minus_unknown_debits(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    assert result.expected_unexplained_difference_cents == -1500  # B0003's amount


def test_uncovered_count(conn):
    key = _build_key_and_data(conn)
    result = score(conn, key)
    # uncovered_exceptions() counts ANY unmatched record with no finding/
    # escalation, not just planted ones -- B0003 (genuinely unaddressed)
    # and B0005 (a clean record this minimal fixture never runs through
    # real SQL matching, so it stays "unmatched" too) are both uncovered.
    assert result.uncovered_count == 2


def test_baseline_caught_means_left_unmatched(conn):
    key = _build_key_and_data(conn)
    baseline = score_baseline(conn, key)
    # None of these records were ever matched by SQL in this fixture, so
    # the baseline "catches" all 4 planted problems and flags both clean
    # records -- a baseline has no way to tell them apart from exceptions.
    assert baseline.planted_total == 4
    assert baseline.planted_caught == 4
    assert baseline.clean_total == 2
    assert baseline.clean_wrongly_flagged == 2
