"""Add-on 1 (SAP-style ingestion): docs/addons/01-ingestion.md.

Covers the sign convention, each halt condition, each messy case, and the
two "done when"s: loading the same files twice gives identical tables, and
ingesting gives the same core tables (and the same SQL matches) as loading
the same seed directly.
"""

from __future__ import annotations

import csv
import random

import pytest

from recon.db import repo
from recon.db.connection import connect, init_db
from recon.generate.generator import build_dataset, load_dataset
from recon.ingest import messy
from recon.ingest.checks import IngestionHalt
from recon.ingest.exporters import write_export
from recon.ingest.pipeline import run_ingestion
from recon.matching.matcher import run_matching


def _build(seed, month="2026-11"):
    rng = random.Random(seed)
    return build_dataset(seed=seed, month=month, rng=rng), rng


def _dump_core_tables(conn):
    return (
        [b.model_dump() for b in repo.list_bank_txns(conn)],
        [g.model_dump() for g in repo.list_gl_cash(conn)],
        repo.get_any_statement(conn),
    )


# ---------------------------------------------------------------------------
# Equivalence with the direct-load path (the add-on's core "done when")
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_ingested_tables_match_direct_load(tmp_path, seed):
    ds, _ = _build(seed)

    direct_conn = connect(tmp_path / "direct.db")
    init_db(direct_conn)
    load_dataset(direct_conn, ds, tmp_path / "key.json")

    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    files_conn = connect(tmp_path / "files.db")
    init_db(files_conn)
    run_ingestion(files_conn, out_dir, month=ds.month, run_id=ds.run_id)

    assert _dump_core_tables(direct_conn) == _dump_core_tables(files_conn)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_ingested_matching_equals_direct_load_matching(tmp_path, seed):
    ds, _ = _build(seed)

    direct_conn = connect(tmp_path / "direct.db")
    init_db(direct_conn)
    load_dataset(direct_conn, ds, tmp_path / "key.json")
    run_matching(direct_conn, run_id=ds.run_id)
    direct_matches = sorted(
        (m["bank_id"], m["gl_entry_id"], m["rule"]) for m in repo.list_matches(direct_conn)
    )

    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    files_conn = connect(tmp_path / "files.db")
    init_db(files_conn)
    run_ingestion(files_conn, out_dir, month=ds.month, run_id=ds.run_id)
    run_matching(files_conn, run_id=ds.run_id)
    files_matches = sorted(
        (m["bank_id"], m["gl_entry_id"], m["rule"]) for m in repo.list_matches(files_conn)
    )

    assert direct_matches == files_matches
    assert len(direct_matches) > 0


# ---------------------------------------------------------------------------
# Loading the same files twice
# ---------------------------------------------------------------------------


def test_loading_the_same_files_twice_gives_identical_core_tables(conn, tmp_path):
    ds, _ = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)

    run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)
    first = _dump_core_tables(conn)

    summary_second = run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)
    second = _dump_core_tables(conn)

    assert first == second
    assert summary_second.gl_entries_inserted == 0
    assert summary_second.bank_txns_inserted == 0
    assert summary_second.files_loaded == 0  # every file deduped by content hash


# ---------------------------------------------------------------------------
# Sign conversion (S = debit, H = credit)
# ---------------------------------------------------------------------------


def test_shkzg_sign_is_applied_correctly(conn, tmp_path):
    ds, _ = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)

    # every debit line (S) is positive, every credit line (H) is negative --
    # join clean_doc_line back to the raw BSEG rows it was derived from.
    rows = conn.execute(
        """
        SELECT b.wrbtr AS wrbtr, b.shkzg AS shkzg, c.signed_amount_cents AS signed_amount_cents
        FROM clean_doc_line c
        JOIN raw_bseg b
          ON b.belnr = c.belnr AND b.gjahr = c.gjahr AND CAST(b.buzei AS INT) = c.buzei
        LIMIT 50
        """
    ).fetchall()
    assert rows
    for row in rows:
        amount = int(row["wrbtr"])
        if row["shkzg"] == "S":
            assert row["signed_amount_cents"] == amount
        else:
            assert row["signed_amount_cents"] == -amount


# ---------------------------------------------------------------------------
# Halt conditions
# ---------------------------------------------------------------------------


def _rewrite_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def test_halts_when_a_document_does_not_balance(conn, tmp_path):
    ds, _ = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)

    bseg_path = out_dir / "BSEG.csv"
    rows = list(csv.DictReader(bseg_path.open(encoding="utf-8")))
    idx = next(i for i, r in enumerate(rows) if r["BELNR"] != "0000000000")
    rows[idx]["WRBTR"] = str(int(rows[idx]["WRBTR"]) + 100)
    _rewrite_csv(bseg_path, rows)

    with pytest.raises(IngestionHalt, match="do not balance"):
        run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)


