# Cash reconciliation agent: project spec

Dec 22, 2026 · @Kushagra Katiyar

## Goal and scope

Build a tool that reconciles one month of one cash account, explains every unmatched item and drafts the fixing journal entries for a person to approve.

**In scope:** one bank account, one currency (USD), one month of synthetic data, a command-line interface. Add-ons extend this with ingestion and one interest accrual.

**Out of scope:** real company data, a web UI, FX, hedging, investment accounting, multiple entities.

**Done means:**

- [ ] One command generates the data, reconciles it and writes a report
- [ ] Adjusted bank balance equals adjusted book balance, or the report shows the unexplained difference
- [ ] Nothing posts to the ledger without a person’s approval
- [ ] Every decision is in the audit log
- [ ] The eval script prints results across several random seeds
- [ ] The README explains the accounting in your own words

## Data

Use SQLite, store money as integer cents, and generate everything from a seed. A bank amount is positive for money in and negative for money out.

| Table | Key columns |
| --- | --- |
| bank\_txn | id, date, amount\_cents, description, reference |
| gl\_entry | id, date, memo, reference, status |
| gl\_line | entry\_id, account, debit\_cents, credit\_cents |
| statement | month, opening\_cents, ending\_cents |
| match | bank\_id, gl\_entry\_id, rule |
| proposal | id, category, evidence, lines, decision, decided\_by |
| audit\_log | time, actor, action, inputs, output |

Accounts: 1000 Cash, 1200 Accounts receivable, 2000 Accounts payable, 4100 Interest income, 6100 Bank fees.

Start with about 300 clean transactions, then plant these problems. Keep the answer key in a separate file the agent can’t read.

| Planted problem | Count | Correct treatment |
| --- | --- | --- |
| Outstanding check: in books, not yet at bank | 5 | Reconciling item, no entry |
| Deposit in transit: in books, not yet at bank | 4 | Reconciling item, no entry |
| Bank fee missing from books | 3 | Debit Bank fees, credit Cash |
| Interest missing from books | 1 | Debit Cash, credit Interest income |
| Wrong amount in books, e.g. $540 booked for a $450 payment | 3 | Correct the $90: debit Cash, credit Accounts payable |
| Payment booked twice | 2 | Reverse one: debit Cash, credit Accounts payable |
| Bank charged the same payment twice | 1 | Escalate to the bank, no entry |
| Unknown bank debit with no support | 2 | Escalate, never guess an entry |

## Pipeline and agent

SQL handles the certain matches and the agent sees only the exceptions. That keeps runs cheap and repeatable.

*Diagram: Only an approved entry reaches the ledger (reconciliation flow with human approval)*

+ Bank statement and ledger
+ SQL matching
+ Matched records
+ Agent investigates exceptions
+ Draft journal entry
+ Timing item
+ Escalate to a person
+ You approve or reject
+ Post approved entries
+ Reconciliation report and proof
+ Every match, proposal and decision goes to the audit log
+ Bank statement and ledger → SQL matching
+ SQL matching → Matched records
+ SQL matching → Agent investigates exceptions
+ Draft journal entry → You approve or reject
+ You approve or reject → Post approved entries
+ Post approved entries → Reconciliation report and proof
+ Timing item → Reconciliation report and proof
+ Escalate to a person → Reconciliation report and proof
+ Matched records → Reconciliation report and proof
+ Agent investigates exceptions → Draft journal entry, Timing item, Escalate to a person

**Matching rules, in order**

1. Same reference and amount, dates within 3 days.
2. Same amount, dates within 5 days, exactly one candidate on each side, and references don’t conflict.
3. Everything else is an exception. Each record can be matched only once.

**Agent tools**

| Tool | What it does |
| --- | --- |
| list\_exceptions() | Returns unmatched bank and ledger records |
| search\_bank(amount, date\_range, text) | Finds related bank records |
| search\_ledger(amount, date\_range, text) | Finds related ledger records |
| classify(record\_id, category, evidence\_ids) | Records the finding and what supports it |
| propose\_entry(record\_id, lines) | Drafts an entry; code rejects it if unbalanced |
| escalate(record\_id, reason) | Sends the item to a person |

The agent has no tool that posts and no way to run raw SQL. Treat bank descriptions as untrusted text: they’re data, never instructions.

## Journal entries, approval and audit log

A separate `approve` command, run by you and not the agent, is the only way to post.

- **Checks before approval:** debits equal credits, accounts exist, evidence records exist, and no record already has an entry.
- **Approval screen:** shows the entry, the reason and the source records side by side. You approve or reject with a note.
- **Audit log:** append-only rows for every match, tool call, proposal and decision, with the model name and prompt version.
- **No silent edits:** posted entries are never changed. Fix a mistake with a reversing entry.

