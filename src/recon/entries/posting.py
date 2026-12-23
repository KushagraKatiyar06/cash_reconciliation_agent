"""Human approval and posting. The only way anything reaches the ledger.

Only `recon/approve.py` should import this module -- see docs/architecture.md
"Dependency direction". `post_proposal` refuses any actor that isn't
`human:*`, and re-runs every check in `entries.validation` right before
posting, not just when the proposal was first drafted.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from recon.audit import log_event
from recon.dates import month_bounds
from recon.db import repo
from recon.entries.validation import EntryValidationError, validate_proposal_for_posting
from recon.models import Decision, GLSource


class PostingError(Exception):
    """Raised for anything that should stop a post before it happens,
    including a non-human actor trying to post at all.
    """


def _require_human(actor: str) -> None:
    if not actor.startswith("human:"):
        raise PostingError(f"only a human actor may post an entry (got {actor!r})")


def _adjustment_entry_date(conn: Any, run_id: str | None) -> str:
    """Adjustment entries book into the period being reconciled -- dated the
    statement month's last day, not whenever a person happens to click
    approve (docs/approval-and-audit.md "Checks before approval"). Falls
    back to today if the proposal's run can't be found (should not happen
    in normal use).
    """
    run = repo.get_run(conn, run_id) if run_id else None
    if run is None:
        return datetime.now(UTC).date().isoformat()
    _, month_end = month_bounds(run["month"])
    return month_end.isoformat()


def reject_proposal(conn: Any, proposal_id: int, *, actor: str, note: str) -> None:
    """Marks a proposal rejected. Nothing is posted; this is itself a
    decision and is fully audited.
    """
    _require_human(actor)
    proposal = repo.get_proposal(conn, proposal_id)
    if proposal is None:
        raise PostingError(f"proposal {proposal_id} does not exist")
    if proposal.decision != Decision.PENDING:
        raise PostingError(f"proposal {proposal_id} is already {proposal.decision.value}")

    decided_at = datetime.now(UTC).isoformat()
    repo.update_proposal_decision(
        conn,
        proposal_id,
        decision=Decision.REJECTED,
        decided_by=actor,
        decided_at=decided_at,
        decision_note=note,
    )
    log_event(
        conn,
        actor=actor,
        action="decision",
        inputs={"proposal_id": proposal_id, "decision": "rejected", "note": note},
        output={"record_id": proposal.record_id},
        run_id=proposal.run_id,
    )


def post_proposal(conn: Any, proposal_id: int, *, actor: str, note: str) -> str:
    """Validates, then posts, a pending proposal as a new gl_entry with
    source='adjustment'. Returns the new entry's id.

    Re-validates right before posting (docs/approval-and-audit.md
    "Checks before approval") because the database can have changed since
    the proposal was drafted -- e.g. another proposal on the same record
    may have been approved in the meantime.
    """
    _require_human(actor)
    proposal = repo.get_proposal(conn, proposal_id)
    if proposal is None:
        raise PostingError(f"proposal {proposal_id} does not exist")

    try:
        validate_proposal_for_posting(conn, proposal)
    except EntryValidationError as exc:
        log_event(
            conn,
            actor=actor,
            action="decision",
            inputs={"proposal_id": proposal_id, "decision": "approve", "note": note},
            output={"ok": False, "error": str(exc), "reasons": exc.reasons},
            run_id=proposal.run_id,
        )
        raise PostingError("; ".join(exc.reasons)) from exc

    decided_at = datetime.now(UTC).isoformat()
    entry_id = f"ADJ-{proposal_id}"
    entry_date = _adjustment_entry_date(conn, proposal.run_id)
    repo.insert_gl_entry_with_lines(
        conn,
        entry_id=entry_id,
        date=entry_date,
        memo=f"Adjustment: {proposal.category.value} ({proposal.rationale})",
        reference=entry_id,
        lines=proposal.lines,
        source=GLSource.ADJUSTMENT,
        proposal_id=proposal_id,
    )
    conn.commit()

    repo.update_proposal_decision(
        conn,
        proposal_id,
        decision=Decision.APPROVED,
        decided_by=actor,
        decided_at=decided_at,
        decision_note=note,
        posted_entry_id=entry_id,
    )

    log_event(
        conn,
        actor=actor,
        action="decision",
        inputs={"proposal_id": proposal_id, "decision": "approve", "note": note},
        output={"record_id": proposal.record_id, "posted_entry_id": entry_id},
        run_id=proposal.run_id,
    )
    log_event(
        conn,
        actor=actor,
        action="post",
        inputs={"proposal_id": proposal_id},
        output={
            "posted_entry_id": entry_id,
            "lines": [line.model_dump() for line in proposal.lines],
        },
        run_id=proposal.run_id,
    )
    return entry_id


def reverse_entry(conn: Any, entry_id: str, *, actor: str, note: str) -> str:
    """The only way to fix a posted entry: a new entry with the opposite
    lines. Posted entries are never edited or deleted (docs/approval-and-
    audit.md "No silent edits").
    """
    _require_human(actor)
    lines = repo.get_gl_lines(conn, entry_id)
    if not lines:
        raise PostingError(f"entry {entry_id} does not exist or has no lines")

    reversed_lines = [
        line.model_copy(update={"debit_cents": line.credit_cents, "credit_cents": line.debit_cents})
        for line in lines
    ]
    reversal_id = f"REV-{entry_id}"
    posted_at = datetime.now(UTC).isoformat()
    repo.insert_gl_entry_with_lines(
        conn,
        entry_id=reversal_id,
        date=posted_at[:10],
        memo=f"Reversal of {entry_id}: {note}",
        reference=f"REV-{entry_id}",
        lines=reversed_lines,
        source=GLSource.ADJUSTMENT,
        reverses_entry_id=entry_id,
    )
    conn.commit()

    log_event(
        conn,
        actor=actor,
        action="post",
        inputs={"reverses_entry_id": entry_id, "note": note},
        output={"posted_entry_id": reversal_id},
        run_id=None,
    )
    return reversal_id
