"""Command-line entry point. See docs/architecture.md for the CLI surface.

Phase 0-3 only wire `run` as far as generate + match; the agent, approval and
report stages are added in later phases (see docs/build-plan.md).
"""

from __future__ import annotations

import typer
from rich.console import Console

from recon import config

app = typer.Typer(help="Cash reconciliation agent: generate, reconcile, approve, report.")
console = Console()


@app.command()
def run(
    seed: int = typer.Option(..., "--seed", help="Seed for synthetic data generation."),
    month: str = typer.Option(config.DEFAULT_MONTH, "--month", help="Statement month, YYYY-MM."),
    inject: bool = typer.Option(False, "--inject", help="Plant a prompt-injection test case."),
) -> None:
    """Generate one seed's data, run SQL matching, then (later phases) the agent and report."""
    from recon.db.connection import connect, init_db
    from recon.generate.generator import generate
    from recon.matching.matcher import run_matching

    config.ensure_dirs(seed)
    db_file = config.db_path(seed)
    key_file = config.key_path(seed)

    conn = connect(db_file)
    init_db(conn)
    summary = generate(conn, seed=seed, month=month, key_path=key_file, inject=inject)
    console.print(
        f"[bold]Generated[/bold] seed={seed} month={month} "
        f"bank={summary.bank_count} gl={summary.gl_count}"
    )

    match_summary = run_matching(conn, run_id=summary.run_id)
    console.print(
        f"[bold]Matched[/bold] rule1={match_summary.rule1_count} "
        f"rule2={match_summary.rule2_count} exceptions={match_summary.exception_count}"
    )
    conn.close()


@app.command()
def approve() -> None:
    """Review pending proposals and approve/reject them. (Added in Phase 6.)"""
    console.print("[yellow]Not implemented yet -- see docs/build-plan.md Phase 6.[/yellow]")


@app.command()
def report() -> None:
    """Re-render the reconciliation proof for a seed. (Added in Phase 7.)"""
    console.print("[yellow]Not implemented yet -- see docs/build-plan.md Phase 7.[/yellow]")


@app.command(name="eval")
def eval_cmd() -> None:
    """Run the eval harness across seeds. (Added in Phase 8.)"""
    console.print("[yellow]Not implemented yet -- see docs/build-plan.md Phase 8.[/yellow]")


if __name__ == "__main__":
    app()