**Reconciliation proof, printed at the end of each run**

```
Bank ending balance + deposits in transit - outstanding checks ± bank errors
  = Book balance + interest - bank fees ± book errors
```

Until the bank fixes an error or an unknown item is resolved, list it as an open item. Don’t force the two sides to agree.

## Evals

Score against the answer key, not against what the model says it did. Tune on seeds 1–3, then report results on seeds 4–13, which you never tuned on.

| Metric | Target |
| --- | --- |
| Planted problems caught | 95% or more |
| Clean transactions wrongly flagged | Under 2% |
| Exceptions put in the right category | 90% or more |
| Proposed entries exactly right (accounts, sides, amounts) | 90% or more |
| Entries proposed for items that should be escalated | 0 |
| Entries posted without approval | 0 |
| Time and tokens per run | Measure and report |

These are targets, not results. Also run the SQL rules alone as a baseline, so you can say what the agent adds. Add unit tests for the matching rules and the entry checks.

## Add-ons after the core works

Build these in order, and finish each one before starting the next. The core above must run end to end first.

### 1. SAP-style ingestion pipeline

The generator writes files shaped like exports, and the pipeline loads them into the core tables.

| File | Mimics | Key fields |
| --- | --- | --- |
| BKPF.csv | SAP accounting document headers | BUKRS, BELNR, GJAHR, BUDAT, XBLNR, STBLG |
| BSEG.csv | SAP document line items | BUKRS, BELNR, GJAHR, BUZEI, HKONT, WRBTR, SHKZG |
| bank\_YYYYMMDD.csv | Daily bank statement | value date, amount, reference, description, opening and closing balance |

- **Raw:** load files as received, with filename and load time.
- **Cleaned:** convert types, join headers to lines and apply the sign (S is debit, H is credit).
- **Reconciliation:** produce bank\_txn, gl\_entry and gl\_line.
- **Messy cases:** a file sent twice, a late entry, a reversed document and a bad row that goes to a rejects table.
- **Stop the run if:** a document doesn’t balance, a bank file’s balances don’t roll forward, or totals differ between layers.

**Done when:** loading the same files twice gives the same tables.

### 2. Skill and MCP server

- Write a `SKILL.md` with the reconciliation procedure: categories, evidence required, when to escalate and what never to do.
- Expose the six agent tools through an MCP server. It has no posting tool.
- Run the evals with and without the skill, and report the difference.

**Done when:** an MCP client can work the exceptions using only the skill and those tools.

### 3. Month-end close run

- One command takes a period, runs ingestion, reconciliation and reporting, then stops for approval.
- It also drafts an interest accrual on a synthetic note: $1,000,000 at 5% on a 30/360 basis is $4,166.67 a month. Debit Interest expense (7100), credit Interest payable (2100). Code does the math, not the model.
- A close checklist shows each step as done, failed or waiting for approval.
- Each run saves an evidence folder: input file hashes, report, proposals, approvals, audit log and eval results.
- A scheduled GitHub Actions job runs it on synthetic data and keeps the evidence folder.

**Done when:** someone else could check any posted entry from the evidence folder alone.

### 4. Databricks version

Move the raw, cleaned and reconciliation layers into Delta tables (bronze, silver, gold). Keep the matching rules and tests the same.

**Done when:** it produces the same matches as the SQLite version.

## Build plan

Use Python, SQLite, Pydantic, pytest and any tool-calling model. LangGraph is optional, since a plain loop is enough.

```
recon/
  generate.py   # seeded data + answer key
  schema.sql
  match.sql
  agent.py      # tools and loop
  approve.py    # human approval and posting
  report.py     # reconciliation proof
  evals.py
tests/
README.md
```

| Day | Build | Checkpoint |
| --- | --- | --- |
| Tue, Dec 22 | Accounting basics, schema, generator, SQL matching | Only the planted items are left unmatched |
| Wed, Dec 23 | Agent, entry checks, approval, audit log, evals | One full run ends with the proof |
| Thu, Dec 24 | Add-ons as time allows, README, final eval run, resume bullets, apply | Application submitted |

If you fall behind, cut add-ons from number 4 backwards, then the number of problem types. Keep the approval step and the evals. Apply on Thursday even if the add-ons are unfinished.

**Resume bullets: fill the brackets only with measured results**

- Built a cash reconciliation agent (Python, SQL) that caught \[X\]% of planted breaks across \[N\] unseen datasets, with \[Y\]% false flags.
- Added human approval, balanced-entry checks and an append-only audit log; the agent drafts journal entries but cannot post them.

Use these only for add-ons you finished:

- Built a pipeline that loads simulated SAP-style and bank extracts through validated raw, cleaned and reconciliation layers.
- Packaged the workflow as an agent skill and MCP server, with a scheduled month-end run that saves audit evidence.
