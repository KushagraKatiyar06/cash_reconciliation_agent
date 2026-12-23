"""Builds one seed's full dataset and answer key.

Pipeline: build clean pairs + planted problems as drafts (temp ids) -> sort
all drafts by (date, a seeded random tiebreak) -> assign final sequential ids
-> insert into the database -> write the answer key with temp ids resolved
to final ids. See docs/build-plan.md Phase 2 and docs/data-model.md "IDs".
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from recon.accounts import Account
from recon.audit import log_event
from recon.db import repo
from recon.generate.answer_key import AnswerKey, CollisionPair, PlantedProblem, write_key
from recon.generate.clean import make_clean_pairs
from recon.generate.dates import month_bounds
from recon.generate.drafts import BankDraft, GLDraft
from recon.generate.plant import plant_all
from recon.models import BankTxn, Category, GLSource, JournalLine, Treatment

# Prior-month-end cash balance, assumed already reconciled (docs/accounting.md
# "Opening balances"). $50,000-$500,000 is a plausible operating cash balance
# for the synthetic company this data represents.
OPENING_BALANCE_RANGE_CENTS = (5_000_000, 50_000_000)
OPENING_ENTRY_ID = "G0000"  # reserved id, outside the B0001../G0001.. sequence


@dataclass
class GenerateSummary:
    run_id: str
    seed: int
    month: str
    bank_count: int
    gl_count: int
    planted_count: int


def _assign_ids(drafts: list[BankDraft] | list[GLDraft], prefix: str) -> dict[str, str]:
    """Sort by (date, sort_key) and hand out sequential final ids.

    The sort key is drawn from the seeded RNG when each draft is built, so
    the final id order is deterministic for a given seed but carries no
    information about which drafts are clean vs. planted.
    """
    ordered = sorted(drafts, key=lambda d: (d.date, d.sort_key))
    return {draft.temp_id: f"{prefix}{i:04d}" for i, draft in enumerate(ordered, start=1)}


def generate(
    conn: sqlite3.Connection,
    *,
    seed: int,
    month: str,
    key_path: Path,
    inject: bool = False,
    n_clean: int = 300,
    collisions: int = 2,
    plant_counts: dict[str, int] | None = None,
) -> GenerateSummary:
    rng = random.Random(seed)
    run_id = f"seed{seed}-{month}"
    started_at = datetime.now(UTC).isoformat()

    clean = make_clean_pairs(rng, month, n=n_clean, collisions=collisions)
    bank_planted, gl_planted, problems = plant_all(
        rng, month, clean, counts=plant_counts, inject=inject
    )

    all_bank_drafts = clean.bank_drafts + bank_planted
    all_gl_drafts = clean.gl_drafts + gl_planted

    bank_id_map = _assign_ids(all_bank_drafts, "B")
    gl_id_map = _assign_ids(all_gl_drafts, "G")

    bank_txns = [
        BankTxn(
            id=bank_id_map[draft.temp_id],
            date=draft.date,
            amount_cents=draft.amount_cents,
            description=draft.description,
            reference=draft.reference,
        )
        for draft in all_bank_drafts
    ]
    repo.insert_bank_txns(conn, bank_txns)

    for draft in all_gl_drafts:
        repo.insert_gl_entry_with_lines(
            conn,
            entry_id=gl_id_map[draft.temp_id],
            date=draft.date.isoformat(),
            memo=draft.memo,
            reference=draft.reference,
            lines=draft.lines,
            source=GLSource.LEDGER,
        )

    opening_cents = rng.randint(*OPENING_BALANCE_RANGE_CENTS)
    month_start, _month_end = month_bounds(month)
    prior_month_end = month_start - timedelta(days=1)
    repo.insert_gl_entry_with_lines(
        conn,
        entry_id=OPENING_ENTRY_ID,
        date=prior_month_end.isoformat(),
        memo="Opening cash balance",
        lines=[JournalLine(account=Account.CASH, debit_cents=opening_cents)],
        source=GLSource.OPENING,
    )
    conn.commit()

    ending_cents = opening_cents + sum(b.amount_cents for b in bank_txns)
    repo.insert_statement(conn, month=month, opening_cents=opening_cents, ending_cents=ending_cents)

    repo.create_run(
        conn,
        run_id=run_id,
        seed=seed,
        month=month,
        started_at=started_at,
        model=None,
        prompt_version=None,
    )

    key = _build_answer_key(seed, month, clean, problems, bank_id_map, gl_id_map)
    write_key(key, key_path)

    log_event(
        conn,
        actor="system:generator",
        action="generate",
        inputs={
            "seed": seed,
            "month": month,
            "n_clean": n_clean,
            "collisions": collisions,
            "inject": inject,
        },
        output={
            "bank_count": len(bank_txns),
            "gl_count": len(all_gl_drafts) + 1,  # +1 for the opening entry
            "planted_count": len(problems),
            "opening_cents": opening_cents,
            "ending_cents": ending_cents,
        },
        run_id=run_id,
    )

    return GenerateSummary(
        run_id=run_id,
        seed=seed,
        month=month,
        bank_count=len(bank_txns),
        gl_count=len(all_gl_drafts) + 1,
        planted_count=len(problems),
    )


def _build_answer_key(
    seed: int,
    month: str,
    clean,
    problems,
    bank_id_map: dict[str, str],
    gl_id_map: dict[str, str],
) -> AnswerKey:
    clean_record_ids: list[str] = []
    for bank_temp, gl_temp in clean.clean_pairs:
        clean_record_ids.append(bank_id_map[bank_temp])
        clean_record_ids.append(gl_id_map[gl_temp])

    collision_pairs = [
        CollisionPair(bank_id=bank_id_map[b], gl_entry_id=gl_id_map[g])
        for b, g in clean.collision_pairs
    ]

    planted = [
        PlantedProblem(
            problem_id=p.problem_id,
            category=Category(p.category),
            treatment=Treatment(p.treatment),
            records=[bank_id_map[t] for t in p.bank_temp_ids]
            + [gl_id_map[t] for t in p.gl_temp_ids],
            amount_cents=p.amount_cents,
            expected_lines=p.expected_lines,
        )
        for p in problems
    ]

    return AnswerKey(
        seed=seed,
        month=month,
        clean_record_ids=clean_record_ids,
        collision_pairs=collision_pairs,
        planted=planted,
    )
