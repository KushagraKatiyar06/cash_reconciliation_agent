"""The month-end close checklist: an ordered list of steps with status
`done | failed | waiting_for_approval`, rendered with rich and saved as
JSON -- docs/addons/03-month-end-close.md.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rich.table import Table


@dataclass
class ChecklistStep:
    name: str
    status: str  # "done" | "failed" | "waiting_for_approval"
    detail: str = ""


@dataclass
class Checklist:
    period: str
    seed: int
    run_id: str | None = None
    steps: list[ChecklistStep] = field(default_factory=list)

    def add(self, name: str, status: str, detail: str = "") -> None:
        self.steps.append(ChecklistStep(name=name, status=status, detail=detail))

    @property
    def all_done_or_waiting(self) -> bool:
        """True unless some step outright `failed` -- `waiting_for_approval`
        is the expected terminal state for a close that stops cleanly.
        """
        return all(s.status != "failed" for s in self.steps)


_STYLE_BY_STATUS = {
    "done": "green",
    "waiting_for_approval": "yellow",
    "failed": "red",
}


def render_table(checklist: Checklist) -> Table:
    table = Table(title=f"Close checklist -- {checklist.period} (seed {checklist.seed})")
    table.add_column("Step")
    table.add_column("Status")
    table.add_column("Detail")
    for step in checklist.steps:
        style = _STYLE_BY_STATUS.get(step.status, "")
        table.add_row(
            step.name, f"[{style}]{step.status}[/{style}]" if style else step.status, step.detail
        )
    return table


def write_checklist(checklist: Checklist, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(checklist), indent=2), encoding="utf-8")
