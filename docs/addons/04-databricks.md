# Add-on 4 — Databricks version

Move ingestion layers to Delta: raw → bronze, cleaned → silver, reconciliation tables → gold.

- `databricks/` folder with notebooks or a Python wheel job; PySpark only here, never imported
  by core.
- Port `match.sql` to Spark SQL with the same two candidate queries; reuse the Python greedy
  assignment (collect candidates — small data) so tie-breaking is identical.
- Keep the matching tests: parametrize them over a backend (`sqlite`, `spark`) where feasible.

## Done when

For the same seed, the set of (bank_id, gl_entry_id, rule) matches equals the SQLite version.
Provide a comparison script that diffs the two.

Plan this in more detail only when add-ons 1–3 are done.
