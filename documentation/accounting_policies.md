# Accounting policies — baseline design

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
