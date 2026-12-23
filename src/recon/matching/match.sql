-- Candidate-pair queries for the two deterministic matching rules.
-- See docs/matching.md. Loaded and split on "-- name:" markers by matcher.py.
-- matcher.py applies the one-to-one assignment on top of these candidates.

-- name: rule1_candidates
-- Same reference and amount, dates within 3 days. Ordered so the greedy
-- assignment in matcher.py prefers the smallest date gap, then lowest ids
-- (a deterministic, arbitrary tiebreak for same-gap ties, e.g. duplicates).
SELECT
  b.id AS bank_id,
  g.entry_id AS gl_entry_id,
  ABS(julianday(b.date) - julianday(g.date)) AS date_gap
FROM bank_txn b
JOIN gl_cash g
  ON g.source = 'ledger'
  AND b.reference IS NOT NULL AND b.reference != ''
  AND g.reference IS NOT NULL AND g.reference != ''
  AND b.reference = g.reference
  AND b.amount_cents = g.amount_cents
  AND ABS(julianday(b.date) - julianday(g.date)) <= 3
ORDER BY date_gap ASC, b.id ASC, g.entry_id ASC;

-- name: rule2_candidates
-- Same amount, dates within 5 days, references don't conflict (one or both
-- blank, or equal), kept only when the bank row has exactly one GL candidate
-- AND that GL row has exactly one bank candidate (computed with window
-- functions below). Run by matcher.py only over records still unmatched
-- after rule 1.
WITH candidates AS (
  SELECT
    b.id AS bank_id,
    g.entry_id AS gl_entry_id,
    ABS(julianday(b.date) - julianday(g.date)) AS date_gap
  FROM bank_txn b
  JOIN gl_cash g
    ON g.source = 'ledger'
    AND b.amount_cents = g.amount_cents
    AND ABS(julianday(b.date) - julianday(g.date)) <= 5
    AND (
      b.reference IS NULL OR b.reference = ''
      OR g.reference IS NULL OR g.reference = ''
      OR b.reference = g.reference
    )
  WHERE NOT EXISTS (SELECT 1 FROM match m WHERE m.bank_id = b.id)
    AND NOT EXISTS (SELECT 1 FROM match m WHERE m.gl_entry_id = g.entry_id)
),
counted AS (
  SELECT
    c.*,
    COUNT(*) OVER (PARTITION BY c.bank_id) AS bank_candidate_count,
    COUNT(*) OVER (PARTITION BY c.gl_entry_id) AS gl_candidate_count
  FROM candidates c
)
SELECT bank_id, gl_entry_id, date_gap
FROM counted
WHERE bank_candidate_count = 1 AND gl_candidate_count = 1
ORDER BY date_gap ASC, bank_id ASC, gl_entry_id ASC;
