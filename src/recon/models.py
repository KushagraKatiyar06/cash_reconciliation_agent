"""Shared enums and Pydantic models.

This is the single source of truth for category names, their treatment, and the
shapes that flow between the database, the agent tools, and the report. See
docs/data-model.md and docs/accounting.md for the reasoning behind each field.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, model_validator

from recon.accounts import Account


class Category(StrEnum):
    """Every classification the agent (or the generator's answer key) can
    assign, plus `interest_accrual` -- the one category the agent itself
    can never choose (add-on 3's month-end close drafts it in code, with
    actor `system:close`; `tool_schemas._CATEGORY_ENUM` and
    `agent.tools.classify` both exclude/refuse it). See docs/addons/
    03-month-end-close.md and docs/decisions.md.
    """

    VALID_MATCH = "valid_match"
    OUTSTANDING_CHECK = "outstanding_check"
    DEPOSIT_IN_TRANSIT = "deposit_in_transit"
    BANK_FEE = "bank_fee"
    INTEREST_INCOME = "interest_income"
    BOOK_AMOUNT_ERROR = "book_amount_error"
    DUPLICATE_BOOK_ENTRY = "duplicate_book_entry"
    BANK_DUPLICATE_CHARGE = "bank_duplicate_charge"
    UNKNOWN_BANK_ITEM = "unknown_bank_item"
    INTEREST_ACCRUAL = "interest_accrual"


class Treatment(StrEnum):
    """What a category implies should happen next. Never an inferred string."""

    NONE = "none"  # valid_match: just pairs two records, no further action
    TIMING = "timing"  # reconciling item, no journal entry
    ENTRY = "entry"  # a journal entry should be proposed
    ESCALATE = "escalate"  # a person must resolve it; no entry is ever proposed


TREATMENT: dict[Category, Treatment] = {
    Category.VALID_MATCH: Treatment.NONE,
    Category.OUTSTANDING_CHECK: Treatment.TIMING,
    Category.DEPOSIT_IN_TRANSIT: Treatment.TIMING,
    Category.BANK_FEE: Treatment.ENTRY,
    Category.INTEREST_INCOME: Treatment.ENTRY,
    Category.BOOK_AMOUNT_ERROR: Treatment.ENTRY,
    Category.DUPLICATE_BOOK_ENTRY: Treatment.ENTRY,
    Category.BANK_DUPLICATE_CHARGE: Treatment.ESCALATE,
    Category.UNKNOWN_BANK_ITEM: Treatment.ESCALATE,
    Category.INTEREST_ACCRUAL: Treatment.ENTRY,
}

# Categories whose entry must include a line on Cash (1000) -- every
# bank-reconciliation entry category. `interest_accrual` is deliberately
# excluded: the accrual (Dr 7100 Interest expense / Cr 2100 Interest
# payable) never touches Cash by design (docs/addons/03-month-end-close.md).
# `entries.validation.validate_lines` is category-aware because of this.
CASH_LINE_REQUIRED: dict[Category, bool] = {c: c != Category.INTEREST_ACCRUAL for c in Category}


class Decision(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class MatchRule(StrEnum):
    RULE1 = "rule1"
    RULE2 = "rule2"
    AGENT = "agent"


class GLSource(StrEnum):
    OPENING = "opening"
    LEDGER = "ledger"
    ADJUSTMENT = "adjustment"


class JournalLine(BaseModel):
    """One debit or credit line of a journal entry. Exactly one side is nonzero."""

    account: Account
    debit_cents: int = 0
    credit_cents: int = 0

    @model_validator(mode="after")
    def _one_sided(self) -> JournalLine:
        if self.debit_cents < 0 or self.credit_cents < 0:
            raise ValueError("debit_cents and credit_cents must both be >= 0")
        if (self.debit_cents == 0) == (self.credit_cents == 0):
            raise ValueError("exactly one of debit_cents/credit_cents must be > 0")
        return self


class BankTxn(BaseModel):
    id: str
    date: date
    amount_cents: int
    description: str
    reference: str | None = None


class GLCash(BaseModel):
    """One ledger entry that has a line touching Cash (1000), with that line's
    net cash effect precomputed (debit_cents - credit_cents) -- see the
    `gl_cash` view in docs/data-model.md.
    """

    entry_id: str
    date: date
    memo: str
    reference: str | None = None
    source: GLSource
    amount_cents: int


class Finding(BaseModel):
    record_id: str
    category: Category
    evidence: list[str]
    rationale: str


class Proposal(BaseModel):
    id: int | None = None
    run_id: str | None = None
    record_id: str
    category: Category
    evidence: list[str]
    lines: list[JournalLine]
    rationale: str
    decision: Decision = Decision.PENDING
    decided_by: str | None = None
    decided_at: str | None = None
    decision_note: str | None = None
    posted_entry_id: str | None = None


class Escalation(BaseModel):
    id: int | None = None
    record_id: str
    reason: str
    status: str = "open"