def test_halts_when_a_bank_file_does_not_roll_forward(conn, tmp_path):
    ds, _ = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)

    bank_files = sorted(out_dir.glob("bank_*.csv"))
    target = bank_files[1]
    rows = list(csv.DictReader(target.open(encoding="utf-8")))
    for row in rows:
        row["opening_balance_cents"] = str(int(row["opening_balance_cents"]) + 500)
    _rewrite_csv(target, rows)

    with pytest.raises(IngestionHalt):
        run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)


def test_halts_when_row_totals_differ_between_layers(conn, tmp_path, monkeypatch):
    """Simulates a row silently vanishing between raw and clean by deleting
    a clean_doc_line row after clean_all has already run once, then forcing
    clean_all to see it as already-cleaned (so it won't be re-derived) and
    re-running just the totals check.
    """
    ds, _ = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)

    # Directly corrupt the clean layer: drop one clean_doc_line row without
    # a matching ingest_reject row, so raw != clean + rejected.
    row = conn.execute("SELECT belnr, gjahr, buzei FROM clean_doc_line LIMIT 1").fetchone()
    conn.execute(
        "DELETE FROM clean_doc_line WHERE belnr = ? AND gjahr = ? AND buzei = ?",
        (row["belnr"], row["gjahr"], row["buzei"]),
    )
    conn.commit()

    from recon.ingest.checks import check_layer_totals

    with pytest.raises(IngestionHalt, match="BSEG row totals differ"):
        check_layer_totals(conn)


# ---------------------------------------------------------------------------
# Messy cases
# ---------------------------------------------------------------------------


def test_messy_duplicate_bank_file_is_deduped(conn, tmp_path):
    ds, rng = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    manifest = messy.add_messy_cases(ds, out_dir, rng)
    assert manifest.duplicated_bank_file is not None

    summary = run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)
    assert summary.files_deduped >= 1

    # The duplicated file's rows never got double-counted into bank_txn.
    bank_rows = conn.execute("SELECT COUNT(*) AS c FROM clean_bank").fetchone()["c"]
    assert bank_rows == len(repo.list_bank_txns(conn))


def test_messy_late_entry_is_still_loaded_once_its_file_arrives(tmp_path):
    ds, rng = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    manifest = messy.add_messy_cases(ds, out_dir, rng)
    late_id = manifest.late_entry_gl_id
    assert late_id is not None

    conn = connect(tmp_path / "recon.db")
    init_db(conn)

    # First delivery batch: everything except the late doc's own files.
    early_files = [p for p in out_dir.glob("*.csv") if p.name not in manifest.late_entry_files]
    import shutil

    batch1 = tmp_path / "batch1"
    batch1.mkdir()
    for p in early_files:
        shutil.copy(p, batch1 / p.name)
    run_ingestion(conn, batch1, month=ds.month, run_id=ds.run_id)
    assert conn.execute("SELECT 1 FROM gl_entry WHERE id = ?", (late_id,)).fetchone() is None

    # Second batch: the full directory, including the late doc's files.
    run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)
    assert conn.execute("SELECT 1 FROM gl_entry WHERE id = ?", (late_id,)).fetchone() is not None


def test_messy_reversed_pair_both_load_but_neither_is_a_matching_exception(conn, tmp_path):
    ds, rng = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    manifest = messy.add_messy_cases(ds, out_dir, rng)
    original_id, reversal_id = manifest.reversed_pair_ids

    run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)

    assert conn.execute("SELECT 1 FROM gl_entry WHERE id = ?", (original_id,)).fetchone()
    assert conn.execute("SELECT 1 FROM gl_entry WHERE id = ?", (reversal_id,)).fetchone()
    assert (
        conn.execute(
            "SELECT reverses_entry_id FROM gl_entry WHERE id = ?", (reversal_id,)
        ).fetchone()["reverses_entry_id"]
        == original_id
    )

    # Both legs are excluded from gl_cash, so matching never sees them as
    # unexplained exceptions.
    assert repo.get_gl_cash_one(conn, original_id) is None
    assert repo.get_gl_cash_one(conn, reversal_id) is None

    run_matching(conn, run_id=ds.run_id)
    exception_ids = {g.entry_id for g in repo.list_unmatched_gl_cash(conn)}
    assert original_id not in exception_ids
    assert reversal_id not in exception_ids


def test_messy_bad_row_is_rejected_and_its_document_still_balances(conn, tmp_path):
    ds, rng = _build(1)
    out_dir = tmp_path / "export"
    write_export(ds, out_dir)
    manifest = messy.add_messy_cases(ds, out_dir, rng)

    run_ingestion(conn, out_dir, month=ds.month, run_id=ds.run_id)

    rejects = conn.execute(
        "SELECT reason FROM ingest_reject WHERE reason LIKE '%WRBTR%'"
    ).fetchall()
    assert len(rejects) == 1
    assert "NOT-A-NUMBER" in rejects[0]["reason"]

    # The opening entry's real lines were untouched by the junk row and
    # still made it into gl_entry/gl_line.
    opening_id = manifest.bad_row_attached_to
    assert opening_id == "G0000"
    assert repo.get_gl_lines(conn, opening_id)
