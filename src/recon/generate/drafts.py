"""In-memory draft records used only while generating a seed's data.

Drafts carry a `temp_id` (an opaque label, not shown to anyone) and a
`sort_key` (drawn from the seeded RNG). `generator.py` sorts all drafts by
(date, sort_key) and only then assigns the final sequential ids (B0001...,
G0001...), so a record's final id carries no hint about whether it is a
planted problem -- see docs/data-model.md, "IDs".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_

from recon.models import JournalLine


@dataclass
class BankDraft:
    temp_id: str
    date: date_
    amount_cents: int
    description: str
    reference: str | None
    sort_key: float


@dataclass
class GLDraft:
    temp_id: str
    date: date_
    memo: str
    reference: str | None
    lines: list[JournalLine]
    sort_key: float


@dataclass
class PlantedProblemDraft:
    """One planted problem, referencing drafts by temp_id until generator.py
    resolves them to final record ids for the answer key.
    """

    problem_id: str
    category: str  # Category value
    treatment: str  # Treatment value
    bank_temp_ids: list[str] = field(default_factory=list)
    gl_temp_ids: list[str] = field(default_factory=list)
    amount_cents: int = 0
    expected_lines: list[JournalLine] = field(default_factory=list)
