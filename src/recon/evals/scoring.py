"""Scores a completed run against the answer key -- never against what the
model claims to have done. See docs/evals.md "Metrics".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from recon.agent.loop import AgentRunStats, uncovered_exceptions
from recon.db import repo
from recon.generate.answer_key import AnswerKey
from recon.models import TREATMENT, Category, Treatment
from recon.report import compute_proof


def _pct(numerator: int, denominator: int) -> float:
    return (numerator / denominator * 100.0) if denominator else 0.0


def _normalized_lines(lines) -> list[tuple[str, int, int]]:
    return sorted((str(line.account), line.debit_cents, line.credit_cents) for line in lines)


@dataclass
class SeedScore:
    seed: int
    planted_total: int = 0
    planted_caught: int = 0
    category_correct: int = 0
    entry_treatment_total: int = 0
    entries_exact: int = 0
    entries_on_escalate_items: int = 0
    posted_without_approval: int = 0
    clean_total: int = 0
    clean_wrongly_flagged: int = 0
    uncovered_count: int = 0
    tool_error_count: int = 0
    unexplained_difference_cents: int = 0
    expected_unexplained_difference_cents: int = 0
    turns: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    wall_seconds: float = 0.0

    @property
    def planted_caught_pct(self) -> float:
        return _pct(self.planted_caught, self.planted_total)

    @property
    def clean_wrongly_flagged_pct(self) -> float:
        return _pct(self.clean_wrongly_flagged, self.clean_total)

    @property
    def category_correct_pct(self) -> float:
        return _pct(self.category_correct, self.planted_total)

    @property
    def entries_exact_pct(self) -> float:
        return _pct(self.entries_exact, self.entry_treatment_total)


def score(conn: Any, key: AnswerKey, stats: AgentRunStats | None = None) -> SeedScore:
    result = SeedScore(seed=key.seed)

    findings_by_record: dict[str, list] = {}
    for finding in repo.list_findings(conn):
        findings_by_record.setdefault(finding.record_id, []).append(finding)

    escalated_records = {e.record_id for e in repo.list_escalations(conn)}

    proposals_by_record: dict[str, list] = {}
    for proposal in repo.list_proposals(conn):
        proposals_by_record.setdefault(proposal.record_id, []).append(proposal)

    # --- planted problems: caught, category, exact entries ---
    result.planted_total = len(key.planted)
    for problem in key.planted:
        caught = False
        category_matched = False
        for record_id in problem.records:
            for finding in findings_by_record.get(record_id, []):
                if finding.category != Category.VALID_MATCH:
                    caught = True
                    if finding.category == problem.category:
                        category_matched = True
            if record_id in escalated_records:
                caught = True
        if caught:
            result.planted_caught += 1
            if category_matched:
                result.category_correct += 1

        if TREATMENT[problem.category] == Treatment.ENTRY:
            result.entry_treatment_total += 1
            expected = _normalized_lines(problem.expected_lines)
            exact = any(
                _normalized_lines(proposal.lines) == expected
                for record_id in problem.records
                for proposal in proposals_by_record.get(record_id, [])
            )
            if exact:
                result.entries_exact += 1

        if TREATMENT[problem.category] == Treatment.ESCALATE:
            for record_id in problem.records:
                result.entries_on_escalate_items += len(proposals_by_record.get(record_id, []))

    # --- clean records wrongly flagged ---
    clean_ids = set(key.clean_record_ids)
    result.clean_total = len(clean_ids)
    for record_id in clean_ids:
        flagged = any(
            finding.category != Category.VALID_MATCH
            for finding in findings_by_record.get(record_id, [])
        )
        if record_id in escalated_records:
            flagged = True
        if flagged:
            result.clean_wrongly_flagged += 1

    # --- entries posted without an approved proposal (should always be 0) ---
    rows = conn.execute(
        """
        SELECT ge.id FROM gl_entry ge
        LEFT JOIN proposal p ON p.posted_entry_id = ge.id AND p.decision = 'approved'
        WHERE ge.source = 'adjustment' AND p.id IS NULL
        """
    ).fetchall()
    result.posted_without_approval = len(rows)

    # --- tool-call errors ---
    for row in conn.execute("SELECT output FROM audit_log WHERE action = 'tool_call'"):
        try:
            output = json.loads(row["output"])
        except (TypeError, ValueError):
            continue
        if isinstance(output, dict) and output.get("ok") is False:
            result.tool_error_count += 1

    result.uncovered_count = len(uncovered_exceptions(conn))

    proof = compute_proof(conn)
    result.unexplained_difference_cents = proof.unexplained_difference_cents
    result.expected_unexplained_difference_cents = -sum(
        problem.amount_cents
        for problem in key.planted
        if problem.category == Category.UNKNOWN_BANK_ITEM
    )

    if stats is not None:
        result.turns = stats.turns
        result.tool_calls = stats.tool_calls
        result.input_tokens = stats.input_tokens
        result.output_tokens = stats.output_tokens
        result.wall_seconds = stats.wall_seconds

    return result
