"""The answer key: ground truth for evals, written to a file the agent never
reads (`data/keys/seed_<n>.json`, only `recon/evals/` opens it). See
docs/data-model.md "Answer key" and docs/conventions.md rule 5.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from recon.models import Category, JournalLine, Treatment


class CollisionPair(BaseModel):
    """A clean bank/GL pair the SQL matcher could not pair uniquely, because
    a sibling pair shares its amount within 5 days (docs/accounting.md).
    """

    bank_id: str
    gl_entry_id: str


class PlantedProblem(BaseModel):
    problem_id: str
    category: Category
    treatment: Treatment
    records: list[str]
    amount_cents: int
    expected_lines: list[JournalLine] = []


class AnswerKey(BaseModel):
    seed: int
    month: str
    clean_record_ids: list[str]
    collision_pairs: list[CollisionPair]
    planted: list[PlantedProblem]


def write_key(key: AnswerKey, path: Path) -> None:
    """Write the key as indented, deterministically-ordered JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = key.model_copy(
        update={
            "clean_record_ids": sorted(key.clean_record_ids),
            "collision_pairs": sorted(
                key.collision_pairs, key=lambda c: (c.bank_id, c.gl_entry_id)
            ),
            "planted": sorted(key.planted, key=lambda p: p.problem_id),
        }
    )
    path.write_text(ordered.model_dump_json(indent=2) + "\n", encoding="utf-8")


def read_key(path: Path) -> AnswerKey:
    return AnswerKey.model_validate_json(path.read_text(encoding="utf-8"))
