"""Date helpers. `month_bounds`/`clamp` are used anywhere a statement month's
first/last day matters (the generator, and posting an adjustment entry dated
the period's month end); `random_date_with_lag` is generator-specific."""

from __future__ import annotations

import calendar
from datetime import date, timedelta


def month_bounds(month: str) -> tuple[date, date]:
    """Parse "YYYY-MM" into (first day, last day) of that month."""
    year, mon = (int(part) for part in month.split("-"))
    start = date(year, mon, 1)
    end = date(year, mon, calendar.monthrange(year, mon)[1])
    return start, end


def clamp(d: date, start: date, end: date) -> date:
    if d < start:
        return start
    if d > end:
        return end
    return d


def random_date_with_lag(rng, start: date, end: date, *, max_lag: int = 3) -> tuple[date, date]:
    """Pick a GL date uniformly in [start, end], then a bank date 0..max_lag
    days later, clipped so the bank date never leaves the month.
    """
    span = (end - start).days
    gl_date = start + timedelta(days=rng.randint(0, span))
    possible_lag = min(max_lag, (end - gl_date).days)
    lag = rng.randint(0, possible_lag)
    bank_date = gl_date + timedelta(days=lag)
    return gl_date, bank_date
