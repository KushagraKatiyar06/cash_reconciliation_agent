"""Entry validation shared by the agent's propose_entry tool and human-run
posting. See docs/approval-and-audit.md "Checks before approval".

Both call sites want the same answer to "is this a legal journal entry", so
there is exactly one implementation. Code validates amounts and accounts --
never the model.
"""

from __future__ import annotations

import sqlite3

from pydantic import ValidationError

from recon.accounts import Account
from recon.db import repo
from recon.models import (
    CASH_LINE_REQUIRED,
    TREATMENT,
    Category,
    Decision,
    JournalLine,
    Proposal,
    Treatment,
)


class EntryValidationError(Exception):
    """Raised with every reason the entry is invalid, not just the first,
    so a caller (the agent, or the approval screen) can show them all.
    """

    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__("; ".join(reasons))


def parse_lines(raw_lines: list[dict]) -> list[JournalLine]:
    """Build JournalLine objects from raw tool-call dicts (e.g. from the
    agent), collecting every line's validation error instead of stopping at
    the first one.
    """
    lines: list[JournalLine] = []
    reasons: list[str] = []
    for i, raw in enumerate(raw_lines):
        try:
            lines.append(JournalLine.model_validate(raw))
        except ValidationError as exc:
            reasons.append(f"line {i}: {exc}")
    if reasons:
        raise EntryValidationError(reasons)
    return lines


def validate_lines(lines: list[JournalLine], *, category: Category | None = None) -> None:
    """Checks that don't need the database: balance, shape, a cash line.

    Each JournalLine's account is already guaranteed to be a real chart-of-
    accounts code and to be one-sided (not both debit and credit) by its
    Pydantic validator -- see docs/data-model.md.

    `category` is optional so every existing call site (none of which knew
    about categories before add-on 3) keeps requiring a Cash line by
    default -- only `interest_accrual` (add-on 3's month-end accrual,
    which never touches Cash on purpose) opts out, via
    `models.CASH_LINE_REQUIRED`.
    """
    reasons: list[str] = []
    if len(lines) < 2:
        reasons.append("an entry must have at least 2 lines")

    total_debits = sum(line.debit_cents for line in lines)
    total_credits = sum(line.credit_cents for line in lines)
    if total_debits != total_credits:
        reasons.append(f"debits ({total_debits}) must equal credits ({total_credits})")

    cash_line_required = category is None or CASH_LINE_REQUIRED[category]
    if cash_line_required and not any(line.account == Account.CASH for line in lines):
        reasons.append("entry must have at least one line on account 1000 Cash")

    if reasons:
        raise EntryValidationError(reasons)


def validate_proposal_for_posting(conn: sqlite3.Connection, proposal: Proposal) -> None:
    """Everything `approve.py` must re-check right before posting -- see
    docs/approval-and-audit.md "Checks before approval". Re-running this at
    post time (not just when the proposal was drafted) is deliberate: the
    database can have changed since.

    `interest_accrual` proposals (add-on 3's month-end close) skip the
    finding-based checks below: they are drafted by code (actor
    `system:close`), not via `classify`, so there is no finding and no bank/
    GL evidence record to look up -- `close.accrual` always drafts them with
    `evidence=[]` for exactly this reason. Every other check (balance, a
    pending decision, no existing approved entry for this record) still
    applies to them unchanged.
    """
    reasons: list[str] = []
    try:
        validate_lines(proposal.lines, category=proposal.category)
    except EntryValidationError as exc:
        reasons.extend(exc.reasons)

    for evidence_id in proposal.evidence:
        if not repo.record_exists(conn, evidence_id):
            reasons.append(f"evidence record {evidence_id} does not exist")

    if proposal.decision != Decision.PENDING:
        reasons.append(f"proposal is already {proposal.decision.value}, not pending")

    others = [
        p for p in repo.list_proposals_for_record(conn, proposal.record_id) if p.id != proposal.id
    ]
    if any(p.decision == Decision.APPROVED for p in others):
        reasons.append(f"record {proposal.record_id} already has an approved entry")

    if proposal.category != Category.INTEREST_ACCRUAL:
        finding = repo.get_finding_for_record(conn, proposal.record_id)
        if finding is None:
            reasons.append(f"record {proposal.record_id} has no finding")
        elif TREATMENT[finding.category] != Treatment.ENTRY:
            reasons.append(
                f"category {finding.category.value} should be escalated, not posted as an entry"
            )

    if reasons:
        raise EntryValidationError(reasons)
