"""Command-line entry point. See docs/architecture.md for the CLI surface.

`run` now wires generate + match + agent. Approval and the printed proof are
added in later phases (see docs/build-plan.md).
"""

from __future__ import annotations

import typer
from rich.console import Console

from recon import config

app = typer.Typer(help="Cash reconciliation agent: generate, reconcile, approve, report.")
console = Console()


def _build_dataset_into_db(conn, *, seed: int, month: str, inject: bool, source: str, messy: bool):
    """Shared by `run` and `close`: populate `conn`'s core tables either by
    generating directly or by exporting-then-ingesting (add-on 1), and
    write the answer key either way. Returns a `GenerateSummary`.
    """
    from recon.generate.generator import GenerateSummary, generate

    if source == "generate":
        key_file = config.key_path(seed)
        return generate(conn, seed=seed, month=month, key_path=key_file, inject=inject)

    import random

    from recon.db import repo
    from recon.generate.answer_key import write_key
    from recon.generate.generator import build_dataset
    from recon.ingest.exporters import write_export
    from recon.ingest.messy import add_messy_cases
    from recon.ingest.pipeline import run_ingestion

    rng = random.Random(seed)
    ds = build_dataset(seed=seed, month=month, inject=inject, rng=rng)
    out_dir = config.export_dir(seed)
    write_export(ds, out_dir)
    if messy:
        add_messy_cases(ds, out_dir, rng)

    repo.create_run(
        conn,
        run_id=ds.run_id,
        seed=seed,
        month=month,
        started_at=ds.started_at,
        model=None,
        prompt_version=None,
    )
    write_key(ds.answer_key, config.key_path(seed))
    ingestion = run_ingestion(conn, out_dir, month=month, run_id=ds.run_id)
    console.print(f"[bold]Ingested[/bold] from {out_dir}: {ingestion}")
    return GenerateSummary(
        run_id=ds.run_id,
        seed=seed,
        month=month,
        bank_count=len(ds.bank_txns),
        gl_count=len(ds.gl_entries),
        planted_count=len(ds.answer_key.planted),
    )


@app.command(name="export")
def export_cmd(
    seed: int = typer.Option(..., "--seed", help="Seed for synthetic data generation."),
    month: str = typer.Option(config.DEFAULT_MONTH, "--month", help="Statement month, YYYY-MM."),
    inject: bool = typer.Option(False, "--inject", help="Plant a prompt-injection test case."),
    messy: bool = typer.Option(
        False, "--messy", help="Also add the four messy ingestion test cases (add-on 1)."
    ),
) -> None:
    """Write seed N's data as SAP/bank-style CSV files instead of loading it
    into a database -- `recon run --source files` reads these back in. See
    docs/addons/01-ingestion.md.
    """
    import random

    from recon.generate.generator import build_dataset
    from recon.ingest.exporters import write_export
    from recon.ingest.messy import add_messy_cases

    rng = random.Random(seed)
    ds = build_dataset(seed=seed, month=month, inject=inject, rng=rng)
    out_dir = config.export_dir(seed)
    manifest = write_export(ds, out_dir)
    console.print(
        f"[bold]Exported[/bold] seed={seed} month={month} to {out_dir} "
        f"(BKPF/BSEG + {len(manifest.bank_files)} bank file(s))"
    )
    if messy:
        messy_manifest = add_messy_cases(ds, out_dir, rng)
        console.print(f"[yellow]Messy cases added:[/yellow] {messy_manifest}")


