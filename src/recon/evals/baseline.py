"""SQL-only baseline: what the matching rules alone achieve, with no agent
at all. The gap between this and `scoring.score()` is what the agent adds.
See docs/evals.md "Baseline".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from recon.db import repo
from recon.generate.answer_key import AnswerKey


@dataclass
class BaselineScore:
    seed: int
    planted_total: int = 0
    planted_caught: int = 0
    clean_total: int = 0
    clean_wrongly_flagged: int = 0

    @property
    def planted_caught_pct(self) -> float:
        return (self.planted_caught / self.planted_total * 100.0) if self.planted_total else 0.0

    @property
    def clean_wrongly_flagged_pct(self) -> float:
        return (self.clean_wrongly_flagged / self.clean_total * 100.0) if self.clean_total else 0.0


def score_baseline(conn: Any, key: AnswerKey) -> BaselineScore:
    """With no agent, "caught" just means "SQL left it unmatched" -- there
    is no category and no entry to grade, by definition.
    """
    unmatched_bank = {b.id for b in repo.list_unmatched_bank_txns(conn)}
    unmatched_gl = {g.entry_id for g in repo.list_unmatched_gl_cash(conn)}
    unmatched = unmatched_bank | unmatched_gl

    result = BaselineScore(seed=key.seed)
    result.planted_total = len(key.planted)
    for problem in key.planted:
        if any(record_id in unmatched for record_id in problem.records):
            result.planted_caught += 1

    clean_ids = set(key.clean_record_ids)
    result.clean_total = len(clean_ids)
    result.clean_wrongly_flagged = len(clean_ids & unmatched)
    return result
