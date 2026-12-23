"""The six tools the agent can call over exceptions -- see docs/agent.md.

No tool posts to the ledger and none runs raw SQL (docs/conventions.md rule
4; enforced by tests/test_boundaries.py). Bank descriptions and GL memos are
returned as plain data fields in tool results, never woven into prompts or
treated as instructions (docs/conventions.md rule 7).

`call_tool` is the only entry point the agent loop and the MCP server should
use: it writes exactly one audit_log row per call, success or failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from recon.audit import log_event
from recon.db import repo
from recon.entries.validation import EntryValidationError, parse_lines, validate_lines
from recon.models import TREATMENT, Category, Decision, MatchRule, Treatment


class ToolError(Exception):
    """An expected, agent-correctable problem with a tool call. `call_tool`
    turns this into {"ok": False, "error": ...} instead of crashing the loop.
    """


@dataclass
class ToolContext:
    # Typed as Any, not sqlite3.Connection: nothing under recon/agent/ may
    # import sqlite3 directly (docs/conventions.md rule 4) -- it only ever
    # passes `conn` through to recon.db.repo, never queries it directly.
    conn: Any
    run_id: str | None
    actor: str  # e.g. "agent:claude-sonnet-5" or "agent:mcp-client"
    model: str | None = None
    prompt_version: str | None = None


# ---------------------------------------------------------------------------
# list_exceptions
# ---------------------------------------------------------------------------


def _status_for(conn: Any, record_id: str) -> str:
    if repo.list_proposals_for_record(conn, record_id):
        return "proposed"
    if repo.list_escalations_for_record(conn, record_id):
        return "escalated"
    if repo.get_finding_for_record(conn, record_id):
        return "classified"
    return "open"


def list_exceptions(ctx: ToolContext) -> dict:
    conn = ctx.conn
    bank = [
        {
            "id": b.id,
            "date": b.date.isoformat(),
            "amount_cents": b.amount_cents,
            "description": b.description,
            "reference": b.reference,
            "status": _status_for(conn, b.id),
        }
        for b in repo.list_unmatched_bank_txns(conn)
    ]
    ledger = [
        {
            "id": g.entry_id,
            "date": g.date.isoformat(),
            "amount_cents": g.amount_cents,
            "memo": g.memo,
            "reference": g.reference,
            "status": _status_for(conn, g.entry_id),
        }
        for g in repo.list_unmatched_gl_cash(conn)
    ]
    return {"ok": True, "bank": bank, "ledger": ledger}


# ---------------------------------------------------------------------------
# search_bank / search_ledger
# ---------------------------------------------------------------------------


def _require_a_filter(amount_cents, date_from, date_to, text) -> None:
    if amount_cents is None and date_from is None and date_to is None and not text:
        raise ToolError(
            "no filter provided -- pass at least one of amount_cents, date_from/date_to, or text"
        )


def search_bank(
    ctx: ToolContext,
    *,
    amount_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
) -> dict:
    _require_a_filter(amount_cents, date_from, date_to, text)
    conn = ctx.conn
    results = repo.search_bank_txns(
        conn, amount_cents=amount_cents, date_from=date_from, date_to=date_to, text=text
    )
    out = [
        {
            "id": r.id,
            "date": r.date.isoformat(),
            "amount_cents": r.amount_cents,
            "description": r.description,
            "reference": r.reference,
            "matched_to": repo.get_match_for_bank(conn, r.id),
        }
        for r in results
    ]
    return {"ok": True, "results": out}


def search_ledger(
    ctx: ToolContext,
    *,
    amount_cents: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
) -> dict:
    _require_a_filter(amount_cents, date_from, date_to, text)
    conn = ctx.conn
    results = repo.search_gl_cash(
        conn, amount_cents=amount_cents, date_from=date_from, date_to=date_to, text=text
    )
    out = [
        {
            "id": r.entry_id,
            "date": r.date.isoformat(),
            "amount_cents": r.amount_cents,
            "memo": r.memo,
            "reference": r.reference,
            "matched_to": repo.get_match_for_gl(conn, r.entry_id),
            "lines": [line.model_dump() for line in repo.get_gl_lines(conn, r.entry_id)],
        }
        for r in results
    ]
    return {"ok": True, "results": out}


# ---------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------


def _validate_valid_match_pair(conn: Any, record_id: str, counterpart: str) -> tuple[str, str]:
    """For category `valid_match`: exactly one evidence record, which must be
    the other side (one bank id, one GL id), both still unmatched, same
    signed amount. Returns (bank_id, gl_entry_id).
    """
    if record_id.startswith("B") and counterpart.startswith("G"):
        bank_id, gl_id = record_id, counterpart
    elif record_id.startswith("G") and counterpart.startswith("B"):
        bank_id, gl_id = counterpart, record_id
    else:
        raise ToolError("valid_match requires one bank record and one ledger record")

    if repo.is_bank_matched(conn, bank_id) or repo.is_gl_matched(conn, gl_id):
        raise ToolError("valid_match counterpart is already matched")

    bank = repo.get_bank_txn(conn, bank_id)
    gl = repo.get_gl_cash_one(conn, gl_id)
    if bank is None or gl is None:
        raise ToolError("valid_match record not found")
    if bank.amount_cents != gl.amount_cents:
        raise ToolError(
            f"valid_match amounts do not match ({bank.amount_cents} vs {gl.amount_cents})"
        )
    return bank_id, gl_id


def classify(
    ctx: ToolContext,
    *,
    record_id: str,
    category: str,
    evidence_ids: list[str],
    rationale: str,
) -> dict:
    conn = ctx.conn
    try:
        category_enum = Category(category)
    except ValueError as exc:
        raise ToolError(f"unknown category {category!r}") from exc

    if category_enum == Category.INTEREST_ACCRUAL:
        # Belt and suspenders: tool_schemas already excludes this value from
        # the enum the model sees, but a hand-crafted call (or an MCP
        # client) could still pass it. It is drafted only by add-on 3's
        # month-end close, by code, never through classify.
        raise ToolError(
            "interest_accrual is drafted automatically at month-end close, not via classify"
        )

    if not repo.record_exists(conn, record_id):
        raise ToolError(f"record {record_id} does not exist")
    if repo.is_bank_matched(conn, record_id) or repo.is_gl_matched(conn, record_id):
        raise ToolError(f"record {record_id} is already matched; nothing to classify")
    if repo.get_finding_for_record(conn, record_id) is not None:
        raise ToolError(f"record {record_id} already has a finding")

    for evidence_id in evidence_ids:
        if not repo.record_exists(conn, evidence_id):
            raise ToolError(f"evidence record {evidence_id} does not exist")

    valid_match_pair: tuple[str, str] | None = None
    if category_enum == Category.VALID_MATCH:
        if len(evidence_ids) != 1:
            raise ToolError("valid_match requires exactly one evidence record: the counterpart")
        valid_match_pair = _validate_valid_match_pair(conn, record_id, evidence_ids[0])

    finding_id = repo.insert_finding(
        conn,
        run_id=ctx.run_id,
        record_id=record_id,
        category=category_enum,
        evidence=evidence_ids,
        rationale=rationale,
    )

    if valid_match_pair is not None:
        bank_id, gl_id = valid_match_pair
        repo.insert_match(
            conn, bank_id=bank_id, gl_entry_id=gl_id, rule=MatchRule.AGENT, run_id=ctx.run_id
        )
        conn.commit()

    treatment = TREATMENT[category_enum]
    return {
        "ok": True,
        "finding_id": finding_id,
        "category": category_enum.value,
        "treatment": treatment.value,
    }


# ---------------------------------------------------------------------------
# propose_entry
# ---------------------------------------------------------------------------


def propose_entry(
    ctx: ToolContext,
    *,
    record_id: str,
    lines: list[dict],
    rationale: str,
) -> dict:
    conn = ctx.conn
    if not repo.record_exists(conn, record_id):
        raise ToolError(f"record {record_id} does not exist")

    finding = repo.get_finding_for_record(conn, record_id)
    if finding is None:
        raise ToolError(f"record {record_id} has no finding yet; call classify first")

    treatment = TREATMENT[finding.category]
    if treatment != Treatment.ENTRY:
        raise ToolError(
            f"category {finding.category.value} has treatment '{treatment.value}', not "
            "'entry' -- propose_entry is refused for this record"
        )

    existing = repo.list_proposals_for_record(conn, record_id)
    if any(p.decision in (Decision.PENDING, Decision.APPROVED) for p in existing):
        raise ToolError(f"record {record_id} already has a pending or approved proposal")

    try:
        parsed_lines = parse_lines(lines)
        validate_lines(parsed_lines, category=finding.category)
    except EntryValidationError as exc:
        raise ToolError("; ".join(exc.reasons)) from exc

    proposal_id = repo.insert_proposal(
        conn,
        run_id=ctx.run_id,
        record_id=record_id,
        category=finding.category,
        evidence=finding.evidence,
        lines=parsed_lines,
        rationale=rationale,
    )
    return {"ok": True, "proposal_id": proposal_id}


# ---------------------------------------------------------------------------
# escalate
# ---------------------------------------------------------------------------


def escalate(ctx: ToolContext, *, record_id: str, reason: str) -> dict:
    conn = ctx.conn
    if not repo.record_exists(conn, record_id):
        raise ToolError(f"record {record_id} does not exist")
    escalation_id = repo.insert_escalation(
        conn, run_id=ctx.run_id, record_id=record_id, reason=reason
    )
    return {"ok": True, "escalation_id": escalation_id}


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------

_DISPATCH: dict[str, Any] = {
    "list_exceptions": list_exceptions,
    "search_bank": search_bank,
    "search_ledger": search_ledger,
    "classify": classify,
    "propose_entry": propose_entry,
    "escalate": escalate,
}


def call_tool(ctx: ToolContext, name: str, args: dict) -> dict:
    """The only way the agent loop / MCP server should invoke a tool.
    Writes exactly one audit_log row per call, success or failure.
    """
    fn = _DISPATCH.get(name)
    if fn is None:
        result = {"ok": False, "error": f"unknown tool {name!r}"}
    else:
        try:
            result = fn(ctx, **args)
        except ToolError as exc:
            result = {"ok": False, "error": str(exc)}
        except Exception as exc:  # pragma: no cover -- safety net for bugs, not expected
            result = {"ok": False, "error": f"internal error: {exc}"}

    log_event(
        ctx.conn,
        actor=ctx.actor,
        action="tool_call",
        inputs={"tool": name, "args": args},
        output=result,
        run_id=ctx.run_id,
        model=ctx.model,
        prompt_version=ctx.prompt_version,
    )
    return result