@app.command()
def run(
    seed: int = typer.Option(..., "--seed", help="Seed for synthetic data generation."),
    month: str = typer.Option(config.DEFAULT_MONTH, "--month", help="Statement month, YYYY-MM."),
    inject: bool = typer.Option(False, "--inject", help="Plant a prompt-injection test case."),
    source: str = typer.Option(
        "generate",
        "--source",
        help="'generate' (load directly) or 'files' (export then ingest, add-on 1).",
    ),
    messy: bool = typer.Option(
        False, "--messy", help="With --source files, also add the messy ingestion cases."
    ),
    model: str = typer.Option(
        None, "--model", help="Model id for the agent. Defaults depend on --provider."
    ),
    provider: str = typer.Option(
        "anthropic",
        "--provider",
        help="'anthropic' (ANTHROPIC_API_KEY) or 'navigator' (UF NaviGator Toolkit).",
    ),
    prompt_variant: str = typer.Option(
        "skill",
        "--prompt-variant",
        help="'skill' (role + SKILL.md) or 'minimal' (role only), add-on 2.",
    ),
    skip_agent: bool = typer.Option(
        False, "--skip-agent", help="Stop after matching; don't call the live model."
    ),
) -> None:
    """Generate one seed's data, run SQL matching, then the agent on the exceptions.

    Stops before approval -- nothing posts to the ledger from this command.
    Requires an API key for the chosen --provider unless --skip-agent is passed.
    """
    from recon.agent.llm import AnthropicClient, make_navigator_client
    from recon.agent.loop import run_agent
    from recon.db.connection import connect, init_db
    from recon.matching.matcher import run_matching

    if source not in ("generate", "files"):
        console.print(f"[red]Unknown --source {source!r}; use 'generate' or 'files'.[/red]")
        raise typer.Exit(1)

    config.ensure_dirs(seed)
    db_file = config.db_path(seed)

    # `run` always regenerates from scratch for this seed -- it is not an
    # incremental load, so start from a clean file rather than inserting
    # into (and conflicting with) a previous run's data.
    if db_file.exists():
        db_file.unlink()

    conn = connect(db_file)
    init_db(conn)

    summary = _build_dataset_into_db(
        conn, seed=seed, month=month, inject=inject, source=source, messy=messy
    )
    console.print(
        f"[bold]Generated[/bold] seed={seed} month={month} "
        f"bank={summary.bank_count} gl={summary.gl_count}"
    )

    match_summary = run_matching(conn, run_id=summary.run_id)
    console.print(
        f"[bold]Matched[/bold] rule1={match_summary.rule1_count} "
        f"rule2={match_summary.rule2_count} exceptions={match_summary.exception_count}"
    )

    if skip_agent:
        console.print("[yellow]--skip-agent set: stopping before the agent runs.[/yellow]")
        conn.close()
        return

    if provider == "navigator":
        client = make_navigator_client(model=model)
    elif provider == "anthropic":
        client = AnthropicClient(model=model)
    else:
        console.print(
            f"[red]Unknown --provider {provider!r}; use 'anthropic' or 'navigator'.[/red]"
        )
        conn.close()
        raise typer.Exit(1)

    stats = run_agent(
        conn, client, run_id=summary.run_id, month=month, prompt_variant=prompt_variant
    )
    console.print(
        f"[bold]Agent[/bold] turns={stats.turns} tool_calls={stats.tool_calls} "
        f"tokens_in={stats.input_tokens} tokens_out={stats.output_tokens} "
        f"wall_seconds={stats.wall_seconds:.1f}"
    )
    if stats.uncovered_record_ids:
        console.print(
            f"[yellow]Uncovered after {stats.nudges_sent} nudge(s): "
            f"{', '.join(stats.uncovered_record_ids)}[/yellow]"
        )

    from recon.audit import log_event
    from recon.report import write_report

    log_event(
        conn,
        actor=f"agent:{client.model}",
        action="agent_run_summary",
        inputs={},
        output={
            "turns": stats.turns,
            "tool_calls": stats.tool_calls,
            "input_tokens": stats.input_tokens,
            "output_tokens": stats.output_tokens,
            "wall_seconds": stats.wall_seconds,
            "nudges_sent": stats.nudges_sent,
            "uncovered_record_ids": stats.uncovered_record_ids,
            "model": client.model,
        },
        run_id=summary.run_id,
        model=client.model,
    )

    proof = write_report(conn, config.report_path(seed))
    _print_proof_summary(proof)
    console.print(f"[bold]Report written to[/bold] {config.report_path(seed)}")
    console.print(f"[bold]Next:[/bold] run `recon approve --seed {seed}` to review proposals.")
    conn.close()


