import pytest
from pydantic import ValidationError

from recon.accounts import Account
from recon.models import TREATMENT, Category, JournalLine, Treatment


def test_journal_line_requires_one_sided():
    line = JournalLine(account=Account.CASH, debit_cents=9000)
    assert line.debit_cents == 9000
    assert line.credit_cents == 0


def test_journal_line_rejects_both_zero():
    with pytest.raises(ValidationError):
        JournalLine(account=Account.CASH)


def test_journal_line_rejects_both_nonzero():
    with pytest.raises(ValidationError):
        JournalLine(account=Account.CASH, debit_cents=100, credit_cents=100)


def test_journal_line_rejects_negative():
    with pytest.raises(ValidationError):
        JournalLine(account=Account.CASH, debit_cents=-100)


def test_every_category_has_a_treatment():
    for category in Category:
        assert category in TREATMENT


def test_escalate_categories():
    assert TREATMENT[Category.BANK_DUPLICATE_CHARGE] == Treatment.ESCALATE
    assert TREATMENT[Category.UNKNOWN_BANK_ITEM] == Treatment.ESCALATE


def test_entry_categories():
    for category in (
        Category.BANK_FEE,
        Category.INTEREST_INCOME,
        Category.BOOK_AMOUNT_ERROR,
        Category.DUPLICATE_BOOK_ENTRY,
    ):
        assert TREATMENT[category] == Treatment.ENTRY
