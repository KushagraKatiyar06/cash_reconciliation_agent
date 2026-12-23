"""The only module allowed to convert between cents and decimal dollar strings.

Every other module stores and passes money as `int` cents. A `float` in a money
field anywhere else in this codebase is a bug -- see docs/conventions.md rule 1.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def to_cents(dollars: str | Decimal) -> int:
    """Parse a decimal dollar amount (e.g. "1234.56" or "-90") into integer cents.

    Uses Decimal so no binary-float rounding ever touches a money value.
    """
    if isinstance(dollars, float):
        raise TypeError("to_cents() never accepts float -- pass a str or Decimal")
    value = dollars if isinstance(dollars, Decimal) else Decimal(dollars)
    cents = (value * 100).to_integral_value(rounding=ROUND_HALF_UP)
    return int(cents)


def fmt(cents: int) -> str:
    """Render integer cents as a signed dollar string, e.g. -9000 -> "-$90.00"."""
    sign = "-" if cents < 0 else ""
    whole, remainder = divmod(abs(cents), 100)
    return f"{sign}${whole:,}.{remainder:02d}"


def round_half_up(value: Decimal) -> int:
    """Round a Decimal number of cents to the nearest integer cent, half up.

    Used for computed amounts (e.g. interest accrual) where the intermediate
    math must stay in Decimal before becoming a stored int.
    """
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))