def _print_proof_summary(proof) -> None:
    from recon.money import fmt

    console.print(f"Adjusted bank: {fmt(proof.adjusted_bank_cents)}")
    console.print(f"Adjusted book: {fmt(proof.adjusted_book_cents)}")
    if proof.unexplained_difference_cents == 0:
        console.print("[green]Adjusted bank equals adjusted book.[/green]")
    else:
        style = "green" if proof.explained_by_open_items else "red"
        explanation = (
            "fully explained by open items"
            if proof.explained_by_open_items
            else "NOT fully explained"
        )
        console.print(
            f"[{style}]Unexplained difference: {fmt(proof.unexplained_difference_cents)} "
            f"({explanation})[/{style}]"
        )


@app.command()
def approve(
    seed: int = typer.Option(..., "--seed", help="Seed whose proposals to review."),
    user: str = typer.Option(None, "--user", help="Defaults to the OS username."),
    proposal_id: int = typer.Option(None, "--id", help="Decide one proposal non-interactively."),
    decision: str = typer.Option(None, "--decision", help="'approve' or 'reject', with --id."),
    note: str = typer.Option(None, "--note", help="Required with --id."),
) -> None:
    """Review pending proposals and approve/reject them. This is the only
    command that posts to the ledger, and it is never run by the agent.
    """
    from recon.approve import default_user, run_interactive, run_single_decision
    from recon.db.connection import connect

    db_file = config.db_path(seed)
    if not db_file.exists():
        console.print(f"[red]No data for seed {seed}. Run `recon run --seed {seed}` first.[/red]")
        raise typer.Exit(1)

    conn = connect(db_file)
    actor_user = user or default_user()

    if proposal_id is not None:
        if decision is None or note is None:
            console.print("[red]--id requires both --decision and --note.[/red]")
            raise typer.Exit(1)
        run_single_decision(
            conn, user=actor_user, proposal_id=proposal_id, decision=decision, note=note
        )
    else:
        run_interactive(conn, user=actor_user)
    conn.close()


@app.command()
def report(
    seed: int = typer.Option(..., "--seed", help="Seed whose data to report on."),
) -> None:
    """Re-render the reconciliation proof for a seed, e.g. after approvals."""
    from recon.db.connection import connect
    from recon.report import write_report

    db_file = config.db_path(seed)
    if not db_file.exists():
        console.print(f"[red]No data for seed {seed}. Run `recon run --seed {seed}` first.[/red]")
        raise typer.Exit(1)

    conn = connect(db_file)
    proof = write_report(conn, config.report_path(seed))
    _print_proof_summary(proof)
    console.print(f"[bold]Report written to[/bold] {config.report_path(seed)}")
    conn.close()


