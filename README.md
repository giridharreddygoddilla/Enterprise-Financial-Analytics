# Enterprise Financial Analytics

A PostgreSQL and Python portfolio project that models the financial operations of a fictional UK retail enterprise. It combines relational database design, deterministic synthetic data generation, financial reconciliation and business analysis.

**Current milestone: Phase 2 complete — certified learning dataset.** The next phase is hands-on SQL business analysis in PostgreSQL, followed by Power BI reporting.

## What the project covers

- Sales, purchasing, inventory and operational master data.
- Accounts receivable and payable, credit notes, payment allocations and refunds.
- Double-entry general ledger, bank transactions and reconciliation.
- Fixed assets, depreciation, loans, interest and multi-currency accounting.
- Draft budgets, forecasts and actual-versus-plan analysis.

## Certified learning database

| Attribute | Verified result |
|---|---:|
| Database | `finance_analytics_learning` |
| Schema | `core` |
| Business period | Jan 2021–Dec 2025 |
| Tables | 53 |
| Rows | 1,979,306 |
| Columns | 1,090 |
| Constraints | 1,579 |
| Triggers | 75 |
| Recorded reconciliation checks | 102,176 |
| Unresolved differences | 0 |
| Monthly periods | 60 |
| Budget rows | 22,320 |
| Budget workflow status | DRAFT |

The [Stage 138 certification report](reports/phase09l9f_learning_dataset_certification.json) is the authoritative snapshot record, dated 19 December 2026. Certification is internal to this synthetic learning project, not an external audit, production readiness or regulatory assurance.

### Reconciled financial reference values

Values are in GBP. Revenue and expenses are cumulative over the five-year period; assets, liabilities, equity and cash are closing balances.

| Metric | Value |
|---|---:|
| Net revenue | 729,172.72 |
| Cost of sales | 434,384.91 |
| Gross profit | 294,787.81 |
| Gross margin | 40.43% |
| Operating expenses | 218,751.86 |
| EBITDA | 76,035.95 |
| EBITDA margin | 10.43% |
| Depreciation | 37,507.24 |
| EBIT | 38,528.71 |
| Interest expense | 5,341.49 |
| Net FX gain/(loss) | -560.28 |
| Profit before tax | 32,626.94 |
| Assets | 357,192.69 |
| Liabilities | 199,408.59 |
| Equity | 157,784.10 |
| Closing cash | 165,870.43 |

Closing trial balance debits and credits both equal 1,097,134.47. The balance sheet and cash bridge differences are zero.

See [accounting policies](documentation/accounting_policies.md) for reporting definitions and [generation rules](documentation/generation_rules.md) for design history and controls.

## Architecture and workflow

```text
Source profiling + FX preparation
              |
PostgreSQL schema + deterministic generation
              |
Commercial, inventory, capital and banking integration
              |
General ledger + FX revaluation + budgets
              |
Canonical CSV assembly and schema validation
              |
Isolated PostgreSQL load + financial reconciliation
              |
Certified learning database + backup       [COMPLETE]
              |
SQL business questions in pgAdmin         [NEXT]
              |
Power BI semantic model and dashboards    [PLANNED]
```

## Repository guide

```text
Enterprise-Financial-Analytics/
  README.md
  requirements.txt
  .gitignore
  config/                  # Development, learning and advanced profiles
  data/
    data_dictionary/       # Schema, mappings, targets and reference metadata
    source_manifest.csv    # Source attribution and input checksums
    raw/                   # Local only
    processed/             # Local only
    generated/             # Local only
    calibration/           # Local only; includes certified canonical CSVs
    backups/               # Local only; PostgreSQL dump
  documentation/
    accounting_policies.md
    generation_rules.md
  reports/                 # Validation, reconciliation and certification evidence
  scripts/
    data_generation/       # Numbered generation and validation scripts
  sql/                     # PostgreSQL database schema and SQL business controls
```

This is a functional directory guide, not an exhaustive file inventory. Generated data, raw sources, calibration workspaces, temporary archives, credentials and backups are deliberately excluded from Git. A repository clone is not itself a populated database.

