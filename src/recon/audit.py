"""Append-only audit logging.

Every match, tool call, proposal, decision, and post goes through `log_event`.
The table itself rejects UPDATE/DELETE via triggers (see db/schema.sql); this
module just provides one consistent way to write a row so inputs/outputs are
always JSON with sorted keys (diffable, deterministic).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any


def log_event(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    inputs: dict[str, Any],
    output: dict[str, Any],
    run_id: str | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> None:
    """Write one append-only audit row.

    `actor` is one of 'system:generator', 'system:matcher', 'agent:<model>',
    or 'human:<name>' -- see docs/data-model.md. Audit `time` is wall-clock
    real time (unlike generated data, which must be deterministic from the seed).
    """
    conn.execute(
        """
        INSERT INTO audit_log (time, run_id, actor, action, inputs, output, model, prompt_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            datetime.now(UTC).isoformat(),
            run_id,
            actor,
            action,
            json.dumps(inputs, sort_keys=True, default=str),
            json.dumps(output, sort_keys=True, default=str),
            model,
            prompt_version,
        ),
    )
    conn.commit()
