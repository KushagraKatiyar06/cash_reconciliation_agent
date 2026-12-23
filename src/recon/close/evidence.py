"""Writes (and later re-writes) a run's evidence folder: everything someone
else would need to check any posted entry without touching live state --
docs/addons/03-month-end-close.md.

Callable more than once against the same `out_dir`: `recon close` writes it
right after close (proposals still pending), and `recon approve`/`recon
evidence` re-snapshot it afterwards so `approvals.json` and the DB copy
reflect the real decisions. `manifest.json` is always written last, from
whatever is on disk at that moment -- it is the thing `verify_evidence`
trusts.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from recon.db import repo
from recon.models import Decision


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dump_jsonable(rows: list) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in rows]


def _audit_log_jsonl(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        """
        SELECT id, time, run_id, actor, action, inputs, output, model, prompt_version
        FROM audit_log ORDER BY id
        """
    ).fetchall()
    lines = [json.dumps(dict(r), default=str) for r in rows]
    return ("\n".join(lines) + "\n") if lines else ""


def write_evidence(
    conn: sqlite3.Connection,
    *,
    period: str,
    run_id: str | None,
    seed: int,
    out_dir: Path,
    db_path: Path,
    report_path: Path | None = None,
    checklist_path: Path | None = None,
    input_file_hashes: dict[str, str] | None = None,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)

    proposals = repo.list_proposals(conn)
    approvals = [p for p in proposals if p.decision != Decision.PENDING]

    (out_dir / "proposals.json").write_text(
        json.dumps(_dump_jsonable(proposals), indent=2), encoding="utf-8"
    )
    (out_dir / "approvals.json").write_text(
        json.dumps(_dump_jsonable(approvals), indent=2), encoding="utf-8"
    )
    (out_dir / "audit_log.jsonl").write_text(_audit_log_jsonl(conn), encoding="utf-8")

    report_dest = out_dir / "report.md"
    if (
        report_path is not None
        and report_path.exists()
        and report_path.resolve() != report_dest.resolve()
    ):
        shutil.copy(report_path, report_dest)
    checklist_dest = out_dir / "checklist.json"
    if (
        checklist_path is not None
        and checklist_path.exists()
        and checklist_path.resolve() != checklist_dest.resolve()
    ):
        shutil.copy(checklist_path, checklist_dest)
    if input_file_hashes is not None:
        (out_dir / "input_file_hashes.json").write_text(
            json.dumps(input_file_hashes, indent=2), encoding="utf-8"
        )

    # A full DB copy via the backup API (not a plain file copy): correct
    # even if `conn` has uncommitted pages, and produces a standalone,
    # openable sqlite file -- exactly what "check from the evidence folder
    # alone" means.
    conn.commit()
    db_copy_path = out_dir / "recon.db"
    if db_copy_path.exists():
        db_copy_path.unlink()
    src = sqlite3.connect(db_path)
    dest = sqlite3.connect(db_copy_path)
    try:
        src.backup(dest)
    finally:
        dest.close()
        src.close()

    manifest = {
        "period": period,
        "run_id": run_id,
        "seed": seed,
        "files": {
            f.name: _sha256_file(f)
            for f in sorted(out_dir.iterdir())
            if f.is_file() and f.name != "manifest.json"
        },
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out_dir


def verify_evidence(evidence_dir: Path) -> list[str]:
    """Re-checks a written evidence folder. Returns every problem found
    (empty list = clean). Never raises for an ordinary mismatch -- that's
    the point, it's a report, not an assertion.
    """
    problems: list[str] = []
    manifest_path = evidence_dir / "manifest.json"
    if not manifest_path.exists():
        return [f"{manifest_path.name}: missing"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for filename, expected_hash in manifest.get("files", {}).items():
        path = evidence_dir / filename
        if not path.exists():
            problems.append(f"{filename}: listed in manifest but missing")
            continue
        if _sha256_file(path) != expected_hash:
            problems.append(f"{filename}: content does not match its manifest hash")

    db_copy_path = evidence_dir / "recon.db"
    approvals_path = evidence_dir / "approvals.json"
    if not db_copy_path.exists() or not approvals_path.exists():
        return problems  # nothing further to cross-check

    approvals = json.loads(approvals_path.read_text(encoding="utf-8"))
    conn = sqlite3.connect(db_copy_path)
    conn.row_factory = sqlite3.Row
    try:
        for proposal in approvals:
            if proposal["decision"] != "approved":
                continue
            pid = proposal["id"]
            entry_id = proposal.get("posted_entry_id")
            if not entry_id:
                problems.append(f"proposal {pid}: approved but has no posted_entry_id")
                continue

            entry = conn.execute(
                "SELECT proposal_id FROM gl_entry WHERE id = ?", (entry_id,)
            ).fetchone()
            if entry is None:
                problems.append(f"proposal {pid}: posted_entry_id {entry_id} not in gl_entry")
                continue
            if entry["proposal_id"] != pid:
                problems.append(
                    f"proposal {pid}: gl_entry {entry_id}.proposal_id "
                    f"({entry['proposal_id']}) does not point back to it"
                )

            posted_lines = conn.execute(
                "SELECT account, debit_cents, credit_cents FROM gl_line "
                "WHERE entry_id = ? ORDER BY line_no",
                (entry_id,),
            ).fetchall()
            posted = [dict(r) for r in posted_lines]
            approved = [
                {
                    "account": line["account"],
                    "debit_cents": line["debit_cents"],
                    "credit_cents": line["credit_cents"],
                }
                for line in proposal["lines"]
            ]
            if posted != approved:
                problems.append(f"proposal {pid}: posted lines differ from the approved lines")

            post_audit_rows = conn.execute(
                "SELECT output FROM audit_log WHERE action = 'post'"
            ).fetchall()
            if not any(
                json.loads(r["output"]).get("posted_entry_id") == entry_id for r in post_audit_rows
            ):
                problems.append(f"proposal {pid}: no audit_log 'post' row for {entry_id}")
    finally:
        conn.close()

    return problems
