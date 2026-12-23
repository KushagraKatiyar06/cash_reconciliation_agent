# Add-on 3 — Month-end close run

## Command

`recon close --period 2026-11 --seed N` runs: ingestion (add-on 1) → matching → agent →
interest accrual draft → report → **stops** with proposals pending approval.

## Interest accrual (code does the math)

- New accounts: 2100 Interest payable, 7100 Interest expense (add to `Account`).
- `recon/close/accrual.py`: `monthly_interest_30_360(principal_cents, annual_rate_bp) -> int`.
  $1,000,000 at 5% → `100_000_000 * 500 / 10_000 / 12` = 416,666.67 cents → round half-up to
  416,667 cents = $4,166.67. Use `Decimal` for the intermediate, return int cents.
- Creates a proposal (category `interest_accrual`, treatment `entry`, actor `system:close`):
  Dr 7100 / Cr 2100. Note this entry does **not** touch Cash, so `validate_lines`'s
  cash-line rule must be category-aware (only cash-recon categories require it). Log in decisions.md.
- Goes through the same `recon approve` gate.

## Close checklist

`recon/close/checklist.py`: ordered steps with status `done | failed | waiting_for_approval`,
rendered with rich and saved as `checklist.json`.

## Evidence folder

`evidence/<period>/<run_id>/`: input file SHA-256 hashes, `report.md`, `proposals.json`,
`approvals.json`, `audit_log.jsonl`, eval results (if run), `checklist.json`, and a copy of
the DB. Goal: someone else can verify any posted entry from this folder alone.

## GitHub Actions

`.github/workflows/month-end.yml`: scheduled (cron) + manual dispatch; `uv sync`; runs close
on synthetic data with `ScriptedClient` or a real key from secrets; uploads the evidence folder
as an artifact. It never approves.

## Done when

Someone else could check any posted entry from the evidence folder alone.
