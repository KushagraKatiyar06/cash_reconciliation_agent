"""Computes and renders the reconciliation proof. See docs/report.md and the
formula in docs/accounting.md "The proof".

This module runs no fresh business logic of its own -- it only reads back
what the matcher, the agent, and approval already decided, and lays the
numbers out the way the spec's formula does. It never forces the two sides
to agree; an unexplained difference is printed, not hidden.

Sign convention used throughout (see docs/accounting.md): every item's
`amount_cents` here is its CONTRIBUTION to the total it sits under, not
always the record's raw amount -- e.g. a bank error's contribution to
`adjusted_bank_cents` is the amount added back, the negative of the
duplicate charge itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from recon.accounts import Account
from recon.audit import log_event
from recon.db import repo
from recon.models import TREATMENT, Category, Decision, Treatment

PROOF_REPORT_FILENAME = "report.md"


class ProofItem(BaseModel):
    record_id: str
    date: str = ""
    description: str = ""
    amount_cents: int
    status: str | None = None


class Proof(BaseModel):
    bank_ending_cents: int
    deposits_in_transit: list[ProofItem] = []
    outstanding_checks: list[ProofItem] = []
    bank_errors: list[ProofItem] = []
    adjusted_bank_cents: int

    book_balance_cents: int
    book_adjustments: list[ProofItem] = []
    adjusted_book_cents: int
    adjusted_book_approved_only_cents: int

    open_items: list[ProofItem] = []
    unexplained_difference_cents: int
    explained_by_open_items: bool

    posted_cash_balance_cents: int
    posting_crosscheck_ok: bool


class ReportSummary(BaseModel):
    seed: int | None = None
    month: str | None = None
    run_id: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    rule1_count: int = 0
    rule2_count: int = 0
    agent_match_count: int = 0
    exception_count: int = 0
    agent_turns: int | None = None
    agent_tool_calls: int | None = None
    agent_input_tokens: int | None = None
    agent_output_tokens: int | None = None
    agent_wall_seconds: float | None = None
    escalations: list[ProofItem] = []
    proposals: list[ProofItem] = []


def _cash_line_effect(lines) -> int:
    return sum(
        line.debit_cents - line.credit_cents for line in lines if line.account == Account.CASH
    )


def compute_proof(conn: Any) -> Proof:
    statement = repo.get_any_statement(conn)
    bank_ending_cents = statement["ending_cents"] if statement else 0
    adjusted_bank_cents = bank_ending_cents

    findings = repo.list_findings(conn)
    deposits_in_transit: list[ProofItem] = []
    outstanding_checks: list[ProofItem] = []
    bank_errors: list[ProofItem] = []

    for finding in findings:
        if finding.category == Category.DEPOSIT_IN_TRANSIT:
            gl = repo.get_gl_cash_one(conn, finding.record_id)
            if gl:
                deposits_in_transit.append(
                    ProofItem(
                        record_id=gl.entry_id,
                        date=str(gl.date),
                        description=gl.memo,
                        amount_cents=gl.amount_cents,
                    )
                )
                adjusted_bank_cents += gl.amount_cents
        elif finding.category == Category.OUTSTANDING_CHECK:
            gl = repo.get_gl_cash_one(conn, finding.record_id)
            if gl:
                outstanding_checks.append(
                    ProofItem(
                        record_id=gl.entry_id,
                        date=str(gl.date),
                        description=gl.memo,
                        amount_cents=gl.amount_cents,
                    )
                )
                adjusted_bank_cents += gl.amount_cents
        elif finding.category == Category.BANK_DUPLICATE_CHARGE:
            bank = repo.get_bank_txn(conn, finding.record_id)
            if bank:
                add_back = -bank.amount_cents
                bank_errors.append(
                    ProofItem(
                        record_id=bank.id,
                        date=str(bank.date),
                        description=bank.description,
                        amount_cents=add_back,
                    )
                )
                adjusted_bank_cents += add_back

    book_balance_cents = repo.gl_cash_balance(conn, sources=("opening", "ledger"))
    all_proposals = repo.list_proposals(conn)
    book_adjustments: list[ProofItem] = []
    adjusted_book_cents = book_balance_cents
    adjusted_book_approved_only_cents = book_balance_cents

    for proposal in all_proposals:
        effect = _cash_line_effect(proposal.lines)
        book_adjustments.append(
            ProofItem(
                record_id=proposal.record_id,
                description=proposal.rationale,
                amount_cents=effect,
                status=proposal.decision.value,
            )
        )
        if proposal.decision in (Decision.PENDING, Decision.APPROVED):
            adjusted_book_cents += effect
        if proposal.decision == Decision.APPROVED:
            adjusted_book_approved_only_cents += effect

    # A record's raw contribution to the gap is cancelled only once an
    # actual adjustment has been applied: a timing finding (already folded
    # into adjusted_bank above), a bank_duplicate_charge finding (same), or
    # an entry-treatment finding with a PENDING or APPROVED proposal
    # (already folded into adjusted_book above). Anything else -- no
    # finding at all, a finding with no proposal yet, or a rejected
    # proposal -- is still open, whichever side of the exception it's on.
    # This has to be checked per unmatched record (not just per finding):
    # a book_amount_error's own record and its evidence counterpart are
    # two separate unmatched records that must each be judged.
    findings_by_record = {finding.record_id: finding for finding in findings}
    resolved: set[str] = set()
    for finding in findings:
        treatment = TREATMENT[finding.category]
        if treatment == Treatment.TIMING or finding.category == Category.BANK_DUPLICATE_CHARGE:
            resolved.add(finding.record_id)
        elif treatment == Treatment.ENTRY:
            proposals = repo.list_proposals_for_record(conn, finding.record_id)
            if any(p.decision in (Decision.PENDING, Decision.APPROVED) for p in proposals):
                resolved.add(finding.record_id)
                resolved.update(finding.evidence)

    def _status_for(record_id: str) -> str:
        finding = findings_by_record.get(record_id)
        if finding is None:
            return "uncovered"
        if finding.category == Category.UNKNOWN_BANK_ITEM:
            return "unknown"
        proposals = repo.list_proposals_for_record(conn, record_id)
        if proposals and all(p.decision == Decision.REJECTED for p in proposals):
            return "rejected"
        return "classified"  # has a finding, entry treatment, no proposal yet

    open_items: list[ProofItem] = []
    for bank in repo.list_unmatched_bank_txns(conn):
        if bank.id in resolved:
            continue
        open_items.append(
            ProofItem(
                record_id=bank.id,
                date=str(bank.date),
                description=bank.description,
                amount_cents=bank.amount_cents,
                status=_status_for(bank.id),
            )
        )
    for gl in repo.list_unmatched_gl_cash(conn):
        if gl.entry_id in resolved:
            continue
        open_items.append(
            ProofItem(
                record_id=gl.entry_id,
                date=str(gl.date),
                description=gl.memo,
                amount_cents=-gl.amount_cents,
                status=_status_for(gl.entry_id),
            )
        )

    unexplained_difference_cents = adjusted_bank_cents - adjusted_book_cents
    open_items_total = sum(item.amount_cents for item in open_items)
    explained_by_open_items = unexplained_difference_cents == open_items_total

    posted_cash_balance_cents = repo.gl_cash_balance(
        conn, sources=("opening", "ledger", "adjustment")
    )
    posting_crosscheck_ok = posted_cash_balance_cents == adjusted_book_approved_only_cents

    return Proof(
        bank_ending_cents=bank_ending_cents,
        deposits_in_transit=deposits_in_transit,
        outstanding_checks=outstanding_checks,
        bank_errors=bank_errors,
        adjusted_bank_cents=adjusted_bank_cents,
        book_balance_cents=book_balance_cents,
        book_adjustments=book_adjustments,
        adjusted_book_cents=adjusted_book_cents,
        adjusted_book_approved_only_cents=adjusted_book_approved_only_cents,
        open_items=open_items,
        unexplained_difference_cents=unexplained_difference_cents,
        explained_by_open_items=explained_by_open_items,
        posted_cash_balance_cents=posted_cash_balance_cents,
        posting_crosscheck_ok=posting_crosscheck_ok,
    )


def build_summary(conn: Any) -> ReportSummary:
    run = repo.get_latest_run(conn)
    rule_counts = repo.count_matches_by_rule(conn)
    exceptions = len(repo.list_unmatched_bank_txns(conn)) + len(repo.list_unmatched_gl_cash(conn))
    agent_stats = repo.get_latest_agent_run_stats(conn)

    escalations = [
        ProofItem(record_id=e.record_id, description=e.reason, amount_cents=0, status=e.status)
        for e in repo.list_escalations(conn)
    ]
    proposals = [
        ProofItem(
            record_id=p.record_id,
            description=p.rationale,
            amount_cents=_cash_line_effect(p.lines),
            status=p.decision.value,
        )
        for p in repo.list_proposals(conn)
    ]

    summary = ReportSummary(
        seed=run["seed"] if run else None,
        month=run["month"] if run else None,
        run_id=run["run_id"] if run else None,
        model=run["model"] if run else None,
        prompt_version=run["prompt_version"] if run else None,
        rule1_count=rule_counts.get("rule1", 0),
        rule2_count=rule_counts.get("rule2", 0),
        agent_match_count=rule_counts.get("agent", 0),
        exception_count=exceptions,
        escalations=escalations,
        proposals=proposals,
    )
    if agent_stats:
        summary.agent_turns = agent_stats.get("turns")
        summary.agent_tool_calls = agent_stats.get("tool_calls")
        summary.agent_input_tokens = agent_stats.get("input_tokens")
        summary.agent_output_tokens = agent_stats.get("output_tokens")
        summary.agent_wall_seconds = agent_stats.get("wall_seconds")
        summary.model = agent_stats.get("model", summary.model)
    return summary


def _fmt(cents: int) -> str:
    from recon.money import fmt

    return fmt(cents)


def render_markdown(proof: Proof, summary: ReportSummary) -> str:
    lines: list[str] = []
    lines.append(f"# Reconciliation report -- {summary.month or '?'}")
    lines.append("")
    lines.append(
        f"Seed {summary.seed} · run `{summary.run_id}` · model `{summary.model}` · "
        f"prompt `{summary.prompt_version}`"
    )
    lines.append("")
    lines.append("## Matching summary")
    lines.append("")
    lines.append(
        f"- Rule 1 (reference + amount, <=3 days): {summary.rule1_count}\n"
        f"- Rule 2 (amount, <=5 days, unique both ways): {summary.rule2_count}\n"
        f"- Agent valid_match pairs: {summary.agent_match_count}\n"
        f"- Exceptions remaining: {summary.exception_count}"
    )
    lines.append("")
    lines.append("## The proof")
    lines.append("")
    lines.append("```")
    lines.append("Bank ending balance + deposits in transit - outstanding checks ± bank errors")
    lines.append("  = Book balance + interest - bank fees ± book errors")
    lines.append("```")
    lines.append("")
    lines.append(f"- Bank ending balance: {_fmt(proof.bank_ending_cents)}")
    for item in proof.deposits_in_transit:
        lines.append(
            f"  - + deposit in transit {item.record_id} ({item.date}): {_fmt(item.amount_cents)}"
        )
    for item in proof.outstanding_checks:
        lines.append(
            f"  - outstanding check {item.record_id} ({item.date}): {_fmt(item.amount_cents)}"
        )
    for item in proof.bank_errors:
        lines.append(
            f"  - + bank error (added back) {item.record_id} ({item.date}): "
            f"{_fmt(item.amount_cents)}"
        )
    lines.append(f"- **Adjusted bank: {_fmt(proof.adjusted_bank_cents)}**")
    lines.append("")
    lines.append(f"- Book balance (ledger + opening): {_fmt(proof.book_balance_cents)}")
    for item in proof.book_adjustments:
        lines.append(
            f"  - [{item.status}] {item.record_id} ({item.description}): {_fmt(item.amount_cents)}"
        )
    lines.append(f"- **Adjusted book (pending + approved): {_fmt(proof.adjusted_book_cents)}**")
    lines.append(
        f"- Adjusted book (approved only): {_fmt(proof.adjusted_book_approved_only_cents)}"
    )
    lines.append("")

    if proof.unexplained_difference_cents == 0:
        lines.append("**Result: Adjusted bank equals adjusted book.**")
    else:
        lines.append(
            f"**Result: Unexplained difference of {_fmt(proof.unexplained_difference_cents)}.**"
        )
        if proof.explained_by_open_items:
            lines.append("This is fully explained by the open items below.")
        else:
            lines.append(
                "This is **not** fully explained by the open items below -- investigate further."
            )
    lines.append("")

    if proof.open_items:
        lines.append("### Open items")
        lines.append("")
        for item in proof.open_items:
            lines.append(
                f"- [{item.status}] {item.record_id} ({item.date}) {item.description}: "
                f"{_fmt(item.amount_cents)}"
            )
        lines.append("")

    lines.append(
        f"Posted cash balance: {_fmt(proof.posted_cash_balance_cents)} -- "
        f"cross-check {'OK' if proof.posting_crosscheck_ok else 'MISMATCH'}"
    )
    lines.append("")

    lines.append("## Proposed entries")
    lines.append("")
    if summary.proposals:
        lines.append("| Record | Status | Rationale | Cash effect |")
        lines.append("| --- | --- | --- | --- |")
        for p in summary.proposals:
            lines.append(
                f"| {p.record_id} | {p.status} | {p.description} | {_fmt(p.amount_cents)} |"
            )
    else:
        lines.append("None.")
    lines.append("")

    lines.append("## Escalations")
    lines.append("")
    if summary.escalations:
        lines.append("| Record | Status | Reason |")
        lines.append("| --- | --- | --- |")
        for e in summary.escalations:
            lines.append(f"| {e.record_id} | {e.status} | {e.description} |")
    else:
        lines.append("None.")
    lines.append("")

    lines.append("## Agent stats")
    lines.append("")
    if summary.agent_turns is not None:
        lines.append(
            f"- Turns: {summary.agent_turns} · tool calls: {summary.agent_tool_calls} · "
            f"tokens in/out: {summary.agent_input_tokens}/{summary.agent_output_tokens} · "
            f"wall seconds: {summary.agent_wall_seconds:.1f}"
        )
    else:
        lines.append(
            "Not available (the agent has not run for this seed, or --skip-agent was used)."
        )
    lines.append("")

    return "\n".join(lines)


def write_report(conn: Any, out_path: Path) -> Proof:
    proof = compute_proof(conn)
    summary = build_summary(conn)
    markdown = render_markdown(proof, summary)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")
    log_event(
        conn,
        actor="system:report",
        action="report",
        inputs={"out_path": str(out_path)},
        output={
            "unexplained_difference_cents": proof.unexplained_difference_cents,
            "explained_by_open_items": proof.explained_by_open_items,
            "posting_crosscheck_ok": proof.posting_crosscheck_ok,
        },
        run_id=summary.run_id,
    )
    return proof
