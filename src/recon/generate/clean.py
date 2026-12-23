"""Generates the ~300 clean bank/GL pairs the SQL matching rules should pair
up on their own. See docs/accounting.md "Clean transactions".

A small configurable number of pairs are deliberately made to collide on
amount (same signed amount, dates within 5 days, blank references) so that
matching rule 2 refuses them -- they stay unmatched for the agent to pair
under category `valid_match`. That is what the "clean transactions wrongly
flagged" eval metric actually measures.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta

from recon.accounts import Account
from recon.generate.dates import clamp, month_bounds, random_date_with_lag
from recon.generate.drafts import BankDraft, GLDraft
from recon.models import JournalLine

CUSTOMER_NAMES = [
    "ACME RETAIL",
    "NORTHWIND FOODS",
    "BLUE HARBOR LOGISTICS",
    "SUMMIT ANALYTICS",
    "CASCADE HARDWARE",
    "RIVERBEND MEDICAL",
    "PRAIRIE SOFTWARE",
    "LINDEN CONSULTING",
]

VENDOR_NAMES = [
    "APEX OFFICE SUPPLY",
    "GREENFIELD UTILITIES",
    "STERLING TRANSPORT",
    "MAPLEWOOD PROPERTIES",
    "CLEARVIEW INSURANCE",
    "HARBOR TELECOM",
    "IRONGATE SECURITY",
    "WESTFIELD STAFFING",
]

AMOUNT_RANGE_CENTS = (1500, 500_000)  # $15.00 - $5,000.00
BLANK_REF_PROB = 0.15
KINDS = ("customer_receipt", "vendor_ach_payment", "cleared_check")


@dataclass
class CleanResult:
    bank_drafts: list[BankDraft]
    gl_drafts: list[GLDraft]
    clean_pairs: list[tuple[str, str]]  # (bank_temp_id, gl_temp_id), ALL clean pairs
    collision_pairs: list[tuple[str, str]]  # the ambiguous subset of clean_pairs


def _build_pair(
    rng: random.Random,
    *,
    index: int,
    kind: str,
    amount_cents: int,
    gl_date: date,
    bank_date: date,
    blank_reference: bool,
) -> tuple[BankDraft, GLDraft]:
    """Build one bank+GL draft pair for a given kind, amount and dates."""
    if kind == "customer_receipt":
        reference = f"INV-{rng.randint(10000, 99999)}"
        counterparty = rng.choice(CUSTOMER_NAMES)
        description = f"ACH CREDIT {counterparty}"
        bank_amount = amount_cents
        lines = [
            JournalLine(account=Account.CASH, debit_cents=amount_cents),
            JournalLine(account=Account.ACCOUNTS_RECEIVABLE, credit_cents=amount_cents),
        ]
    elif kind == "vendor_ach_payment":
        reference = f"PO-{rng.randint(10000, 99999)}"
        counterparty = rng.choice(VENDOR_NAMES)
        description = f"ACH DEBIT {counterparty}"
        bank_amount = -amount_cents
        lines = [
            JournalLine(account=Account.ACCOUNTS_PAYABLE, debit_cents=amount_cents),
            JournalLine(account=Account.CASH, credit_cents=amount_cents),
        ]
    elif kind == "cleared_check":
        check_no = rng.randint(1000, 9999)
        reference = f"CHK-{check_no}"
        description = f"CHECK {check_no}"
        bank_amount = -amount_cents
        lines = [
            JournalLine(account=Account.ACCOUNTS_PAYABLE, debit_cents=amount_cents),
            JournalLine(account=Account.CASH, credit_cents=amount_cents),
        ]
    else:
        raise ValueError(f"unknown kind {kind!r}")

    bank_reference = None if blank_reference else reference
    bank = BankDraft(
        temp_id=f"clean-bank-{index}",
        date=bank_date,
        amount_cents=bank_amount,
        description=description,
        reference=bank_reference,
        sort_key=rng.random(),
    )
    gl = GLDraft(
        temp_id=f"clean-gl-{index}",
        date=gl_date,
        memo=description,
        reference=reference,
        lines=lines,
        sort_key=rng.random(),
    )
    return bank, gl


def make_clean_pairs(
    rng: random.Random, month: str, n: int = 300, collisions: int = 2
) -> CleanResult:
    start, end = month_bounds(month)
    n_collision_records = collisions * 2
    n_plain = n - n_collision_records
    if n_plain < 0:
        raise ValueError("n must be >= collisions * 2")

    bank_drafts: list[BankDraft] = []
    gl_drafts: list[GLDraft] = []
    clean_pairs: list[tuple[str, str]] = []
    collision_pairs: list[tuple[str, str]] = []

    for i in range(n_plain):
        kind = rng.choice(KINDS)
        amount = rng.randint(*AMOUNT_RANGE_CENTS)
        gl_date, bank_date = random_date_with_lag(rng, start, end)
        blank_reference = rng.random() < BLANK_REF_PROB
        bank, gl = _build_pair(
            rng,
            index=i,
            kind=kind,
            amount_cents=amount,
            gl_date=gl_date,
            bank_date=bank_date,
            blank_reference=blank_reference,
        )
        bank_drafts.append(bank)
        gl_drafts.append(gl)
        clean_pairs.append((bank.temp_id, gl.temp_id))

    for g in range(collisions):
        idx_a = n_plain + g * 2
        idx_b = idx_a + 1

        kind = rng.choice(KINDS)
        amount = rng.randint(*AMOUNT_RANGE_CENTS)
        gl_date_a, bank_date_a = random_date_with_lag(rng, start, end)

        # Sibling pair: same kind (so the bank sign matches) and same amount,
        # close enough in time that EVERY cross-pair (bank_a/gl_b, bank_b/gl_a)
        # is still within rule 2's 5-day window, so the "exactly one candidate
        # on each side" check fails for both and rule 2 refuses all four.
        offset = rng.choice([-2, -1, 1, 2])
        gl_date_b = clamp(gl_date_a + timedelta(days=offset), start, end)
        lag_b = rng.randint(0, min(2, (end - gl_date_b).days))
        bank_date_b = gl_date_b + timedelta(days=lag_b)

        bank_a, gl_a = _build_pair(
            rng,
            index=idx_a,
            kind=kind,
            amount_cents=amount,
            gl_date=gl_date_a,
            bank_date=bank_date_a,
            blank_reference=True,
        )
        bank_b, gl_b = _build_pair(
            rng,
            index=idx_b,
            kind=kind,
            amount_cents=amount,
            gl_date=gl_date_b,
            bank_date=bank_date_b,
            blank_reference=True,
        )
        gl_a.reference = None  # both sides blank: rule 2 candidate, but ambiguous
        gl_b.reference = None

        bank_drafts.extend([bank_a, bank_b])
        gl_drafts.extend([gl_a, gl_b])
        clean_pairs.extend([(bank_a.temp_id, gl_a.temp_id), (bank_b.temp_id, gl_b.temp_id)])
        collision_pairs.extend([(bank_a.temp_id, gl_a.temp_id), (bank_b.temp_id, gl_b.temp_id)])

    return CleanResult(
        bank_drafts=bank_drafts,
        gl_drafts=gl_drafts,
        clean_pairs=clean_pairs,
        collision_pairs=collision_pairs,
    )
