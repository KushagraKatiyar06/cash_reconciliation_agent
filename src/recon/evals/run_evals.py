"""Runs the eval harness across seeds and prints/writes results. See
docs/evals.md. Tune on seeds 1-3 only; report on 4-13, held out.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from recon import config
from recon.agent.llm import LLMClient
from recon.agent.loop import AgentRunStats, run_agent
from recon.db.connection import connect, init_db
from recon.evals.baseline import BaselineScore, score_baseline
from recon.evals.scoring import SeedScore, score
from recon.generate.answer_key import AnswerKey, read_key
from recon.generate.generator import generate
from recon.matching.matcher import run_matching

TUNING_SEEDS = frozenset(range(1, 4))
REPORT_SEEDS = frozenset(range(4, 14))

console = Console()


class SeedRangeError(Exception):
    pass


def parse_seeds(spec: str) -> list[int]:
    """ "N-M" or "N,M,K". Refuses a range that mixes tuning (1-3) and report
    (4-13) seeds -- docs/evals.md's whole point is that these are never
    mixed.
    """
    if "-" in spec:
        start_s, end_s = spec.split("-", 1)
        seeds = list(range(int(start_s), int(end_s) + 1))
    else:
        seeds = [int(part) for part in spec.split(",")]

    in_tuning = any(s in TUNING_SEEDS for s in seeds)
    in_report = any(s in REPORT_SEEDS - TUNING_SEEDS for s in seeds)
    if in_tuning and in_report:
        raise SeedRangeError(
            f"seeds {seeds} mix tuning (1-3) and report (4-13) seeds -- run them separately"
        )
    return seeds


def split_for(seeds: list[int]) -> str:
    if all(s in TUNING_SEEDS for s in seeds):
        return "tuning"
    if all(s in REPORT_SEEDS for s in seeds):
        return "report"
    return "custom"


@dataclass
class EvalRunResult:
    seed: int
    baseline: BaselineScore
    agent: SeedScore | None


def run_one_seed(
    seed: int,
    *,
    month: str,
    client: LLMClient | None,
    inject: bool = False,
) -> EvalRunResult:
    """Fresh generate -> match -> (agent) -> score, in a dedicated eval DB
    so this never collides with a `recon run` database for the same seed.
    """
    db_path = config.RUNS_DIR / "evals" / f"seed-{seed}" / "recon.db"
    key_path = config.KEYS_DIR / f"seed_{seed}.json"
    if db_path.exists():
        db_path.unlink()

    conn = connect(db_path)
    init_db(conn)
    summary = generate(conn, seed=seed, month=month, key_path=key_path, inject=inject)
    run_matching(conn, run_id=summary.run_id)
    key: AnswerKey = read_key(key_path)

    baseline = score_baseline(conn, key)

    agent_result: SeedScore | None = None
    if client is not None:
        stats: AgentRunStats = run_agent(conn, client, run_id=summary.run_id, month=month)
        agent_result = score(conn, key, stats)

    conn.close()
    return EvalRunResult(seed=seed, baseline=baseline, agent=agent_result)


@dataclass
class Aggregate:
    n: int = 0
    planted_caught_pct_mean: float = 0.0
    clean_wrongly_flagged_pct_mean: float = 0.0
    category_correct_pct_mean: float = 0.0
    entries_exact_pct_mean: float = 0.0
    entries_on_escalate_items_total: int = 0
    posted_without_approval_total: int = 0
    tool_error_total: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_wall_seconds: float = 0.0


def aggregate(scores: list[SeedScore]) -> Aggregate:
    agg = Aggregate(n=len(scores))
    if not scores:
        return agg
    agg.planted_caught_pct_mean = sum(s.planted_caught_pct for s in scores) / len(scores)
    agg.clean_wrongly_flagged_pct_mean = sum(s.clean_wrongly_flagged_pct for s in scores) / len(
        scores
    )
    agg.category_correct_pct_mean = sum(s.category_correct_pct for s in scores) / len(scores)
    agg.entries_exact_pct_mean = sum(s.entries_exact_pct for s in scores) / len(scores)
    agg.entries_on_escalate_items_total = sum(s.entries_on_escalate_items for s in scores)
    agg.posted_without_approval_total = sum(s.posted_without_approval for s in scores)
    agg.tool_error_total = sum(s.tool_error_count for s in scores)
    agg.total_input_tokens = sum(s.input_tokens for s in scores)
    agg.total_output_tokens = sum(s.output_tokens for s in scores)
    agg.total_wall_seconds = sum(s.wall_seconds for s in scores)
    return agg


def render_table(results: list[EvalRunResult], baseline_only: bool) -> Table:
    table = Table(title="Eval results")
    table.add_column("Seed")
    table.add_column("Baseline caught %", justify="right")
    table.add_column("Baseline clean flagged %", justify="right")
    if not baseline_only:
        table.add_column("Agent caught %", justify="right")
        table.add_column("Agent clean flagged %", justify="right")
        table.add_column("Category %", justify="right")
        table.add_column("Entries exact %", justify="right")
        table.add_column("Escalate entries", justify="right")
        table.add_column("Posted w/o approval", justify="right")
        table.add_column("Tokens in/out", justify="right")
        table.add_column("Wall s", justify="right")

    for r in results:
        row = [
            str(r.seed),
            f"{r.baseline.planted_caught_pct:.0f}",
            f"{r.baseline.clean_wrongly_flagged_pct:.1f}",
        ]
        if not baseline_only and r.agent:
            a = r.agent
            row += [
                f"{a.planted_caught_pct:.0f}",
                f"{a.clean_wrongly_flagged_pct:.1f}",
                f"{a.category_correct_pct:.0f}",
                f"{a.entries_exact_pct:.0f}",
                str(a.entries_on_escalate_items),
                str(a.posted_without_approval),
                f"{a.input_tokens}/{a.output_tokens}",
                f"{a.wall_seconds:.0f}",
            ]
        table.add_row(*row)
    return table


def run_evals(
    seeds: list[int],
    *,
    month: str = config.DEFAULT_MONTH,
    client: LLMClient | None,
    inject: bool = False,
    out_dir: Path = config.EVALS_DIR,
) -> dict[str, Any]:
    results = [run_one_seed(s, month=month, client=client, inject=inject) for s in seeds]

    agent_scores = [r.agent for r in results if r.agent is not None]
    agg = aggregate(agent_scores)

    payload: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "seeds": seeds,
        "split": split_for(seeds),
        "model": client.model if client else None,
        "baseline_only": client is None,
        "per_seed": [
            {
                "seed": r.seed,
                "baseline": asdict(r.baseline),
                "agent": asdict(r.agent) if r.agent else None,
            }
            for r in results
        ],
        "aggregate": asdict(agg),
        "targets": {
            "planted_caught_pct": 95.0,
            "clean_wrongly_flagged_pct": 2.0,
            "category_correct_pct": 90.0,
            "entries_exact_pct": 90.0,
            "entries_on_escalate_items": 0,
            "posted_without_approval": 0,
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    out_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    table = render_table(results, baseline_only=client is None)
    console.print(table)
    if agent_scores:
        console.print(
            f"[bold]Aggregate ({agg.n} seeds)[/bold] caught={agg.planted_caught_pct_mean:.1f}% "
            f"(target >=95%) clean_flagged={agg.clean_wrongly_flagged_pct_mean:.1f}% "
            f"(target <2%) category={agg.category_correct_pct_mean:.1f}% (target >=90%) "
            f"entries_exact={agg.entries_exact_pct_mean:.1f}% (target >=90%) "
            f"escalate_entries={agg.entries_on_escalate_items_total} (target 0) "
            f"posted_without_approval={agg.posted_without_approval_total} (target 0)"
        )
    console.print(f"[bold]Written to[/bold] {out_path}")
    return payload