### Final-stage evidence

| Current script / action | Purpose |
|---|---|
| `133_correct_learning_depreciation_budget.py` | Correct learning budget depreciation plans |
| `134_assemble_final_learning_canonical_dataset.py` | Assemble approved final CSVs |
| `135_validate_final_learning_schema_compatibility.py` | Validate final schema and CSV compatibility |
| `reports/phase09l9c_learning_schema.sql` | Schema snapshot used for isolated load |
| `136_load_final_learning_database.py` | Load and compare typed source records |
| `137_reconcile_final_learning_database.py` | Reconcile the loaded dataset |
| `138_certify_and_freeze_learning_database.py` | Validate a consistent snapshot, create and inspect backup |

Scripts 133–135 were renamed after certification. Historical reports and log messages retain their original stage labels (132b, 133 and 134); they were not rewritten.

- [Canonical assembly](reports/phase09l9a_learning_final_canonical_dataset.json)
- [Schema compatibility](reports/phase09l9b_learning_schema_compatibility.json)
- [Database load](reports/phase09l9d_learning_database_load.json)
- [Financial reconciliation](reports/phase09l9e_learning_database_reconciliation.json)
- [Final certification](reports/phase09l9f_learning_dataset_certification.json)

## Using the existing database in pgAdmin

Tested locally with Python 3.14.10 and PostgreSQL 18.7. The existing learning database is already loaded: there is no need to rerun generation or loaders to start analysis.

1. Connect to the local PostgreSQL server in pgAdmin.
2. Select Databases > finance_analytics_learning > Query Tool.
3. Run the following read-only checks:

```sql
SELECT current_database();

SELECT COUNT(*) AS core_table_count
FROM information_schema.tables
WHERE table_schema = 'core'
  AND table_type = 'BASE TABLE';

SELECT COUNT(*) AS posted_journals
FROM core.journal_entries
WHERE journal_status = 'POSTED';
```

Expect the learning database name, 53 tables and 358,480 posted journals. Use schema-qualified names (e.g. `core.accounts`). The logical freeze is a project rule, not an enforced permission change. Use SELECT queries and read-only transactions; use an isolated copy for write experiments, schema changes or data regeneration.

For engineering work in a separate environment, install the pinned Python dependencies with `python -m pip install -r requirements.txt`. PostgreSQL client utilities, local source files, correct configuration and approved intermediate evidence are also needed. The full historical pipeline is not a one-command clean-clone installer. Do not replay it against the certified learning database.

## Backup and limitations

The private backup is `data/backups/learning/finance_analytics_learning_stage138.dump` (38,466,788 bytes).

SHA-256:
`c906ccbe8ff238df0542ea0193bc8227f94d535436f033d2c687583357adb604`

The archive was readable, its 53 tables were covered, and the exported snapshot passed reconciliation. A restore into a separate database has not yet been tested. Keep the original backup, canonical files and certification reports; do not overwrite them. Final reconciliation checks aggregate party control balances, not a second independent document-by-document FX carrying-value replay. The final snapshot does not independently recompare every source field.

## Sources and attribution

- [UCI Online Retail II](https://doi.org/10.24432/C5CG6D), CC BY 4.0 as recorded in the source manifest: used for retail pattern calibration, not as actual company financial statements.
- [ECB euro foreign exchange reference rates](https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip): used to derive GBP cross rates and monthly aggregates. Redistribution terms remain pending verification.
- Fictional linked transactions, accounting scenarios and planning assumptions generated for learning.

See [source manifest](data/source_manifest.csv) for source roles and recorded raw-file hashes. Do not publish raw datasets, generated files or the database dump while redistribution rights remain unresolved.

## Next phase: business analysis

1. Learn the schema and table relationships.
2. Solve business questions in SQL: sales performance, profitability, customer behaviour, ageing, procurement, inventory, cash flow, financial statements and budgets.
3. Build and validate reusable KPI queries against the certification figures.
4. Build a Power BI reporting model and publish a portfolio case study with business insights and limitations.

The SQL analysis and dashboard outcomes are future work, not completed claims.
