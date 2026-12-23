"""Chart of accounts for the core build.

Add-on 3 (month-end close) adds 2100 Interest payable and 7100 Interest
expense for the interest accrual on a synthetic note -- see
docs/addons/03-month-end-close.md. Keep this as the single source of valid
account codes; validation and reporting both import from here instead of
hardcoding strings.
"""

from __future__ import annotations

from enum import StrEnum


class Account(StrEnum):
    CASH = "1000"
    ACCOUNTS_RECEIVABLE = "1200"
    ACCOUNTS_PAYABLE = "2000"
    INTEREST_INCOME = "4100"
    BANK_FEES = "6100"
    INTEREST_PAYABLE = "2100"
    INTEREST_EXPENSE = "7100"


ACCOUNT_NAMES: dict[Account, str] = {
    Account.CASH: "Cash",
    Account.ACCOUNTS_RECEIVABLE: "Accounts receivable",
    Account.ACCOUNTS_PAYABLE: "Accounts payable",
    Account.INTEREST_INCOME: "Interest income",
    Account.BANK_FEES: "Bank fees",
    Account.INTEREST_PAYABLE: "Interest payable",
    Account.INTEREST_EXPENSE: "Interest expense",
}

CASH_ACCOUNT = Account.CASH
