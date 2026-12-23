from decimal import Decimal

import pytest

from recon.money import fmt, round_half_up, to_cents


def test_to_cents_basic():
    assert to_cents("1234.56") == 123456
    assert to_cents("-90") == -9000
    assert to_cents("0") == 0


def test_to_cents_accepts_decimal():
    assert to_cents(Decimal("4166.67")) == 416667


def test_fmt_positive_and_negative():
    assert fmt(123456) == "$1,234.56"
    assert fmt(-9000) == "-$90.00"
    assert fmt(0) == "$0.00"


def test_fmt_roundtrips_to_cents():
    for cents in (0, 100, -100, 416667, -9000, 123456789):
        s = fmt(cents)
        sign = -1 if s.startswith("-") else 1
        assert to_cents(s.lstrip("-$").replace(",", "")) * sign == cents


def test_round_half_up_interest_accrual_example():
    # $1,000,000 at 5% annual, 30/360 monthly: 100_000_000 * 500 / 10_000 / 12
    exact = Decimal("100000000") * Decimal("500") / Decimal("10000") / Decimal("12")
    assert round_half_up(exact) == 416667


def test_no_float_contract():
    # to_cents must never go through a Python float -- it rejects one explicitly.
    with pytest.raises(TypeError):
        to_cents(1234.56)  # type: ignore[arg-type]
