-- Phase 7 Part 6 | Read-only structural validation
SELECT current_database(),current_user,current_setting('TimeZone'),version();
SELECT schema_name FROM information_schema.schemata WHERE schema_name IN ('core','staging','analytics') ORDER BY 1;
SELECT table_name FROM information_schema.tables WHERE table_schema='core' AND table_type='BASE TABLE' ORDER BY 1;
SELECT * FROM information_schema.columns WHERE table_schema='core' ORDER BY table_name,ordinal_position;
SELECT conrelid::regclass AS table_name,conname,contype,pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='core'::regnamespace ORDER BY 1,2;
SELECT contype,count(*) FROM pg_constraint WHERE connamespace='core'::regnamespace GROUP BY 1 ORDER BY 1;
SELECT * FROM pg_indexes WHERE schemaname='core' ORDER BY tablename,indexname;
SELECT table_name,column_name,generation_expression FROM information_schema.columns WHERE table_schema='core' AND is_generated='ALWAYS' ORDER BY 1,2;
SELECT table_name,column_name,identity_generation FROM information_schema.columns WHERE table_schema='core' AND is_identity='YES' ORDER BY 1,2;
SELECT t.table_name FROM information_schema.tables t WHERE t.table_schema='core' AND t.table_type='BASE TABLE' AND NOT EXISTS (SELECT 1 FROM information_schema.table_constraints c WHERE c.table_schema=t.table_schema AND c.table_name=t.table_name AND c.constraint_type='PRIMARY KEY');
-- Expected: no missing tables
WITH expected(table_name) AS (VALUES
    ('currencies'),
    ('exchange_rates'),
    ('tax_rates'),
    ('fiscal_periods'),
    ('payment_methods'),
    ('branches'),
    ('departments'),
    ('employees'),
    ('customers'),
    ('suppliers'),
    ('product_categories'),
    ('products'),
    ('warehouses'),
    ('sales_orders'),
    ('sales_order_items'),
    ('purchase_orders'),
    ('purchase_order_items'),
    ('inventory_balances'),
    ('inventory_movements'),
    ('customer_invoices'),
    ('customer_invoice_items'),
    ('customer_payments'),
    ('customer_payment_allocations'),
    ('customer_credit_notes'),
    ('customer_credit_note_items'),
    ('customer_credit_note_allocations'),
    ('customer_refunds'),
    ('supplier_invoices'),
    ('supplier_invoice_items'),
    ('supplier_payments'),
    ('supplier_payment_allocations'),
    ('supplier_credit_notes'),
    ('supplier_credit_note_items'),
    ('supplier_credit_note_allocations'),
    ('supplier_refunds'),
    ('expense_categories'),
    ('expenses'),
    ('bank_accounts'),
    ('bank_transactions'),
    ('bank_transfers'),
    ('bank_reconciliations'),
    ('bank_reconciliation_items'),
    ('accounts'),
    ('journal_entries'),
    ('journal_entry_lines'),
    ('budget_versions'),
    ('budgets'),
    ('fixed_asset_categories'),
    ('fixed_assets'),
    ('fixed_asset_transactions'),
    ('loans'),
    ('loan_repayment_schedules'),
    ('loan_transactions')) SELECT table_name FROM expected EXCEPT SELECT table_name::text FROM information_schema.tables WHERE table_schema='core' AND table_type='BASE TABLE';
-- Consolidated structural checks
WITH validation(test_order,validation_test,actual_count,expected_count) AS (
SELECT 1,'Core tables',count(*),53 FROM information_schema.tables WHERE table_schema='core' AND table_type='BASE TABLE'
UNION ALL SELECT 2,'Primary keys',count(*),53 FROM pg_constraint WHERE connamespace='core'::regnamespace AND contype='p'
UNION ALL SELECT 3,'Identity columns',count(*),52 FROM information_schema.columns WHERE table_schema='core' AND is_identity='YES'
UNION ALL SELECT 4,'Generated columns',count(*),54 FROM information_schema.columns WHERE table_schema='core' AND is_generated='ALWAYS'
UNION ALL SELECT 5,'Exclusion constraints',count(*),2 FROM pg_constraint WHERE connamespace='core'::regnamespace AND contype='x'
UNION ALL SELECT 6,'Foreign keys',count(*),308 FROM pg_constraint WHERE connamespace='core'::regnamespace AND contype='f'
) SELECT validation_test,actual_count,expected_count,CASE WHEN actual_count=expected_count THEN 'PASS' ELSE 'FAIL' END AS validation_status FROM validation ORDER BY test_order;