@app.command()
def close(
    period: str = typer.Option(..., "--period", help="Statement month to close, YYYY-MM."),
    seed: int = typer.Option(..., "--seed", help="Seed for synthetic data generation."),
    source: str = typer.Option(
        "generate", "--source", help="'generate' or 'files' (export then ingest, add-on 1)."
    ),
    messy: bool = typer.Option(
        False, "--messy", help="With --source files, also add the messy ingestion cases."
    ),
    inject: bool = typer.Option(False, "--inject", help="Plant a prompt-injection test case."),
    model: str = typer.Option(None, "--model", help="Model id for the agent."),
    provider: str = typer.Option("anthropic", "--provider", help="'anthropic' or 'navigator'."),
    prompt_variant: str = typer.Option(
        "skill", "--prompt-variant", help="'skill' or 'minimal' (add-on 2)."
    ),
    no_agent: bool = typer.Option(
        False, "--no-agent", help="Skip the live agent -- matching + accrual only (CI baseline)."
    ),
) -> None:
    """One command for a period: ingest/generate, match, agent, draft the
    interest accrual, report, then stop for approval -- never posts.
    Saves an evidence folder under `evidence/<period>/<run_id>/`. See
    docs/addons/03-month-end-close.md.
    """
    from recon.agent.llm import AnthropicClient, make_navigator_client
    from recon.agent.loop import run_agent
    from recon.close.accrual import draft_accrual_proposal
    from recon.close.checklist import Checklist, render_table, write_checklist
    from recon.close.evidence import write_evidence
    from recon.db import repo
    from recon.db.connection import connect, init_db
    from recon.matching.matcher import run_matching
    from recon.models import Decision
    from recon.report import write_report

    if source not in ("generate", "files"):
        console.print(f"[red]Unknown --source {source!r}; use 'generate' or 'files'.[/red]")
        raise typer.Exit(1)
    if not no_agent and provider not in ("anthropic", "navigator"):
        console.print(
            f"[red]Unknown --provider {provider!r}; use 'anthropic' or 'navigator'.[/red]"
        )
        raise typer.Exit(1)

    config.ensure_dirs(seed)
    db_file = config.db_path(seed)
    if db_file.exists():
        db_file.unlink()
    conn = connect(db_file)
    init_db(conn)

    checklist = Checklist(period=period, seed=seed)
    run_id: str | None = None

    try:
        summary = _build_dataset_into_db(
            conn, seed=seed, month=period, inject=inject, source=source, messy=messy
        )
        run_id = summary.run_id
        checklist.run_id = run_id
        checklist.add("generate/ingest", "done", f"bank={summary.bank_count} gl={summary.gl_count}")

        match_summary = run_matching(conn, run_id=run_id)
        checklist.add("match", "done", f"exceptions={match_summary.exception_count}")
    except Exception as exc:  # noqa: BLE001 -- a failure here still gets checklisted
        checklist.add("generate/ingest or match", "failed", str(exc))
        _write_checklist_and_exit(checklist, console)

    if no_agent:
        checklist.add("agent", "done", "skipped (--no-agent)")
    else:
        try:
            client = (
                make_navigator_client(model=model)
                if provider == "navigator"
                else (AnthropicClient(model=model))
            )
            stats = run_agent(
                conn, client, run_id=run_id, month=period, prompt_variant=prompt_variant
            )
            from recon.audit import log_event

            log_event(
                conn,
                actor=f"agent:{client.model}",
                action="agent_run_summary",
                inputs={},
                output={
                    "turns": stats.turns,
                    "tool_calls": stats.tool_calls,
                    "uncovered_record_ids": stats.uncovered_record_ids,
                    "model": client.model,
                },
                run_id=run_id,
                model=client.model,
            )
            checklist.add(
                "agent",
                "done",
                f"turns={stats.turns} uncovered={len(stats.uncovered_record_ids)}",
            )
        except Exception as exc:  # noqa: BLE001
            checklist.add("agent", "failed", str(exc))

    try:
        accrual_id = draft_accrual_proposal(conn, run_id=run_id, month=period)
        detail = f"proposal_id={accrual_id}" if accrual_id else "already drafted for this db"
        checklist.add("interest_accrual", "done", detail)
    except Exception as exc:  # noqa: BLE001
        checklist.add("interest_accrual", "failed", str(exc))

    proof = write_report(conn, config.report_path(seed))
    checklist.add("report", "done", f"unexplained={proof.unexplained_difference_cents}")

    pending = repo.list_proposals(conn, decision=Decision.PENDING)
    checklist.add(
        "approval",
        "waiting_for_approval" if pending else "done",
        f"{len(pending)} pending proposal(s)",
    )

    out_dir = config.evidence_dir(period, run_id) if run_id else config.EVIDENCE_DIR / period
    checklist_path = out_dir / "checklist.json"
    write_checklist(checklist, checklist_path)
    write_evidence(
        conn,
        period=period,
        run_id=run_id,
        seed=seed,
        out_dir=out_dir,
        db_path=db_file,
        report_path=config.report_path(seed),
        checklist_path=checklist_path,
    )

    console.print(render_table(checklist))
    console.print(f"[bold]Evidence folder:[/bold] {out_dir}")
    console.print(
        f"[bold]Next:[/bold] run `recon approve --seed {seed}`, then `recon evidence "
        f"--seed {seed} --period {period}` to re-snapshot the evidence folder."
    )
    conn.close()


