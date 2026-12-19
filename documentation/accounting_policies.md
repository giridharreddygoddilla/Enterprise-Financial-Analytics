# Accounting policies

## Current status: certified learning dataset

The original design below is retained as historical context. The final learning dataset models a fictional UK entity, 2021–2025, with GBP functional currency and accrual accounting. The final implementation and evidence supersede earlier pending or proposed statements. See [Stage 138 certification](../reports/phase09l9f_learning_dataset_certification.json) and [Stage 137 reconciliation](../reports/phase09l9e_learning_database_reconciliation.json). This is not statutory, tax or audit certification.

### Reporting and general ledger

- Use posted journals and their accounting/entry dates and fiscal periods, not runtime creation or posting timestamps, for financial period analysis. Use GBP ledger amounts; do not add native amounts across currencies.
- Monetary GBP values use exact decimal arithmetic with two-decimal monetary rounding. Aggregate debit minus credit for debit-nature balances and credit minus debit for credit-nature balances.
- Net revenue uses 4100, 4200 and 4400 on a credit-positive basis (4400 is contra-revenue). Cost of sales uses 5100 and 5300 on a debit-positive basis. Operating expenses use 6100, 6200, 6300, 6400, 6500, 6600. Gross profit = net revenue less cost of sales; EBITDA = gross profit less these operating expenses.
- Depreciation is 6800, interest expense 7200, and net FX gain/(loss) is the credit-positive net of 7300 and 7400. EBIT = EBITDA less depreciation; profit before tax = EBIT less interest expense plus net FX gain/(loss).
- Balance sheet values are cumulative as of the reporting cutoff, with cumulative profit included in equity under the simulated closing presentation. Do not sum monthly balance sheet balances. Trial balance and financial statements reconcile to the certified reference values.

### Subledgers, inventory and cash

- AR control 1200 is debit-positive; unapplied customer amounts are tracked separately in 2400 (credit-positive). AP control 2100 is credit-positive; unapplied supplier amounts are tracked separately in 1510 (debit-positive). Avoid double counting payments, allocations, credit notes and refunds.
- Procurement uses goods received not invoiced (2500), inventory (1300), payable and recoverable VAT controls. Inventory uses moving weighted average carrying values, chronological movements and no negative stock.
- Fixed assets and loan events are linked to GL postings; depreciation and interest are distinct from acquisition cost and principal.
- Bank matching is based on native transaction amounts and reconciliation controls, with GBP carrying-value effects separately tracked. Dedicated bank accounts support cash reporting. Transfers between bank accounts are excluded from net external cash flows.
- Closing cash = opening cash + operating, investing and financing cash flows + exchange effect on cash. The certified scenario includes interest cash flows in financing; this is a project reporting policy, not a universal accounting requirement.

### Foreign currency

- Use the latest available ECB spot observation on or before the event date for transaction FX, with GBP rate 1 and null FX reference. Monthly average rates are for reporting; monthly closing rates support remeasurement.
- Foreign currency settlement releases the appropriate outstanding GBP carrying value and recognises realised gain or loss. Monthly revaluation and reversal entries account for unrealised effects. Separate native amounts from GBP carrying amounts; multiplying every open native amount by the original invoice rate is not a complete carrying-value calculation.
- Final reconciliation checks monthly aggregate party and bank controls against approved evidence; it is not a second independent document-level replay.

### Budgets and fiscal periods

- The dataset contains annual original, revised and forecast planning versions (15 total) and 22,320 budget rows. Select a single version for a comparison, rather than summing versions. All versions remain DRAFT; approval of synthetic planning assumptions was not approval of the SQL budget workflow.
- Match financial year, period, account, branch and department grain. A null department at branch level is a residual allocation, not an additive subtotal.
- For certified budget comparisons the actual sign is credit minus debit for 4100, 4200 and 5300, debit minus credit for other included accounts. This differs from the cost-of-sales display convention for 5300. FX accounts are excluded from the budgeted account set.
- Use actual-to-date cutoffs and the appropriate plan version; do not use future actuals as planning inputs. Fiscal periods remain open under the learning policy. The logical dataset freeze is not a database permission change.

---

## Historical baseline design

Single fictional UK entity, GBP functional currency, accrual basis. Amounts use Decimal and two-place GBP rounding. These are simulation policies, not statutory reporting certification.

| Event | Debit | Credit |
|---|---|---|
| Capital funding | Dedicated bank account | 3100 |
| Opening stock contributed as capital | 1300 | 3100 |
| Goods receipt | 1300 | 2500 |
| Supplier invoice matched to receipt | 2500, 1400 (recoverable VAT), 5300 if adverse variance | 2100; 5300 if favourable variance |
| Sales invoice | 1200 | 4100 or 4200, 2200 (VAT), 4500 if shipping |
| Fulfilment | 5100 | 1300 |
| Customer receipt before allocation | Dedicated bank | 2400 |
| Customer receipt allocation | 2400 | 1200 |
| Supplier payment before allocation | 1510 | Dedicated bank |
| Supplier payment allocation | 2100 | 1510 |
| Customer credit note | 4400, 2200 where applicable | 1200 |
| Physical customer return | 1300 | 5100 at original carrying cost |
| Depreciation | 6800 | 1700 |
| Loan drawdown | Dedicated bank | 2700 or 2600 |
| Interest accrual | 7200 | 2800 |
| Principal repayment | 2600 or 2700 | Dedicated bank |
| Interest settlement | 2800 | Dedicated bank |
| Bank transfer | Destination bank | Source bank |

Rules are design templates, not implemented event handlers. Credit notes, allocations and refunds require explicit unapplied balance handling; no duplicate recognition. Match invoice revenue recognition to fulfilment in baseline; defer unmatched cases until policy implemented. Inventory moving weighted average, no negative stock; use exact ledger carrying amounts. Opening stock must not also be posted as procurement. Bank opening balances must not be counted twice as bank movements. Use dedicated bank GL accounts 1100-NNNN. Foreign currency settlement requires carrying-value release and realised FX gain/loss (7300/7400); revaluation and VAT exceptions remain pending. GBP-only posting primitive is not a complete FX engine. Event keys should be unique stable source type + source ID + event kind; reversal uses separate key and original journal link. No posted journals generated in this stage. Reserved inactive accounts exist solely to preserve configured targets and must be excluded from posting and active account reporting.
