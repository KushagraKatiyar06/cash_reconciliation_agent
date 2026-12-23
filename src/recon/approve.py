"""Human approval CLI logic -- see docs/approval-and-audit.md "Approval CLI".

The approval screen shows the proposed entry, the rationale, a fresh
validation check, and the source records side by side, then requires an
explicit decision and a note. There is deliberately no "approve all".
"""

from __future__ import annotations

import getpass
from typing import Any

from rich.console import Console
from rich.prompt import Prompt
from rich.table import Table

from recon.accounts import ACCOUNT_NAMES, Account
from recon.db import repo
from recon.entries.posting import PostingError, post_proposal, reject_proposal
from recon.entries.validation import EntryValidationError, validate_proposal_for_posting
from recon.models import Decision, Proposal

console = Console()


def default_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def _lines_table(proposal: Proposal) -> Table:
    table = Table(title=f"Proposed entry -- proposal #{proposal.id}")
    table.add_column("Account")
    table.add_column("Debit", justify="right")
    table.add_column("Credit", justify="right")
    total_debit = total_credit = 0
    for line in proposal.lines:
        name = ACCOUNT_NAMES.get(Account(line.account), line.account)
        table.add_row(
            f"{line.account} {name}",
            f"{line.debit_cents / 100:,.2f}" if line.debit_cents else "",
            f"{line.credit_cents / 100:,.2f}" if line.credit_cents else "",
        )
        total_debit += line.debit_cents
        total_credit += line.credit_cents
    table.add_row("TOTAL", f"{total_debit / 100:,.2f}", f"{total_credit / 100:,.2f}", style="bold")
    return table


def _evidence_table(conn: Any, proposal: Proposal) -> Table:
    table = Table(title="Source records")
    table.add_column("ID")
    table.add_column("Date")
    table.add_column("Amount", justify="right")
    table.add_column("Description / memo")
    table.add_column("Reference")

    seen: set[str] = set()
    ids = [proposal.record_id, *proposal.evidence]
    for record_id in ids:
        if record_id in seen:
            continue
        seen.add(record_id)
        if record_id.startswith("B"):
            bank = repo.get_bank_txn(conn, record_id)
            if bank:
                table.add_row(
                    bank.id,
                    str(bank.date),
                    f"{bank.amount_cents / 100:,.2f}",
                    bank.description,
                    bank.reference or "",
                )
        else:
            gl = repo.get_gl_cash_one(conn, record_id)
            if gl:
                table.add_row(
                    gl.entry_id,
                    str(gl.date),
                    f"{gl.amount_cents / 100:,.2f}",
                    gl.memo,
                    gl.reference or "",
                )
    return table


def _render_proposal(conn: Any, proposal: Proposal) -> None:
    console.rule(f"Proposal #{proposal.id} -- record {proposal.record_id}")
    console.print(f"[bold]Category:[/bold] {proposal.category.value}")
    console.print(f"[bold]Rationale:[/bold] {proposal.rationale}")
    try:
        validate_proposal_for_posting(conn, proposal)
        console.print("[green]Validation: OK[/green]")
    except EntryValidationError as exc:
        console.print(f"[red]Validation FAILED:[/red] {'; '.join(exc.reasons)}")
    console.print(_lines_table(proposal))
    console.print(_evidence_table(conn, proposal))


def _show_open_escalations(conn: Any) -> None:
    escalations = repo.list_escalations(conn, status="open")
    if not escalations:
        return
    table = Table(title="Open escalations (resolve these outside this tool)")
    table.add_column("Record")
    table.add_column("Reason")
    for escalation in escalations:
        table.add_row(escalation.record_id, escalation.reason)
    console.print(table)


def run_single_decision(
    conn: Any, *, user: str, proposal_id: int, decision: str, note: str
) -> None:
    """Non-interactive form, for scripting: --id N --decision approve|reject --note "..."."""
    actor = f"human:{user}"
    proposal = repo.get_proposal(conn, proposal_id)
    if proposal is None:
        console.print(f"[red]Proposal {proposal_id} does not exist.[/red]")
        return
    _render_proposal(conn, proposal)
    if decision == "approve":
        try:
            entry_id = post_proposal(conn, proposal_id, actor=actor, note=note)
            console.print(f"[green]Approved and posted as {entry_id}.[/green]")
        except PostingError as exc:
            console.print(f"[red]Could not post: {exc}[/red]")
    elif decision == "reject":
        reject_proposal(conn, proposal_id, actor=actor, note=note)
        console.print("[yellow]Rejected.[/yellow]")
    else:
        console.print(f"[red]Unknown decision {decision!r} -- use 'approve' or 'reject'.[/red]")


def run_interactive(conn: Any, *, user: str) -> None:
    actor = f"human:{user}"
    pending = repo.list_proposals(conn, decision=Decision.PENDING)
    if not pending:
        console.print("[green]No pending proposals.[/green]")

    for queued in pending:
        # Re-fetch: an earlier decision made in this same session can change
        # what's still valid for this one (e.g. another proposal on the same
        # record was just approved).
        proposal = repo.get_proposal(conn, queued.id)
        if proposal is None or proposal.decision != Decision.PENDING:
            continue

        _render_proposal(conn, proposal)
        choice = Prompt.ask("Decision", choices=["a", "r", "s"], default="s")
        if choice == "s":
            console.print("[yellow]Skipped.[/yellow]")
            continue

        note = Prompt.ask("Note (required)")
        if choice == "a":
            try:
                entry_id = post_proposal(conn, proposal.id, actor=actor, note=note)
                console.print(f"[green]Approved and posted as {entry_id}.[/green]")
            except PostingError as exc:
                console.print(f"[red]Could not post: {exc}[/red]")
        else:
            reject_proposal(conn, proposal.id, actor=actor, note=note)
            console.print("[yellow]Rejected.[/yellow]")

    _show_open_escalations(conn)
