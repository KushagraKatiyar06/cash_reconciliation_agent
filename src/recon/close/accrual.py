"""The month-end interest accrual on a synthetic note. Code does the math
(CLAUDE.md non-negotiable) -- there is no agent tool for this, and the live
agent can never see `NOTE_ID` (it isn't a bank or GL record, so it never
appears in `list_exceptions` or a search) or choose category
`interest_accrual` (excluded from `tool_schemas` and refused at runtime by
`agent.tools.classify`). See docs/addons/03-month-end-close.md.
"""

from __future__ import annotations

import sqlite3
from decimal import ROUND_HALF_UP, Decimal

from recon.accounts import Account
from recon.audit import log_event
from recon.db import repo
from recon.models import Category, JournalLine

NOTE_ID = "NOTE-001"
NOTE_PRINCIPAL_CENTS = 100_000_000  # $1,000,000.00
NOTE_ANNUAL_RATE_BP = 500  # 5.00% annual, in basis points


def monthly_interest_30_360(principal_cents: int, annual_rate_bp: int) -> int:
    """30/360 monthly interest, rounded half up to the nearest cent.

    $1,000,000 at 5%: 100_000_000 * 500 / 10_000 / 12 = 416,666.66...cents,
    rounds to 416,667 cents ($4,166.67) -- the spec's own worked example.
    `Decimal` only for the intermediate division (never float); the
    returned value is a plain `int` of cents, same as everywhere else.
    """
    principal = Decimal(principal_cents)
    rate = Decimal(annual_rate_bp) / Decimal(10_000)
    monthly = principal * rate / Decimal(12)
    return int(monthly.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def build_accrual_lines(amount_cents: int) -> list[JournalLine]:
    return [
        JournalLine(account=Account.INTEREST_EXPENSE, debit_cents=amount_cents),
        JournalLine(account=Account.INTEREST_PAYABLE, credit_cents=amount_cents),
    ]


def draft_accrual_proposal(
    conn: sqlite3.Connection, *, run_id: str | None, month: str
) -> int | None:
    """Drafts the proposal if `NOTE_ID` doesn't already have one in this
    database, else returns None without touching anything -- "don't draft
    a second accrual for a period that already has one" (the spec's own
    words). Each seed/period's own `recon.db` only ever sees one `recon
    close` run against it in normal use, so "has a proposal already" and
    "has one for this period already" coincide in practice; see
    docs/decisions.md if that assumption ever needs revisiting.

    `evidence=[]`: there is no bank or GL record backing this entry --
    the rationale string documents the computation instead, and
    `entries.validation.validate_proposal_for_posting` is written to never
    require evidence for this category.
    """
    if repo.list_proposals_for_record(conn, NOTE_ID):
        return None

    amount_cents = monthly_interest_30_360(NOTE_PRINCIPAL_CENTS, NOTE_ANNUAL_RATE_BP)
    rationale = (
        f"Monthly interest accrual on {NOTE_ID}: "
        f"${NOTE_PRINCIPAL_CENTS / 100:,.2f} principal at "
        f"{NOTE_ANNUAL_RATE_BP / 100:.2f}% annual, 30/360 basis, for {month}. "
        f"Dr {Account.INTEREST_EXPENSE.value} Interest expense / "
        f"Cr {Account.INTEREST_PAYABLE.value} Interest payable."
    )
    proposal_id = repo.insert_proposal(
        conn,
        run_id=run_id,
        record_id=NOTE_ID,
        category=Category.INTEREST_ACCRUAL,
        evidence=[],
        lines=build_accrual_lines(amount_cents),
        rationale=rationale,
    )
    log_event(
        conn,
        actor="system:close",
        action="propose",
        inputs={"record_id": NOTE_ID, "month": month},
        output={"proposal_id": proposal_id, "amount_cents": amount_cents},
        run_id=run_id,
    )
    return proposal_id