def _write_checklist_and_exit(checklist, console: Console) -> None:
    from recon.close.checklist import render_table, write_checklist

    out_dir = config.EVIDENCE_DIR / checklist.period / (checklist.run_id or "unknown-run")
    write_checklist(checklist, out_dir / "checklist.json")
    console.print(render_table(checklist))
    console.print(f"[red]Close failed. Checklist written to {out_dir / 'checklist.json'}[/red]")
    raise typer.Exit(1)


@app.command()
def evidence(
    seed: int = typer.Option(..., "--seed", help="Seed whose data to snapshot."),
    period: str = typer.Option(config.DEFAULT_MONTH, "--period", help="Statement month, YYYY-MM."),
) -> None:
    """Re-writes a seed's evidence folder from the current database state --
    run again after `recon approve` so `approvals.json` and the DB copy
    reflect the real decisions. See docs/addons/03-month-end-close.md.
    """
    from recon.db.connection import connect

    db_file = config.db_path(seed)
    if not db_file.exists():
        console.print(
            f"[red]No data for seed {seed}. Run `recon close` or `recon run` first.[/red]"
        )
        raise typer.Exit(1)

    from recon.close.evidence import write_evidence
    from recon.db import repo

    conn = connect(db_file)
    run = repo.get_latest_run(conn)
    run_id = run["run_id"] if run else None
    out_dir = config.evidence_dir(period, run_id) if run_id else config.EVIDENCE_DIR / period
    checklist_path = out_dir / "checklist.json"
    write_evidence(
        conn,
        period=period,
        run_id=run_id,
        seed=seed,
        out_dir=out_dir,
        db_path=db_file,
        report_path=config.report_path(seed),
        checklist_path=checklist_path if checklist_path.exists() else None,
    )
    console.print(f"[bold]Evidence folder re-written:[/bold] {out_dir}")
    conn.close()


@app.command(name="verify-evidence")
def verify_evidence_cmd(
    directory: str = typer.Argument(..., help="An evidence/<period>/<run_id>/ directory."),
) -> None:
    """Recomputes every file's hash against manifest.json, and for each
    approved proposal, confirms the posted entry, audit trail, and
    proposal<->entry link all agree. Prints every problem found; exits 1 if
    any were found.
    """
    from pathlib import Path

    from recon.close.evidence import verify_evidence

    problems = verify_evidence(Path(directory))
    if not problems:
        console.print(f"[green]OK -- no problems found in {directory}[/green]")
        return
    console.print(f"[red]{len(problems)} problem(s) found in {directory}:[/red]")
    for p in problems:
        console.print(f"  - {p}")
    raise typer.Exit(1)


@app.command(name="eval")
def eval_cmd(
    seeds: str = typer.Option(..., "--seeds", help="e.g. '1-3' or '4-13' or '4,5,6'."),
    month: str = typer.Option(config.DEFAULT_MONTH, "--month", help="Statement month, YYYY-MM."),
    baseline: bool = typer.Option(
        False, "--baseline", help="SQL matching only, no agent, no API calls."
    ),
    model: str = typer.Option(None, "--model", help="Model id for the agent."),
    provider: str = typer.Option("navigator", "--provider", help="'anthropic' or 'navigator'."),
    inject: bool = typer.Option(False, "--inject", help="Plant a prompt-injection test case."),
    prompt_variant: str = typer.Option(
        "skill",
        "--prompt-variant",
        help="'skill' (role + SKILL.md) or 'minimal' (role only), add-on 2.",
    ),
) -> None:
    """Score the agent (or the SQL baseline) against the answer key across
    seeds. Tune on 1-3; report on 4-13, held out. Never approves or posts.
    """
    from recon.agent.llm import AnthropicClient, make_navigator_client
    from recon.evals.run_evals import SeedRangeError, parse_seeds, run_evals

    try:
        seed_list = parse_seeds(seeds)
    except SeedRangeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    client = None
    if not baseline:
        if provider == "navigator":
            client = make_navigator_client(model=model)
        elif provider == "anthropic":
            client = AnthropicClient(model=model)
        else:
            console.print(f"[red]Unknown --provider {provider!r}.[/red]")
            raise typer.Exit(1)

    run_evals(seed_list, month=month, client=client, inject=inject, prompt_variant=prompt_variant)


if __name__ == "__main__":
    app()
