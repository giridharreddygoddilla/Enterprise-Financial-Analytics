-- Run entire file on empty development database. Stop on any error.
-- Phase 7 Part 8: read-only final readiness gate. Run on empty development DB.
BEGIN TRANSACTION READ ONLY;
DO $$
DECLARE n boolean; t text;
BEGIN
 IF current_database() <> 'finance_analytics' THEN RAISE EXCEPTION 'Wrong database'; END IF;
 IF current_setting('server_version_num')::integer < 150000 THEN RAISE EXCEPTION 'PostgreSQL 15+ required'; END IF;
 IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION 'READ COMMITTED required'; END IF;
 IF (SELECT count(*) FROM pg_namespace WHERE nspname IN ('core','staging','analytics')) <> 3 THEN RAISE EXCEPTION 'Missing schema'; END IF;
 IF (SELECT count(*) FROM pg_extension WHERE extname IN ('btree_gist','pg_trgm')) <> 2 THEN RAISE EXCEPTION 'Missing extension'; END IF;
 IF (SELECT count(*) FROM information_schema.tables WHERE table_schema='core' AND table_type='BASE TABLE') <> 53 THEN RAISE EXCEPTION 'Wrong core table count'; END IF;
 FOREACH t IN ARRAY ARRAY['currencies','exchange_rates','tax_rates','fiscal_periods','payment_methods','branches','departments','employees','customers','suppliers','product_categories','products','warehouses','sales_orders','sales_order_items','purchase_orders','purchase_order_items','inventory_balances','inventory_movements','customer_invoices','customer_invoice_items','customer_payments','customer_payment_allocations','customer_credit_notes','customer_credit_note_items','customer_credit_note_allocations','customer_refunds','supplier_invoices','supplier_invoice_items','supplier_payments','supplier_payment_allocations','supplier_credit_notes','supplier_credit_note_items','supplier_credit_note_allocations','supplier_refunds','expense_categories','expenses','bank_accounts','bank_transactions','bank_transfers','bank_reconciliations','bank_reconciliation_items','accounts','journal_entries','journal_entry_lines','budget_versions','budgets','fixed_asset_categories','fixed_assets','fixed_asset_transactions','loans','loan_repayment_schedules','loan_transactions'] LOOP
 IF NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema='core' AND table_type='BASE TABLE' AND table_name=t) THEN RAISE EXCEPTION 'Missing table %',t; END IF;
 EXECUTE format('SELECT EXISTS (SELECT 1 FROM core.%I)',t) INTO n;
 IF n THEN RAISE EXCEPTION 'Core table % is not empty; do not run fixture suite',t; END IF;
 END LOOP;
 IF (SELECT count(*) FROM pg_constraint WHERE connamespace='core'::regnamespace AND contype='p') <> 53 THEN RAISE EXCEPTION 'Wrong p constraint count'; END IF;
 IF (SELECT count(*) FROM pg_constraint WHERE connamespace='core'::regnamespace AND contype='x') <> 2 THEN RAISE EXCEPTION 'Wrong x constraint count'; END IF;
 IF (SELECT count(*) FROM pg_constraint WHERE connamespace='core'::regnamespace AND contype='f') <> 308 THEN RAISE EXCEPTION 'Wrong f constraint count'; END IF;
 IF EXISTS (SELECT 1 FROM pg_constraint WHERE connamespace='core'::regnamespace AND NOT convalidated) THEN RAISE EXCEPTION 'Unvalidated constraint'; END IF;
 IF (SELECT count(*) FROM information_schema.columns WHERE table_schema='core' AND is_identity='YES')<>52 OR (SELECT count(*) FROM information_schema.columns WHERE table_schema='core' AND is_generated='ALWAYS')<>54 THEN RAISE EXCEPTION 'Column count mismatch'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_arap_immutable' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_arap_immutable'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_asset_loan_period' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_asset_loan_period'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_asset_post_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_asset_post_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_bank_match_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_bank_match_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_bank_reconciliation_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_bank_reconciliation_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_bank_transaction_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_bank_transaction_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_bank_transfer_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_bank_transfer_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_check_hierarchy_cycles' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_check_hierarchy_cycles'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_customer_credit_note_allocations_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_customer_credit_note_allocations_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_customer_credit_note_line_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_customer_credit_note_line_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_customer_invoice_line_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_customer_invoice_line_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_customer_payment_allocations_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_customer_payment_allocations_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_customer_refund_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_customer_refund_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_guard_journal' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_guard_journal'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_guard_journal_line' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_guard_journal_line'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_inv_check_transfer_pair' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_inv_check_transfer_pair'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_inv_guard_balance' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_inv_guard_balance'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_inv_guard_order_line_quantities' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_inv_guard_order_line_quantities'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_inv_immutable_movement' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_inv_immutable_movement'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_inv_prepare_movement' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_inv_prepare_movement'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_loan_post_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_loan_post_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_supplier_credit_note_allocations_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_supplier_credit_note_allocations_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_supplier_credit_note_line_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_supplier_credit_note_line_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_supplier_invoice_line_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_supplier_invoice_line_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_supplier_payment_allocations_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_supplier_payment_allocations_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_supplier_refund_guard' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_supplier_refund_guard'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='fn_touch_updated_at' AND prokind='f') THEN RAISE EXCEPTION 'Missing routine fn_touch_updated_at'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='sp_adjust_inventory_reservation' AND prokind='p') THEN RAISE EXCEPTION 'Missing routine sp_adjust_inventory_reservation'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='sp_post_bank_transfer' AND prokind='p') THEN RAISE EXCEPTION 'Missing routine sp_post_bank_transfer'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='sp_post_journal' AND prokind='p') THEN RAISE EXCEPTION 'Missing routine sp_post_journal'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='sp_record_inventory_movement' AND prokind='p') THEN RAISE EXCEPTION 'Missing routine sp_record_inventory_movement'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='sp_transfer_inventory' AND prokind='p') THEN RAISE EXCEPTION 'Missing routine sp_transfer_inventory'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_views WHERE schemaname='analytics' AND viewname='vw_asset_carrying_balances') THEN RAISE EXCEPTION 'Missing view vw_asset_carrying_balances'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_views WHERE schemaname='analytics' AND viewname='vw_bank_transaction_matching') THEN RAISE EXCEPTION 'Missing view vw_bank_transaction_matching'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_views WHERE schemaname='analytics' AND viewname='vw_inventory_reconciliation') THEN RAISE EXCEPTION 'Missing view vw_inventory_reconciliation'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_views WHERE schemaname='analytics' AND viewname='vw_loan_outstanding_balances') THEN RAISE EXCEPTION 'Missing view vw_loan_outstanding_balances'; END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_views WHERE schemaname='analytics' AND viewname='vw_posted_journal_integrity') THEN RAISE EXCEPTION 'Missing view vw_posted_journal_integrity'; END IF;
 IF EXISTS (SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid WHERE c.relnamespace='core'::regnamespace AND t.tgenabled NOT IN ('O','A')) THEN RAISE EXCEPTION 'Disabled or replica-only trigger'; END IF;
 RAISE NOTICE 'PASS: Final database readiness gate';
END $$;
COMMIT;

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


-- Local tests only: FK checks deferred and every transaction rolled back.
-- Run on empty development database, never commit test fixtures.

-- TEST 01: Invalid currency rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

BEGIN

    INSERT INTO core.currencies
    (
        currency_code,
        currency_name
    )
    VALUES
    (
        'gbp',
        'Invalid currency'
    );

    RAISE EXCEPTION
        'FAIL: Invalid currency was accepted';

EXCEPTION
    WHEN check_violation THEN

        RAISE NOTICE
            'PASS: Invalid currency rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 02: Negative exchange rate rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

BEGIN

    INSERT INTO core.exchange_rates
    (
        base_currency_code,
        quote_currency_code,
        effective_date,
        rate_type,
        exchange_rate
    )
    VALUES
    (
        'USD',
        'GBP',
        '2025-01-01',
        'SPOT',
        -0.79
    );

    RAISE EXCEPTION
        'FAIL: Negative exchange rate accepted';

EXCEPTION
    WHEN check_violation THEN

        RAISE NOTICE
            'PASS: Negative exchange rate rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 03: Overlapping fiscal period rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

INSERT INTO core.fiscal_periods
(
    fiscal_year,
    period_number,
    period_name,
    start_date,
    end_date
)
VALUES
(
    2025,
    1,
    'January 2025',
    '2025-01-01',
    '2025-01-31'
);

BEGIN

    INSERT INTO core.fiscal_periods
    (
        fiscal_year,
        period_number,
        period_name,
        start_date,
        end_date
    )
    VALUES
    (
        2025,
        2,
        'Invalid February 2025',
        '2025-01-20',
        '2025-02-28'
    );

    RAISE EXCEPTION
        'FAIL: Overlapping fiscal periods accepted';

EXCEPTION
    WHEN exclusion_violation THEN

        RAISE NOTICE
            'PASS: Overlapping fiscal period rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 04: Negative credit limit rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

BEGIN

    INSERT INTO core.customers
    (
        customer_code,
        customer_type,
        customer_name,
        registration_date,
        credit_limit,
        data_origin
    )
    VALUES
    (
        'TEST-CUST-001',
        'WHOLESALE',
        'Constraint Test Customer',
        '2025-01-01',
        -5000,
        'SYNTHETIC'
    );

    RAISE EXCEPTION
        'FAIL: Negative credit limit accepted';

EXCEPTION
    WHEN check_violation THEN

        RAISE NOTICE
            'PASS: Negative credit limit rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 05: Duplicate category code rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

INSERT INTO core.product_categories
(
    category_code,
    category_name
)
VALUES
(
    'TEST-CAT-001',
    'Test Category'
);

BEGIN

    INSERT INTO core.product_categories
    (
        category_code,
        category_name
    )
    VALUES
    (
        'TEST-CAT-001',
        'Duplicate Test Category'
    );

    RAISE EXCEPTION
        'FAIL: Duplicate category code accepted';

EXCEPTION
    WHEN unique_violation THEN

        RAISE NOTICE
            'PASS: Duplicate category code rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 06: Excessive sales discount rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.sales_orders
    (
        order_number,
        customer_id,
        branch_id,
        order_date,
        order_type,
        sales_channel,
        subtotal_amount,
        discount_amount,
        data_origin
    )
    VALUES
    (
        'TEST-SO-006',
        1,
        1,
        '2025-01-01 10:00:00+00',
        'RETAIL',
        'ONLINE',
        100,
        150,
        'SYNTHETIC'
    );

    RAISE EXCEPTION
        'FAIL: Excessive sales discount accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint <>
            'chk_sales_orders_discount'
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Excessive sales discount rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 07: Sales over-fulfilment rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.sales_order_items
    (
        sales_order_id,
        line_number,
        product_id,
        warehouse_id,
        quantity_ordered,
        quantity_fulfilled,
        unit_price,
        line_status
    )
    VALUES
    (
        1,
        1,
        1,
        1,
        10,
        15,
        100,
        'PARTIALLY_FULFILLED'
    );

    RAISE EXCEPTION
        'FAIL: Sales over-fulfilment accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        -- Both constraints correctly reject this condition.

        IF v_constraint NOT IN
        (
            'chk_sales_order_items_quantity_limit',
            'chk_sales_order_items_status'
        )
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Sales over-fulfilment rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 08: Sales generated columns calculated correctly
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_gross NUMERIC;
    v_net NUMERIC;
    v_total NUMERIC;

BEGIN

    INSERT INTO core.sales_order_items
    (
        sales_order_id,
        line_number,
        product_id,
        quantity_ordered,
        unit_price,
        discount_amount,
        tax_rate_id,
        tax_rate_applied,
        tax_amount
    )
    VALUES
    (
        1,
        1,
        1,
        10,
        100,
        50,
        1,
        20,
        190
    )

    RETURNING
        gross_amount,
        net_amount,
        line_total

    INTO
        v_gross,
        v_net,
        v_total;


    IF v_gross = 1000
       AND v_net = 950
       AND v_total = 1140
    THEN

        RAISE NOTICE
            'PASS: Sales generated columns calculated correctly';

    ELSE

        RAISE EXCEPTION
            'FAIL: Incorrect sales generated column values';

    END IF;

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 09: Purchase order self-approval rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.purchase_orders
    (
        purchase_order_number,
        supplier_id,
        branch_id,
        warehouse_id,
        ordered_by_employee_id,
        approved_by_employee_id,
        order_date,
        approved_at,
        purchase_type,
        purchase_status,
        data_origin
    )
    VALUES
    (
        'TEST-PO-009',
        1,
        1,
        1,
        10,
        10,
        '2025-01-01 10:00:00+00',
        '2025-01-01 11:00:00+00',
        'INVENTORY',
        'APPROVED',
        'SYNTHETIC'
    );

    RAISE EXCEPTION
        'FAIL: Purchase order self-approval accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint <>
            'chk_purchase_orders_independent_approval'
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Purchase order self-approval rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 10: Procurement over-receipt rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.purchase_order_items
    (
        purchase_order_id,
        line_number,
        product_id,
        item_type,
        quantity_ordered,
        quantity_received,
        unit_cost,
        line_status
    )
    VALUES
    (
        1,
        1,
        1,
        'INVENTORY',
        100,
        120,
        10,
        'PARTIALLY_RECEIVED'
    );

    RAISE EXCEPTION
        'FAIL: Procurement over-receipt accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint NOT IN
        (
            'chk_purchase_order_items_quantity_limit',
            'chk_purchase_order_items_status'
        )
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Procurement over-receipt rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 11: Negative inventory rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.inventory_balances
    (
        product_id,
        warehouse_id,
        quantity_on_hand,
        quantity_reserved
    )
    VALUES
    (
        1,
        1,
        -10,
        0
    );

    RAISE EXCEPTION
        'FAIL: Negative inventory accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint NOT IN
        (
            'chk_inventory_balances_on_hand',
            'chk_inventory_balances_reservation_limit'
        )
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Negative inventory rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 12: Excessive inventory reservation rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.inventory_balances
    (
        product_id,
        warehouse_id,
        quantity_on_hand,
        quantity_reserved,
        average_unit_cost_gbp,
        inventory_value_gbp
    )
    VALUES
    (
        1,
        1,
        100,
        150,
        10,
        1000
    );

    RAISE EXCEPTION
        'FAIL: Excessive inventory reservation accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint <>
            'chk_inventory_balances_reservation_limit'
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Excessive inventory reservation rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 13: Invalid inventory movement direction rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.inventory_movements
    (
        movement_reference,
        product_id,
        warehouse_id,
        movement_type,
        movement_date,
        quantity_change,
        unit_cost_gbp,
        total_cost_gbp,
        quantity_before,
        average_cost_before_gbp,
        average_cost_after_gbp,
        sales_order_item_id,
        data_origin
    )
    VALUES
    (
        'TEST-MOV-013',
        1,
        1,
        'SALES_ISSUE',
        '2025-01-01 10:00:00+00',
        10,
        10,
        100,
        100,
        10,
        10,
        1,
        'SYNTHETIC'
    );

    RAISE EXCEPTION
        'FAIL: Positive sales issue accepted';

EXCEPTION
    WHEN check_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint <>
            'chk_inventory_movements_direction'
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Invalid inventory movement direction rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 14: Duplicate product-warehouse balance rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

INSERT INTO core.inventory_balances
(
    product_id,
    warehouse_id,
    quantity_on_hand
)
VALUES
(
    1,
    1,
    100
);


DECLARE
    v_constraint TEXT;

BEGIN

    INSERT INTO core.inventory_balances
    (
        product_id,
        warehouse_id,
        quantity_on_hand
    )
    VALUES
    (
        1,
        1,
        200
    );

    RAISE EXCEPTION
        'FAIL: Duplicate inventory balance accepted';

EXCEPTION
    WHEN unique_violation THEN

        GET STACKED DIAGNOSTICS
            v_constraint = CONSTRAINT_NAME;

        IF v_constraint <>
            'uq_inventory_balances_product_warehouse'
        THEN
            RAISE;
        END IF;

        RAISE NOTICE
            'PASS: Duplicate product-warehouse balance rejected';

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 15: Available inventory calculated correctly
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;

DECLARE
    v_available NUMERIC;

BEGIN

    INSERT INTO core.inventory_balances
    (
        product_id,
        warehouse_id,
        quantity_on_hand,
        quantity_reserved,
        average_unit_cost_gbp,
        inventory_value_gbp
    )
    VALUES
    (
        1,
        1,
        100,
        30,
        10,
        1000
    )

    RETURNING quantity_available

    INTO v_available;


    IF v_available = 70
    THEN

        RAISE NOTICE
            'PASS: Available inventory calculated correctly';

    ELSE

        RAISE EXCEPTION
            'FAIL: Incorrect available inventory calculation';

    END IF;

END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 16: customer invoice invalid due date rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.customer_invoices (invoice_number,customer_id,branch_id,invoice_date,due_date,data_origin) VALUES ('TEST-16',1,1,'2025-02-01','2025-01-01','SYNTHETIC');
    RAISE EXCEPTION 'FAIL: customer invoice invalid due date rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_customer_invoices_dates' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: customer invoice invalid due date rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 17: customer negative payment rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.customer_payments (payment_reference,customer_id,branch_id,payment_date,payment_method_id,amount,data_origin) VALUES ('TEST-17',1,1,'2025-01-01',1,-10,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: customer negative payment rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_customer_payments_amount' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: customer negative payment rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 18: customer invalid allocation amount rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.customer_payment_allocations (allocation_reference,customer_payment_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount) VALUES ('TEST-18',1,1,1,'GBP','2025-01-01',0);
    RAISE EXCEPTION 'FAIL: customer invalid allocation amount rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_customer_payment_allocations_amount' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: customer invalid allocation amount rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 19: customer reversal without original rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.customer_credit_note_allocations (allocation_reference,customer_credit_note_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount,allocation_type) VALUES ('TEST-19',1,1,1,'GBP','2025-01-01',10,'REVERSAL');
    RAISE EXCEPTION 'FAIL: customer reversal without original rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_customer_credit_note_allocations_reversal' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: customer reversal without original rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 20: customer refund without source rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.customer_refunds (refund_reference,customer_id,branch_id,refund_date,refund_reason,payment_method_id,amount,data_origin) VALUES ('TEST-20',1,1,'2025-01-01','Test',1,10,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: customer refund without source rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_customer_refunds_source_choice' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: customer refund without source rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 21: customer invoice generated total correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.customer_invoices (invoice_number,customer_id,branch_id,invoice_date,due_date,subtotal_amount,tax_amount,data_origin) VALUES ('TEST-21',1,1,'2025-01-01','2025-01-31',100,20,'SYNTHETIC') RETURNING total_amount INTO v_amount;
    IF v_amount IS DISTINCT FROM 120::NUMERIC THEN RAISE EXCEPTION 'FAIL: incorrect invoice total'; END IF;
    RAISE NOTICE 'PASS: customer invoice generated total correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 22: supplier invoice invalid due date rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.supplier_invoices (invoice_number,supplier_id,branch_id,invoice_date,due_date,data_origin) VALUES ('TEST-22',1,1,'2025-02-01','2025-01-01','SYNTHETIC');
    RAISE EXCEPTION 'FAIL: supplier invoice invalid due date rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_supplier_invoices_dates' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: supplier invoice invalid due date rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 23: supplier negative payment rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.supplier_payments (payment_reference,supplier_id,branch_id,payment_date,payment_method_id,amount,data_origin) VALUES ('TEST-23',1,1,'2025-01-01',1,-10,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: supplier negative payment rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_supplier_payments_amount' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: supplier negative payment rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 24: supplier invalid allocation amount rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.supplier_payment_allocations (allocation_reference,supplier_payment_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount) VALUES ('TEST-24',1,1,1,'GBP','2025-01-01',0);
    RAISE EXCEPTION 'FAIL: supplier invalid allocation amount rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_supplier_payment_allocations_amount' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: supplier invalid allocation amount rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 25: supplier reversal without original rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.supplier_credit_note_allocations (allocation_reference,supplier_credit_note_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount,allocation_type) VALUES ('TEST-25',1,1,1,'GBP','2025-01-01',10,'REVERSAL');
    RAISE EXCEPTION 'FAIL: supplier reversal without original rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_supplier_credit_note_allocations_reversal' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: supplier reversal without original rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 26: supplier refund without source rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.supplier_refunds (refund_reference,supplier_id,branch_id,refund_date,refund_reason,payment_method_id,amount,data_origin) VALUES ('TEST-26',1,1,'2025-01-01','Test',1,10,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: supplier refund without source rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint IS DISTINCT FROM 'chk_supplier_refunds_source_choice' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: supplier refund without source rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 27: supplier invoice generated total correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE
    v_constraint TEXT;
    v_amount NUMERIC;
BEGIN
    INSERT INTO core.supplier_invoices (invoice_number,supplier_id,branch_id,invoice_date,due_date,subtotal_amount,tax_amount,data_origin) VALUES ('TEST-27',1,1,'2025-01-01','2025-01-31',100,20,'SYNTHETIC') RETURNING total_amount INTO v_amount;
    IF v_amount IS DISTINCT FROM 120::NUMERIC THEN RAISE EXCEPTION 'FAIL: incorrect invoice total'; END IF;
    RAISE NOTICE 'PASS: supplier invoice generated total correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 28: Excessive recoverable VAT rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.expenses (expense_reference,expense_category_id,account_id,branch_id,expense_date,expense_description,net_amount,tax_amount,recoverable_tax_amount,data_origin)
    VALUES ('TEST-E28',1,1,1,'2025-01-01','Test',100,20,30,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Excessive recoverable VAT rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_expenses_recoverable_tax' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Excessive recoverable VAT rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 29: Zero bank transaction rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.bank_transactions (bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin)
    VALUES (1,'TEST-B29','2025-01-01','DEPOSIT',0,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Zero bank transaction rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_bank_transactions_amount' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Zero bank transaction rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 30: Self transfer rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.bank_transfers (transfer_reference,from_bank_account_id,to_bank_account_id,transfer_date,from_currency_code,to_currency_code,amount_sent,amount_received,transfer_exchange_rate,sent_value_gbp,received_value_gbp,requested_by_employee_id)
    VALUES ('TEST-T30',1,1,'2025-01-01','GBP','GBP',100,100,1,100,100,1);
    RAISE EXCEPTION 'FAIL: Self transfer rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_bank_transfers_distinct_accounts' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Self transfer rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 31: Unbalanced reconciliation rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.bank_reconciliations (reconciliation_reference,bank_account_id,fiscal_period_id,statement_start_date,statement_end_date,statement_opening_balance,statement_closing_balance,ledger_closing_balance,reconciliation_status,prepared_by_employee_id,reviewed_by_employee_id,reviewed_at,closed_at)
    VALUES ('TEST-R31',1,1,'2025-01-01','2025-01-31',0,100,90,'CLOSED',1,2,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP);
    RAISE EXCEPTION 'FAIL: Unbalanced reconciliation rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_bank_reconciliations_balanced' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Unbalanced reconciliation rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 32: Missing reconciliation source rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.bank_reconciliation_items (bank_reconciliation_id,item_type)
    VALUES (1,'BANK_ONLY');
    RAISE EXCEPTION 'FAIL: Missing reconciliation source rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_bank_reconciliation_items_source' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Missing reconciliation source rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 33: Incomplete journal posting rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.journal_entries (journal_reference,fiscal_period_id,entry_date,journal_type,journal_status,posting_event_key,description,prepared_by_employee_id,approved_by_employee_id,approved_at)
    VALUES ('TEST-J33',1,'2025-01-01','MANUAL','POSTED','TEST-J33','Test',1,2,CURRENT_TIMESTAMP);
    RAISE EXCEPTION 'FAIL: Incomplete journal posting rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_journal_entries_posting' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Incomplete journal posting rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 34: Dual debit and credit rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.journal_entry_lines (journal_entry_id,line_number,account_id,debit_amount,credit_amount,debit_amount_gbp,credit_amount_gbp)
    VALUES (1,1,1,100,100,100,100);
    RAISE EXCEPTION 'FAIL: Dual debit and credit rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_journal_entry_lines_side' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Dual debit and credit rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 35: Expense generated amounts correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE g NUMERIC; b NUMERIC; c NUMERIC;
BEGIN
    INSERT INTO core.expenses (expense_reference,expense_category_id,account_id,branch_id,expense_date,expense_description,net_amount,tax_amount,recoverable_tax_amount,data_origin)
    VALUES ('TEST-E35',1,1,1,'2025-01-01','Test',100,20,15,'SYNTHETIC')
    RETURNING gross_amount,gross_amount_gbp,recognised_cost INTO g,b,c;
    IF g IS DISTINCT FROM 120 OR b IS DISTINCT FROM 120 OR c IS DISTINCT FROM 105 THEN RAISE EXCEPTION 'FAIL: expense calculation'; END IF;
    RAISE NOTICE 'PASS: Expense generated amounts correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 36: Reconciliation generated amounts correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE a NUMERIC; b NUMERIC; d NUMERIC;
BEGIN
    INSERT INTO core.bank_reconciliations (reconciliation_reference,bank_account_id,fiscal_period_id,statement_start_date,statement_end_date,statement_opening_balance,statement_closing_balance,ledger_closing_balance,deposits_in_transit,outstanding_payments,ledger_adjustments,prepared_by_employee_id)
    VALUES ('TEST-R36',1,1,'2025-01-01','2025-01-31',0,100,105,20,10,5,1)
    RETURNING adjusted_bank_balance,adjusted_ledger_balance,reconciliation_difference INTO a,b,d;
    IF a IS DISTINCT FROM 110 OR b IS DISTINCT FROM 110 OR d IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'FAIL: reconciliation arithmetic'; END IF;
    RAISE NOTICE 'PASS: Reconciliation generated amounts correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 37: Duplicate branch-level budget rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
INSERT INTO core.budgets (budget_version_id,fiscal_period_id,account_id,branch_id,budget_amount_gbp,created_by_employee_id) VALUES (1,1,1,1,100,1);
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.budgets (budget_version_id,fiscal_period_id,account_id,branch_id,budget_amount_gbp,created_by_employee_id) VALUES (1,1,1,1,200,1);
    RAISE EXCEPTION 'FAIL: Duplicate budget grain accepted';
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'uq_budgets_grain' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Duplicate branch-level budget rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 38: Duplicate approved baseline rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
INSERT INTO core.budget_versions (budget_version_code,budget_version_name,fiscal_year,version_number,budget_type,scenario_type,budget_status,is_baseline,prepared_by_employee_id,approved_by_employee_id,approved_at) VALUES ('TEST-B38A','Test',2025,1,'BUDGET','BASE','APPROVED',TRUE,1,2,CURRENT_TIMESTAMP);
DECLARE v_constraint TEXT;
BEGIN
    INSERT INTO core.budget_versions (budget_version_code,budget_version_name,fiscal_year,version_number,budget_type,scenario_type,budget_status,is_baseline,prepared_by_employee_id,approved_by_employee_id,approved_at) VALUES ('TEST-B38B','Test',2025,2,'BUDGET','BASE','APPROVED',TRUE,1,2,CURRENT_TIMESTAMP);
    RAISE EXCEPTION 'FAIL: Duplicate baseline accepted';
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'uq_budget_versions_baseline' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Duplicate approved baseline rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 39: Journal net amount correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE n NUMERIC;
BEGIN
    INSERT INTO core.journal_entry_lines (journal_entry_id,line_number,account_id,credit_amount,credit_amount_gbp) VALUES (1,1,1,100,100) RETURNING net_amount_gbp INTO n;
    IF n IS DISTINCT FROM -100 THEN RAISE EXCEPTION 'FAIL: journal net amount'; END IF;
    RAISE NOTICE 'PASS: Journal net amount correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 40: Invalid asset depreciation policy rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.fixed_asset_categories (category_code,category_name,asset_account_id,disposal_gain_account_id,disposal_loss_account_id,default_depreciation_method) VALUES ('TEST-A40','Test',1,2,3,'STRAIGHT_LINE');
    RAISE EXCEPTION 'FAIL: Invalid asset depreciation policy rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_asset_category_policy' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid asset depreciation policy rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 41: Excessive residual value rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.fixed_assets (asset_code,asset_name,asset_category_id,branch_id,acquisition_date,acquisition_cost,capitalised_cost_gbp,residual_value_gbp,depreciation_method,useful_life_months,data_origin) VALUES ('TEST-A41','Test',1,1,'2025-01-01',100,100,150,'STRAIGHT_LINE',12,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Excessive residual value rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_asset_residual' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Excessive residual value rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 42: Invalid depreciation direction rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.fixed_asset_transactions (transaction_reference,asset_id,fiscal_period_id,transaction_date,transaction_type,branch_id,gross_cost_change_gbp,accumulated_depreciation_change_gbp,data_origin) VALUES ('TEST-A42',1,1,'2025-01-31','DEPRECIATION',1,0,-10,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Invalid depreciation direction rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_asset_depreciation_direction' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid depreciation direction rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 43: Asset carrying value change correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.fixed_asset_transactions (transaction_reference,asset_id,fiscal_period_id,transaction_date,transaction_type,branch_id,gross_cost_change_gbp,accumulated_depreciation_change_gbp,data_origin) VALUES ('TEST-A43',1,1,'2025-01-31','DEPRECIATION',1,0,10,'SYNTHETIC') RETURNING carrying_value_change_gbp INTO v_amount;
    IF v_amount IS DISTINCT FROM -10 THEN RAISE EXCEPTION 'FAIL: Asset carrying value change correct'; END IF;
    RAISE NOTICE 'PASS: Asset carrying value change correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 44: Invalid asset transfer rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.fixed_asset_transactions (transaction_reference,asset_id,fiscal_period_id,transaction_date,transaction_type,branch_id,from_branch_id,to_branch_id,data_origin) VALUES ('TEST-A44',1,1,'2025-01-01','TRANSFER',1,1,1,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Invalid asset transfer rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_asset_transfer' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid asset transfer rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 45: Invalid loan dates rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.loans (loan_reference,loan_name,lender_name,branch_id,bank_account_id,loan_liability_account_id,interest_expense_account_id,interest_payable_account_id,approved_principal,contract_date,drawdown_start_date,first_repayment_date,maturity_date,annual_interest_rate_pct,repayment_method,term_months,data_origin) VALUES ('TEST-L45','Test','Test',1,1,1,2,3,1000,'2025-01-01','2025-01-02','2025-02-01','2025-01-31',5,'EQUAL_PAYMENT',12,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Invalid loan dates rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_loan_dates' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid loan dates rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 46: Invalid schedule principal rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.loan_repayment_schedules (loan_id,version_effective_date,installment_number,due_date,interest_period_start,interest_period_end,opening_principal,applied_interest_rate_pct,scheduled_principal,scheduled_interest,closing_principal) VALUES (1,'2025-01-01',1,'2025-02-01','2025-01-01','2025-02-01',1000,5,100,10,950);
    RAISE EXCEPTION 'FAIL: Invalid schedule principal rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_loan_schedule_principal' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid schedule principal rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 47: Scheduled payment total correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.loan_repayment_schedules (loan_id,version_effective_date,installment_number,due_date,interest_period_start,interest_period_end,opening_principal,applied_interest_rate_pct,scheduled_principal,scheduled_interest,closing_principal) VALUES (1,'2025-01-01',1,'2025-02-01','2025-01-01','2025-02-01',1000,5,100,10,900) RETURNING scheduled_total_payment INTO v_amount;
    IF v_amount IS DISTINCT FROM 110 THEN RAISE EXCEPTION 'FAIL: Scheduled payment total correct'; END IF;
    RAISE NOTICE 'PASS: Scheduled payment total correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 48: Invalid drawdown rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.loan_transactions (transaction_reference,loan_id,fiscal_period_id,transaction_date,transaction_type,bank_account_id,principal_change,cash_amount,data_origin) VALUES ('TEST-L48',1,1,'2025-01-01','DRAWDOWN',1,100,90,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Invalid drawdown rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_loan_drawdown' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid drawdown rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 49: Invalid principal repayment rejected
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.loan_transactions (transaction_reference,loan_id,fiscal_period_id,transaction_date,transaction_type,bank_account_id,principal_change,cash_amount,data_origin) VALUES ('TEST-L49',1,1,'2025-01-01','PRINCIPAL_REPAYMENT',1,100,100,'SYNTHETIC');
    RAISE EXCEPTION 'FAIL: Invalid principal repayment rejected';
EXCEPTION WHEN check_violation THEN
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint <> 'chk_loan_repayment' THEN RAISE; END IF;
    RAISE NOTICE 'PASS: Invalid principal repayment rejected';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- TEST 50: Loan GBP cash conversion correct
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
DECLARE v_constraint TEXT; v_amount NUMERIC;
BEGIN
    INSERT INTO core.loan_transactions (transaction_reference,loan_id,fiscal_period_id,transaction_date,transaction_type,bank_account_id,principal_change,cash_amount,currency_code,exchange_rate_id,exchange_rate_to_gbp,data_origin) VALUES ('TEST-L50',1,1,'2025-01-01','DRAWDOWN',1,100,100,'USD',1,0.8,'SYNTHETIC') RETURNING cash_amount_gbp INTO v_amount;
    IF v_amount IS DISTINCT FROM 80 THEN RAISE EXCEPTION 'FAIL: Loan GBP cash conversion correct'; END IF;
    RAISE NOTICE 'PASS: Loan GBP cash conversion correct';
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;



-- Part 6: FK checks must remain immediate. Run on empty development database.
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL IMMEDIATE;
DECLARE missing integer; BEGIN
SELECT count(*) INTO missing FROM (VALUES ('exchange_rates','fk_p6_001_exchange_rates'),
('exchange_rates','fk_p6_002_exchange_rates'),
('fiscal_periods','fk_p6_003_fiscal_periods'),
('branches','fk_p6_004_branches'),
('departments','fk_p6_005_departments'),
('departments','fk_p6_006_departments'),
('departments','fk_p6_007_departments'),
('employees','fk_p6_008_employees'),
('employees','fk_p6_009_employees'),
('employees','fk_p6_010_employees'),
('employees','fk_p6_011_employees'),
('customers','fk_p6_012_customers'),
('customers','fk_p6_013_customers'),
('customers','fk_p6_014_customers'),
('customers','fk_p6_015_customers'),
('suppliers','fk_p6_016_suppliers'),
('product_categories','fk_p6_017_product_categories'),
('product_categories','fk_p6_018_product_categories'),
('products','fk_p6_019_products'),
('products','fk_p6_020_products'),
('products','fk_p6_021_products'),
('products','fk_p6_022_products'),
('warehouses','fk_p6_023_warehouses'),
('warehouses','fk_p6_024_warehouses'),
('sales_orders','fk_p6_025_sales_orders'),
('sales_orders','fk_p6_026_sales_orders'),
('sales_orders','fk_p6_027_sales_orders'),
('sales_orders','fk_p6_028_sales_orders'),
('sales_orders','fk_p6_029_sales_orders'),
('sales_order_items','fk_p6_030_sales_order_items'),
('sales_order_items','fk_p6_031_sales_order_items'),
('sales_order_items','fk_p6_032_sales_order_items'),
('sales_order_items','fk_p6_033_sales_order_items'),
('purchase_orders','fk_p6_034_purchase_orders'),
('purchase_orders','fk_p6_035_purchase_orders'),
('purchase_orders','fk_p6_036_purchase_orders'),
('purchase_orders','fk_p6_037_purchase_orders'),
('purchase_orders','fk_p6_038_purchase_orders'),
('purchase_orders','fk_p6_039_purchase_orders'),
('purchase_orders','fk_p6_040_purchase_orders'),
('purchase_order_items','fk_p6_041_purchase_order_items'),
('purchase_order_items','fk_p6_042_purchase_order_items'),
('purchase_order_items','fk_p6_043_purchase_order_items'),
('inventory_balances','fk_p6_044_inventory_balances'),
('inventory_balances','fk_p6_045_inventory_balances'),
('inventory_movements','fk_p6_046_inventory_movements'),
('inventory_movements','fk_p6_047_inventory_movements'),
('inventory_movements','fk_p6_048_inventory_movements'),
('inventory_movements','fk_p6_049_inventory_movements'),
('inventory_movements','fk_p6_050_inventory_movements'),
('inventory_movements','fk_p6_051_inventory_movements'),
('inventory_movements','fk_p6_052_inventory_movements'),
('customer_invoices','fk_p6_053_customer_invoices'),
('customer_invoices','fk_p6_054_customer_invoices'),
('customer_invoices','fk_p6_055_customer_invoices'),
('customer_invoices','fk_p6_056_customer_invoices'),
('customer_invoices','fk_p6_057_customer_invoices'),
('customer_invoice_items','fk_p6_058_customer_invoice_items'),
('customer_invoice_items','fk_p6_059_customer_invoice_items'),
('customer_invoice_items','fk_p6_060_customer_invoice_items'),
('customer_invoice_items','fk_p6_061_customer_invoice_items'),
('customer_payments','fk_p6_062_customer_payments'),
('customer_payments','fk_p6_063_customer_payments'),
('customer_payments','fk_p6_064_customer_payments'),
('customer_payments','fk_p6_065_customer_payments'),
('customer_payments','fk_p6_066_customer_payments'),
('customer_payments','fk_p6_067_customer_payments'),
('customer_payment_allocations','fk_p6_068_customer_payment_allocations'),
('customer_payment_allocations','fk_p6_069_customer_payment_allocations'),
('customer_payment_allocations','fk_p6_070_customer_payment_allocations'),
('customer_payment_allocations','fk_p6_071_customer_payment_allocations'),
('customer_payment_allocations','fk_p6_072_customer_payment_allocations'),
('customer_payment_allocations','fk_p6_073_customer_payment_allocations'),
('customer_credit_notes','fk_p6_074_customer_credit_notes'),
('customer_credit_notes','fk_p6_075_customer_credit_notes'),
('customer_credit_notes','fk_p6_076_customer_credit_notes'),
('customer_credit_notes','fk_p6_077_customer_credit_notes'),
('customer_credit_notes','fk_p6_078_customer_credit_notes'),
('customer_credit_note_items','fk_p6_079_customer_credit_note_items'),
('customer_credit_note_items','fk_p6_080_customer_credit_note_items'),
('customer_credit_note_items','fk_p6_081_customer_credit_note_items'),
('customer_credit_note_items','fk_p6_082_customer_credit_note_items'),
('customer_credit_note_items','fk_p6_083_customer_credit_note_items'),
('customer_credit_note_allocations','fk_p6_084_customer_credit_note_allocations'),
('customer_credit_note_allocations','fk_p6_085_customer_credit_note_allocations'),
('customer_credit_note_allocations','fk_p6_086_customer_credit_note_allocations'),
('customer_credit_note_allocations','fk_p6_087_customer_credit_note_allocations'),
('customer_credit_note_allocations','fk_p6_088_customer_credit_note_allocations'),
('customer_credit_note_allocations','fk_p6_089_customer_credit_note_allocations'),
('customer_refunds','fk_p6_090_customer_refunds'),
('customer_refunds','fk_p6_091_customer_refunds'),
('customer_refunds','fk_p6_092_customer_refunds'),
('customer_refunds','fk_p6_093_customer_refunds'),
('customer_refunds','fk_p6_094_customer_refunds'),
('customer_refunds','fk_p6_095_customer_refunds'),
('customer_refunds','fk_p6_096_customer_refunds'),
('customer_refunds','fk_p6_097_customer_refunds'),
('supplier_invoices','fk_p6_098_supplier_invoices'),
('supplier_invoices','fk_p6_099_supplier_invoices'),
('supplier_invoices','fk_p6_100_supplier_invoices'),
('supplier_invoices','fk_p6_101_supplier_invoices'),
('supplier_invoices','fk_p6_102_supplier_invoices'),
('supplier_invoice_items','fk_p6_103_supplier_invoice_items'),
('supplier_invoice_items','fk_p6_104_supplier_invoice_items'),
('supplier_invoice_items','fk_p6_105_supplier_invoice_items'),
('supplier_invoice_items','fk_p6_106_supplier_invoice_items'),
('supplier_invoice_items','fk_p6_107_supplier_invoice_items'),
('supplier_payments','fk_p6_108_supplier_payments'),
('supplier_payments','fk_p6_109_supplier_payments'),
('supplier_payments','fk_p6_110_supplier_payments'),
('supplier_payments','fk_p6_111_supplier_payments'),
('supplier_payments','fk_p6_112_supplier_payments'),
('supplier_payments','fk_p6_113_supplier_payments'),
('supplier_payment_allocations','fk_p6_114_supplier_payment_allocations'),
('supplier_payment_allocations','fk_p6_115_supplier_payment_allocations'),
('supplier_payment_allocations','fk_p6_116_supplier_payment_allocations'),
('supplier_payment_allocations','fk_p6_117_supplier_payment_allocations'),
('supplier_payment_allocations','fk_p6_118_supplier_payment_allocations'),
('supplier_payment_allocations','fk_p6_119_supplier_payment_allocations'),
('supplier_credit_notes','fk_p6_120_supplier_credit_notes'),
('supplier_credit_notes','fk_p6_121_supplier_credit_notes'),
('supplier_credit_notes','fk_p6_122_supplier_credit_notes'),
('supplier_credit_notes','fk_p6_123_supplier_credit_notes'),
('supplier_credit_notes','fk_p6_124_supplier_credit_notes'),
('supplier_credit_note_items','fk_p6_125_supplier_credit_note_items'),
('supplier_credit_note_items','fk_p6_126_supplier_credit_note_items'),
('supplier_credit_note_items','fk_p6_127_supplier_credit_note_items'),
('supplier_credit_note_items','fk_p6_128_supplier_credit_note_items'),
('supplier_credit_note_items','fk_p6_129_supplier_credit_note_items'),
('supplier_credit_note_items','fk_p6_130_supplier_credit_note_items'),
('supplier_credit_note_allocations','fk_p6_131_supplier_credit_note_allocations'),
('supplier_credit_note_allocations','fk_p6_132_supplier_credit_note_allocations'),
('supplier_credit_note_allocations','fk_p6_133_supplier_credit_note_allocations'),
('supplier_credit_note_allocations','fk_p6_134_supplier_credit_note_allocations'),
('supplier_credit_note_allocations','fk_p6_135_supplier_credit_note_allocations'),
('supplier_credit_note_allocations','fk_p6_136_supplier_credit_note_allocations'),
('supplier_refunds','fk_p6_137_supplier_refunds'),
('supplier_refunds','fk_p6_138_supplier_refunds'),
('supplier_refunds','fk_p6_139_supplier_refunds'),
('supplier_refunds','fk_p6_140_supplier_refunds'),
('supplier_refunds','fk_p6_141_supplier_refunds'),
('supplier_refunds','fk_p6_142_supplier_refunds'),
('supplier_refunds','fk_p6_143_supplier_refunds'),
('supplier_refunds','fk_p6_144_supplier_refunds'),
('expense_categories','fk_p6_145_expense_categories'),
('expense_categories','fk_p6_146_expense_categories'),
('expenses','fk_p6_147_expenses'),
('expenses','fk_p6_148_expenses'),
('expenses','fk_p6_149_expenses'),
('expenses','fk_p6_150_expenses'),
('expenses','fk_p6_151_expenses'),
('expenses','fk_p6_152_expenses'),
('expenses','fk_p6_153_expenses'),
('expenses','fk_p6_154_expenses'),
('expenses','fk_p6_155_expenses'),
('expenses','fk_p6_156_expenses'),
('expenses','fk_p6_157_expenses'),
('expenses','fk_p6_158_expenses'),
('bank_accounts','fk_p6_159_bank_accounts'),
('bank_accounts','fk_p6_160_bank_accounts'),
('bank_accounts','fk_p6_161_bank_accounts'),
('bank_transactions','fk_p6_162_bank_transactions'),
('bank_transactions','fk_p6_163_bank_transactions'),
('bank_transactions','fk_p6_164_bank_transactions'),
('bank_transfers','fk_p6_165_bank_transfers'),
('bank_transfers','fk_p6_166_bank_transfers'),
('bank_transfers','fk_p6_167_bank_transfers'),
('bank_transfers','fk_p6_168_bank_transfers'),
('bank_transfers','fk_p6_169_bank_transfers'),
('bank_transfers','fk_p6_170_bank_transfers'),
('bank_transfers','fk_p6_171_bank_transfers'),
('bank_transfers','fk_p6_172_bank_transfers'),
('bank_transfers','fk_p6_173_bank_transfers'),
('bank_reconciliations','fk_p6_174_bank_reconciliations'),
('bank_reconciliations','fk_p6_175_bank_reconciliations'),
('bank_reconciliations','fk_p6_176_bank_reconciliations'),
('bank_reconciliations','fk_p6_177_bank_reconciliations'),
('bank_reconciliation_items','fk_p6_178_bank_reconciliation_items'),
('bank_reconciliation_items','fk_p6_179_bank_reconciliation_items'),
('bank_reconciliation_items','fk_p6_180_bank_reconciliation_items'),
('bank_reconciliation_items','fk_p6_181_bank_reconciliation_items'),
('accounts','fk_p6_182_accounts'),
('journal_entries','fk_p6_183_journal_entries'),
('journal_entries','fk_p6_184_journal_entries'),
('journal_entries','fk_p6_185_journal_entries'),
('journal_entries','fk_p6_186_journal_entries'),
('journal_entries','fk_p6_187_journal_entries'),
('journal_entry_lines','fk_p6_188_journal_entry_lines'),
('journal_entry_lines','fk_p6_189_journal_entry_lines'),
('journal_entry_lines','fk_p6_190_journal_entry_lines'),
('journal_entry_lines','fk_p6_191_journal_entry_lines'),
('journal_entry_lines','fk_p6_192_journal_entry_lines'),
('journal_entry_lines','fk_p6_193_journal_entry_lines'),
('journal_entry_lines','fk_p6_194_journal_entry_lines'),
('journal_entry_lines','fk_p6_195_journal_entry_lines'),
('journal_entry_lines','fk_p6_196_journal_entry_lines'),
('journal_entry_lines','fk_p6_197_journal_entry_lines'),
('journal_entry_lines','fk_p6_198_journal_entry_lines'),
('budget_versions','fk_p6_199_budget_versions'),
('budget_versions','fk_p6_200_budget_versions'),
('budget_versions','fk_p6_201_budget_versions'),
('budget_versions','fk_p6_202_budget_versions'),
('budgets','fk_p6_203_budgets'),
('budgets','fk_p6_204_budgets'),
('budgets','fk_p6_205_budgets'),
('budgets','fk_p6_206_budgets'),
('budgets','fk_p6_207_budgets'),
('budgets','fk_p6_208_budgets'),
('fixed_asset_categories','fk_p6_209_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_210_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_211_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_212_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_213_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_214_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_215_fixed_asset_categories'),
('fixed_asset_categories','fk_p6_216_fixed_asset_categories'),
('fixed_assets','fk_p6_217_fixed_assets'),
('fixed_assets','fk_p6_218_fixed_assets'),
('fixed_assets','fk_p6_219_fixed_assets'),
('fixed_assets','fk_p6_220_fixed_assets'),
('fixed_assets','fk_p6_221_fixed_assets'),
('fixed_assets','fk_p6_222_fixed_assets'),
('fixed_assets','fk_p6_223_fixed_assets'),
('fixed_assets','fk_p6_224_fixed_assets'),
('fixed_assets','fk_p6_225_fixed_assets'),
('fixed_assets','fk_p6_226_fixed_assets'),
('fixed_assets','fk_p6_227_fixed_assets'),
('fixed_asset_transactions','fk_p6_228_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_229_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_230_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_231_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_232_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_233_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_234_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_235_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_236_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_237_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_238_fixed_asset_transactions'),
('fixed_asset_transactions','fk_p6_239_fixed_asset_transactions'),
('loans','fk_p6_240_loans'),
('loans','fk_p6_241_loans'),
('loans','fk_p6_242_loans'),
('loans','fk_p6_243_loans'),
('loans','fk_p6_244_loans'),
('loans','fk_p6_245_loans'),
('loan_repayment_schedules','fk_p6_246_loan_repayment_schedules'),
('loan_repayment_schedules','fk_p6_247_loan_repayment_schedules'),
('loan_transactions','fk_p6_248_loan_transactions'),
('loan_transactions','fk_p6_249_loan_transactions'),
('loan_transactions','fk_p6_250_loan_transactions'),
('loan_transactions','fk_p6_251_loan_transactions'),
('loan_transactions','fk_p6_252_loan_transactions'),
('loan_transactions','fk_p6_253_loan_transactions'),
('loan_transactions','fk_p6_254_loan_transactions'),
('loan_transactions','fk_p6_255_loan_transactions'),
('loan_transactions','fk_p6_256_loan_transactions'),
('loan_transactions','fk_p6_257_loan_transactions'),
('employees','fk_p6_258_employees'),
('expenses','fk_p6_259_expenses'),
('journal_entry_lines','fk_p6_260_journal_entry_lines'),
('budgets','fk_p6_261_budgets'),
('fixed_assets','fk_p6_262_fixed_assets'),
('fixed_asset_transactions','fk_p6_263_fixed_asset_transactions'),
('inventory_movements','fk_p6_264_inventory_movements'),
('inventory_movements','fk_p6_265_inventory_movements'),
('customer_invoices','fk_p6_266_customer_invoices'),
('customer_credit_notes','fk_p6_267_customer_credit_notes'),
('customer_payment_allocations','fk_p6_268_customer_payment_allocations'),
('customer_credit_note_allocations','fk_p6_269_customer_credit_note_allocations'),
('customer_payment_allocations','fk_p6_270_customer_payment_allocations'),
('customer_refunds','fk_p6_271_customer_refunds'),
('customer_payment_allocations','fk_p6_272_customer_payment_allocations'),
('customer_credit_note_allocations','fk_p6_273_customer_credit_note_allocations'),
('customer_refunds','fk_p6_274_customer_refunds'),
('customer_credit_note_allocations','fk_p6_275_customer_credit_note_allocations'),
('customer_invoice_items','fk_p6_276_customer_invoice_items'),
('customer_credit_note_items','fk_p6_277_customer_credit_note_items'),
('supplier_invoices','fk_p6_278_supplier_invoices'),
('supplier_credit_notes','fk_p6_279_supplier_credit_notes'),
('supplier_payment_allocations','fk_p6_280_supplier_payment_allocations'),
('supplier_credit_note_allocations','fk_p6_281_supplier_credit_note_allocations'),
('supplier_payment_allocations','fk_p6_282_supplier_payment_allocations'),
('supplier_refunds','fk_p6_283_supplier_refunds'),
('supplier_payment_allocations','fk_p6_284_supplier_payment_allocations'),
('supplier_credit_note_allocations','fk_p6_285_supplier_credit_note_allocations'),
('supplier_refunds','fk_p6_286_supplier_refunds'),
('supplier_credit_note_allocations','fk_p6_287_supplier_credit_note_allocations'),
('supplier_invoice_items','fk_p6_288_supplier_invoice_items'),
('supplier_credit_note_items','fk_p6_289_supplier_credit_note_items'),
('bank_transactions','fk_p6_290_bank_transactions'),
('customer_payments','fk_p6_291_customer_payments'),
('supplier_payments','fk_p6_292_supplier_payments'),
('customer_refunds','fk_p6_293_customer_refunds'),
('supplier_refunds','fk_p6_294_supplier_refunds'),
('expenses','fk_p6_295_expenses'),
('loans','fk_p6_296_loans'),
('loan_transactions','fk_p6_297_loan_transactions'),
('bank_transfers','fk_p6_298_bank_transfers'),
('bank_transfers','fk_p6_299_bank_transfers'),
('bank_transfers','fk_p6_300_bank_transfers'),
('bank_transfers','fk_p6_301_bank_transfers'),
('journal_entry_lines','fk_p6_302_journal_entry_lines'),
('loan_repayment_schedules','fk_p6_303_loan_repayment_schedules'),
('loan_transactions','fk_p6_304_loan_transactions'),
('loan_transactions','fk_p6_305_loan_transactions'),
('loan_transactions','fk_p6_306_loan_transactions'),
('loan_transactions','fk_p6_307_loan_transactions'),
('fixed_asset_transactions','fk_p6_308_fixed_asset_transactions')) AS e(t,n) WHERE NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid WHERE c.connamespace='core'::regnamespace AND r.relname=e.t AND c.conname=e.n AND c.contype='f' AND c.convalidated);
IF missing<>0 THEN RAISE EXCEPTION 'FAIL: % missing or unvalidated foreign keys',missing; END IF; RAISE NOTICE 'PASS: All expected foreign keys validated'; END;
INSERT INTO core.currencies(currency_code,currency_name) VALUES ('GBP','Pound'),('USD','Dollar');
INSERT INTO core.exchange_rates(base_currency_code,quote_currency_code,effective_date,rate_type,exchange_rate) VALUES ('USD','GBP','2025-01-01','SPOT',0.8);
DECLARE v text; BEGIN INSERT INTO core.exchange_rates(base_currency_code,quote_currency_code,effective_date,rate_type,exchange_rate) VALUES ('EUR','GBP','2025-01-01','SPOT',0.8); RAISE EXCEPTION 'FAIL: Orphan currency accepted'; EXCEPTION WHEN foreign_key_violation THEN GET STACKED DIAGNOSTICS v=CONSTRAINT_NAME; IF v <> 'fk_p6_001_exchange_rates' THEN RAISE; END IF; RAISE NOTICE 'PASS: Orphan currency rejected'; END;
DECLARE v text; BEGIN DELETE FROM core.currencies WHERE currency_code='USD'; RAISE EXCEPTION 'FAIL: Referenced currency deleted'; EXCEPTION WHEN foreign_key_violation OR restrict_violation THEN GET STACKED DIAGNOSTICS v=CONSTRAINT_NAME; IF v IS DISTINCT FROM 'fk_p6_001_exchange_rates' THEN RAISE; END IF; RAISE NOTICE 'PASS: Referenced currency deletion rejected'; END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;


-- Isolated composite relationship test: other parent checks deferred,
-- only the target composite FK is immediate. No fixture is committed.
DO $test$
BEGIN
    BEGIN
SET CONSTRAINTS ALL DEFERRED;
SET CONSTRAINTS core.fk_p6_266_customer_invoices IMMEDIATE;
DECLARE v_order bigint; v_constraint text;
BEGIN
    INSERT INTO core.sales_orders(order_number,customer_id,branch_id,order_date,order_type,sales_channel,subtotal_amount,data_origin)
    VALUES ('TEST-P6-SO',25,1,'2025-01-01 10:00:00+00','RETAIL','ONLINE',100,'SYNTHETIC')
    RETURNING sales_order_id INTO v_order;
    INSERT INTO core.customer_invoices(invoice_number,customer_id,branch_id,sales_order_id,invoice_date,due_date,data_origin)
    VALUES ('TEST-P6-VALID',25,1,v_order,'2025-01-01','2025-01-31','SYNTHETIC');
    RAISE NOTICE 'PASS: Matching order and customer accepted';
    BEGIN
        INSERT INTO core.customer_invoices(invoice_number,customer_id,branch_id,sales_order_id,invoice_date,due_date,data_origin)
        VALUES ('TEST-P6-INVALID',40,1,v_order,'2025-01-01','2025-01-31','SYNTHETIC');
        RAISE EXCEPTION 'FAIL: Mismatched invoice customer accepted';
    EXCEPTION WHEN foreign_key_violation THEN
        GET STACKED DIAGNOSTICS v_constraint=CONSTRAINT_NAME;
        IF v_constraint <> 'fk_p6_266_customer_invoices' THEN RAISE; END IF;
        RAISE NOTICE 'PASS: Mismatched invoice customer rejected';
    END;
END;
        RAISE EXCEPTION USING ERRCODE = 'ZX001', MESSAGE = 'Rollback test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;



-- Part 7A: isolated rollback-only journal tests on empty development DB.
DO $$
DECLARE p bigint; j bigint; a bigint; l bigint; t timestamptz;
BEGIN
 BEGIN
 SET CONSTRAINTS ALL DEFERRED;
 INSERT INTO core.fiscal_periods(fiscal_year,period_number,period_name,start_date,end_date) VALUES(2025,1,'Test January','2025-01-01','2025-01-31') RETURNING fiscal_period_id INTO p;
 INSERT INTO core.accounts(account_code,account_name,account_type,account_category,normal_balance,financial_statement,reporting_group) VALUES('TEST-P7','Test','ASSET','TEST','DEBIT','BALANCE_SHEET','TEST') RETURNING account_id INTO a;
 INSERT INTO core.journal_entries(journal_reference,fiscal_period_id,entry_date,journal_type,posting_event_key,description,prepared_by_employee_id) VALUES('TEST-P7',p,'2025-01-01','MANUAL','TEST-P7','Test',1) RETURNING journal_entry_id INTO j;
 INSERT INTO core.journal_entry_lines(journal_entry_id,line_number,account_id,debit_amount,debit_amount_gbp) VALUES(j,1,a,100,100) RETURNING journal_entry_line_id INTO l;
 UPDATE core.journal_entries SET journal_status='APPROVED',approved_by_employee_id=2,approved_at=clock_timestamp() WHERE journal_entry_id=j;
 BEGIN
 CALL core.sp_post_journal(j,'2025-01-01'); RAISE EXCEPTION 'FAIL: unbalanced journal accepted';
 EXCEPTION WHEN SQLSTATE 'P7104' THEN RAISE NOTICE 'PASS: Unbalanced journal rejected'; END;
 UPDATE core.journal_entries SET journal_status='DRAFT' WHERE journal_entry_id=j;
 INSERT INTO core.journal_entry_lines(journal_entry_id,line_number,account_id,credit_amount,credit_amount_gbp) VALUES(j,2,a,100,100);
 UPDATE core.journal_entries SET journal_status='APPROVED' WHERE journal_entry_id=j;
 BEGIN
 CALL core.sp_post_journal(j,'2025-02-01'); RAISE EXCEPTION 'FAIL: invalid period accepted';
 EXCEPTION WHEN SQLSTATE 'P7103' THEN RAISE NOTICE 'PASS: Posting outside period rejected'; END;
 UPDATE core.fiscal_periods SET period_status='CLOSED',closed_at=clock_timestamp(),closed_by_employee_id=2 WHERE fiscal_period_id=p;
 BEGIN
 CALL core.sp_post_journal(j,'2025-01-01'); RAISE EXCEPTION 'FAIL: closed period accepted';
 EXCEPTION WHEN SQLSTATE 'P7103' THEN RAISE NOTICE 'PASS: Closed period rejected'; END;
 UPDATE core.fiscal_periods SET period_status='OPEN',closed_at=NULL,closed_by_employee_id=NULL WHERE fiscal_period_id=p;
 CALL core.sp_post_journal(j,'2025-01-01');
 IF NOT EXISTS(SELECT 1 FROM core.journal_entries WHERE journal_entry_id=j AND journal_status='POSTED') THEN RAISE EXCEPTION 'FAIL: posting'; END IF;
 RAISE NOTICE 'PASS: Balanced journal posted';
 BEGIN UPDATE core.journal_entries SET description='Changed' WHERE journal_entry_id=j; RAISE EXCEPTION 'FAIL: posted header changed'; EXCEPTION WHEN SQLSTATE 'P7101' THEN RAISE NOTICE 'PASS: Posted header protected'; END;
 BEGIN DELETE FROM core.journal_entry_lines WHERE journal_entry_line_id=l; RAISE EXCEPTION 'FAIL: posted line deleted'; EXCEPTION WHEN SQLSTATE 'P7106' THEN RAISE NOTICE 'PASS: Posted line protected'; END;
 SELECT updated_at INTO t FROM core.accounts WHERE account_id=a;
 UPDATE core.accounts SET account_name='Updated' WHERE account_id=a;
 IF NOT EXISTS(SELECT 1 FROM core.accounts WHERE account_id=a AND updated_at>t) THEN RAISE EXCEPTION 'FAIL: audit timestamp'; END IF;
 RAISE NOTICE 'PASS: Audit timestamp updated';
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL;
 END;
END $$;

-- Part 7B: customer tests; rollback all fixtures.
DO $$
DECLARE i bigint; p bigint; c bigint; a bigint;
BEGIN
 BEGIN
 SET CONSTRAINTS ALL DEFERRED;
 INSERT INTO core.customer_invoices(invoice_number,customer_id,branch_id,invoice_date,due_date,accounting_date,subtotal_amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,'2025-01-01','2025-01-31','2025-01-01',100,'POSTED',clock_timestamp(),'SYNTHETIC') RETURNING customer_invoice_id INTO i;
 INSERT INTO core.customer_payments(payment_reference,customer_id,branch_id,payment_date,accounting_date,payment_method_id,amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,'2025-01-01','2025-01-01',1,80,'POSTED',clock_timestamp(),'SYNTHETIC') RETURNING customer_payment_id INTO p;
 INSERT INTO core.customer_credit_notes(credit_note_number,customer_id,branch_id,credit_note_date,accounting_date,credit_reason,subtotal_amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,'2025-01-01','2025-01-01','Test',50,'POSTED',clock_timestamp(),'SYNTHETIC') RETURNING customer_credit_note_id INTO c;
 INSERT INTO core.customer_payment_allocations(allocation_reference,customer_payment_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount) VALUES('TEST-7B-A',p,i,1,'GBP','2025-01-02',60) RETURNING customer_payment_allocation_id INTO a;
 RAISE NOTICE 'PASS: customer valid allocation';
 BEGIN INSERT INTO core.customer_payment_allocations(allocation_reference,customer_payment_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount) VALUES('TEST-7B-B',p,i,1,'GBP','2025-01-02',30); RAISE EXCEPTION 'FAIL: customer excessive payment rejected'; EXCEPTION WHEN SQLSTATE 'P7204' THEN RAISE NOTICE 'PASS: customer excessive payment rejected'; END;
 BEGIN INSERT INTO core.customer_credit_note_allocations(allocation_reference,customer_credit_note_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount) VALUES('TEST-7B-C',c,i,1,'GBP','2025-01-02',50); RAISE EXCEPTION 'FAIL: customer combined settlement rejected'; EXCEPTION WHEN SQLSTATE 'P7205' THEN RAISE NOTICE 'PASS: customer combined settlement rejected'; END;
 BEGIN INSERT INTO core.customer_payment_allocations(allocation_reference,customer_payment_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount,allocation_type,reversal_of_allocation_id) VALUES('TEST-7B-R',p,i,1,'GBP','2025-01-03',10,'REVERSAL',a); RAISE EXCEPTION 'FAIL: customer incorrect reversal rejected'; EXCEPTION WHEN SQLSTATE 'P7203' THEN RAISE NOTICE 'PASS: customer incorrect reversal rejected'; END;
 BEGIN INSERT INTO core.customer_refunds(refund_reference,customer_id,branch_id,customer_payment_id,refund_date,accounting_date,refund_reason,payment_method_id,amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,p,'2025-01-03','2025-01-03','Test',1,30,'POSTED',clock_timestamp(),'SYNTHETIC'); RAISE EXCEPTION 'FAIL: customer excessive refund rejected'; EXCEPTION WHEN SQLSTATE 'P7204' THEN RAISE NOTICE 'PASS: customer excessive refund rejected'; END;
 BEGIN UPDATE core.customer_invoices SET notes='changed' WHERE customer_invoice_id=i; RAISE EXCEPTION 'FAIL: customer posted invoice protected'; EXCEPTION WHEN SQLSTATE 'P7201' THEN RAISE NOTICE 'PASS: customer posted invoice protected'; END;
 INSERT INTO core.customer_payment_allocations(allocation_reference,customer_payment_id,customer_invoice_id,customer_id,currency_code,allocation_date,allocated_amount,allocation_type,reversal_of_allocation_id) VALUES('TEST-7B-R',p,i,1,'GBP','2025-01-03',60,'REVERSAL',a);
 IF (SELECT sum(signed_amount) FROM core.customer_payment_allocations WHERE customer_payment_id=p)<>0 THEN RAISE EXCEPTION 'FAIL: reversal balance'; END IF;
 RAISE NOTICE 'PASS: customer full reversal accepted';
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
END $$;

-- Part 7B: supplier tests; rollback all fixtures.
DO $$
DECLARE i bigint; p bigint; c bigint; a bigint;
BEGIN
 BEGIN
 SET CONSTRAINTS ALL DEFERRED;
 INSERT INTO core.supplier_invoices(invoice_number,supplier_id,branch_id,invoice_date,due_date,accounting_date,subtotal_amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,'2025-01-01','2025-01-31','2025-01-01',100,'POSTED',clock_timestamp(),'SYNTHETIC') RETURNING supplier_invoice_id INTO i;
 INSERT INTO core.supplier_payments(payment_reference,supplier_id,branch_id,payment_date,accounting_date,payment_method_id,amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,'2025-01-01','2025-01-01',1,80,'POSTED',clock_timestamp(),'SYNTHETIC') RETURNING supplier_payment_id INTO p;
 INSERT INTO core.supplier_credit_notes(credit_note_number,supplier_id,branch_id,credit_note_date,accounting_date,credit_reason,subtotal_amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,'2025-01-01','2025-01-01','Test',50,'POSTED',clock_timestamp(),'SYNTHETIC') RETURNING supplier_credit_note_id INTO c;
 INSERT INTO core.supplier_payment_allocations(allocation_reference,supplier_payment_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount) VALUES('TEST-7B-A',p,i,1,'GBP','2025-01-02',60) RETURNING supplier_payment_allocation_id INTO a;
 RAISE NOTICE 'PASS: supplier valid allocation';
 BEGIN INSERT INTO core.supplier_payment_allocations(allocation_reference,supplier_payment_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount) VALUES('TEST-7B-B',p,i,1,'GBP','2025-01-02',30); RAISE EXCEPTION 'FAIL: supplier excessive payment rejected'; EXCEPTION WHEN SQLSTATE 'P7204' THEN RAISE NOTICE 'PASS: supplier excessive payment rejected'; END;
 BEGIN INSERT INTO core.supplier_credit_note_allocations(allocation_reference,supplier_credit_note_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount) VALUES('TEST-7B-C',c,i,1,'GBP','2025-01-02',50); RAISE EXCEPTION 'FAIL: supplier combined settlement rejected'; EXCEPTION WHEN SQLSTATE 'P7205' THEN RAISE NOTICE 'PASS: supplier combined settlement rejected'; END;
 BEGIN INSERT INTO core.supplier_payment_allocations(allocation_reference,supplier_payment_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount,allocation_type,reversal_of_allocation_id) VALUES('TEST-7B-R',p,i,1,'GBP','2025-01-03',10,'REVERSAL',a); RAISE EXCEPTION 'FAIL: supplier incorrect reversal rejected'; EXCEPTION WHEN SQLSTATE 'P7203' THEN RAISE NOTICE 'PASS: supplier incorrect reversal rejected'; END;
 BEGIN INSERT INTO core.supplier_refunds(refund_reference,supplier_id,branch_id,supplier_payment_id,refund_date,accounting_date,refund_reason,payment_method_id,amount,document_status,posted_at,data_origin) VALUES('TEST-7B',1,1,p,'2025-01-03','2025-01-03','Test',1,30,'POSTED',clock_timestamp(),'SYNTHETIC'); RAISE EXCEPTION 'FAIL: supplier excessive refund rejected'; EXCEPTION WHEN SQLSTATE 'P7204' THEN RAISE NOTICE 'PASS: supplier excessive refund rejected'; END;
 BEGIN UPDATE core.supplier_invoices SET notes='changed' WHERE supplier_invoice_id=i; RAISE EXCEPTION 'FAIL: supplier posted invoice protected'; EXCEPTION WHEN SQLSTATE 'P7201' THEN RAISE NOTICE 'PASS: supplier posted invoice protected'; END;
 INSERT INTO core.supplier_payment_allocations(allocation_reference,supplier_payment_id,supplier_invoice_id,supplier_id,currency_code,allocation_date,allocated_amount,allocation_type,reversal_of_allocation_id) VALUES('TEST-7B-R',p,i,1,'GBP','2025-01-03',60,'REVERSAL',a);
 IF (SELECT sum(signed_amount) FROM core.supplier_payment_allocations WHERE supplier_payment_id=p)<>0 THEN RAISE EXCEPTION 'FAIL: reversal balance'; END IF;
 RAISE NOTICE 'PASS: supplier full reversal accepted';
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
END $$;

-- ================================================================
-- PHASE 7 | PART 7C: 18 ROLLBACK-ONLY INVENTORY BUSINESS TESTS
-- Existing 7A and 7B tests above are preserved in this complete file.
-- Uses deferred FKs so no permanent master data or inventory is needed.
-- All fixture inserts and updates are rolled back via ZX001.
-- ================================================================
DO $test$
DECLARE
    v_sales bigint;
    v_sales_item bigint;
    v_po bigint;
    v_po_item bigint;
    v_issue bigint;
    v_receipt bigint;
    v_qty numeric;
    v_val numeric;
    v_avg numeric;
    v_fulfilled numeric;
    v_received numeric;
    v_failed bigint;
BEGIN
    BEGIN
        SET CONSTRAINTS ALL DEFERRED;

        INSERT INTO core.sales_orders(
            order_number,customer_id,branch_id,order_date,
            order_type,sales_channel,data_origin)
        VALUES('TEST-P7C-SO',1,1,'2025-01-02 09:00+00',
               'RETAIL','ONLINE','SYNTHETIC')
        RETURNING sales_order_id INTO v_sales;

        INSERT INTO core.sales_order_items(
            sales_order_id,line_number,product_id,warehouse_id,
            quantity_ordered,unit_price)
        VALUES(v_sales,1,987650,765430,90,20)
        RETURNING sales_order_item_id INTO v_sales_item;

        INSERT INTO core.purchase_orders(
            purchase_order_number,supplier_id,branch_id,warehouse_id,
            ordered_by_employee_id,order_date,purchase_type,data_origin)
        VALUES('TEST-P7C-PO',1,1,765430,1,'2025-01-02 09:00+00',
               'INVENTORY','SYNTHETIC')
        RETURNING purchase_order_id INTO v_po;

        INSERT INTO core.purchase_order_items(
            purchase_order_id,line_number,product_id,item_type,
            quantity_ordered,unit_cost)
        VALUES(v_po,1,987650,'INVENTORY',100,16)
        RETURNING purchase_order_item_id INTO v_po_item;

        -- TEST 22: Opening balance updates stock and authoritative value.
        CALL core.sp_record_inventory_movement(
            'TEST-P7C-OPEN',987650,765430,'OPENING_BALANCE',
            '2025-01-03 09:00+00',100,1000);
        SELECT quantity_on_hand,inventory_value_gbp,average_unit_cost_gbp
          INTO v_qty,v_val,v_avg FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        IF (v_qty,v_val,v_avg) IS DISTINCT FROM (100::numeric,1000::numeric,10::numeric) THEN
            RAISE EXCEPTION 'FAIL: 7C opening stock wrong (%,%,%)',v_qty,v_val,v_avg;
        END IF;
        RAISE NOTICE 'PASS: Inventory opening balance recorded';

        -- TEST 23: Purchase receipt yields 150 units, GBP 1800, avg GBP 12.
        CALL core.sp_record_inventory_movement(
            'TEST-P7C-RECEIPT',987650,765430,'PURCHASE_RECEIPT',
            '2025-01-04 09:00+00',50,800,
            NULL,v_po_item);
        SELECT inventory_movement_id INTO v_receipt
          FROM core.inventory_movements WHERE movement_reference='TEST-P7C-RECEIPT';
        SELECT quantity_on_hand,inventory_value_gbp,average_unit_cost_gbp
          INTO v_qty,v_val,v_avg FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        IF (v_qty,v_val,v_avg) IS DISTINCT FROM (150::numeric,1800::numeric,12::numeric) THEN
            RAISE EXCEPTION 'FAIL: 7C weighted average wrong (%,%,%)',v_qty,v_val,v_avg;
        END IF;
        RAISE NOTICE 'PASS: Purchase receipt weighted average calculated';

        -- TEST 24: Sales issue reduces stock and updates fulfilled quantity.
        CALL core.sp_record_inventory_movement(
            'TEST-P7C-ISSUE1',987650,765430,'SALES_ISSUE',
            '2025-01-05 09:00+00',-40,0,v_sales_item);
        SELECT inventory_movement_id INTO v_issue
          FROM core.inventory_movements WHERE movement_reference='TEST-P7C-ISSUE1';
        SELECT quantity_on_hand,inventory_value_gbp
          INTO v_qty,v_val FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        SELECT quantity_fulfilled INTO v_fulfilled FROM core.sales_order_items
         WHERE sales_order_item_id=v_sales_item;
        IF (v_qty,v_val,v_fulfilled) IS DISTINCT FROM
           (110::numeric,1320::numeric,40::numeric) THEN
            RAISE EXCEPTION 'FAIL: 7C sales issue mismatch';
        END IF;
        RAISE NOTICE 'PASS: Sales issue uses exact weighted cost';

        -- TEST 25: Reject stock removal greater than on-hand quantity.
        BEGIN
            CALL core.sp_record_inventory_movement(
                'TEST-P7C-EXCESS',987650,765430,'WRITE_OFF',
                '2025-01-05 11:00+00',-200,0,NULL,NULL,NULL,'Excess issue');
            RAISE EXCEPTION 'FAIL: Excessive stock issue accepted';
        EXCEPTION WHEN SQLSTATE 'P7304' THEN
            RAISE NOTICE 'PASS: Excessive stock issue rejected';
        END;

        -- TEST 26: A reservation protects stock from other outward issues.
        CALL core.sp_adjust_inventory_reservation(987650,765430,100);
        BEGIN
            CALL core.sp_record_inventory_movement(
                'TEST-P7C-RESERVED',987650,765430,'ADJUSTMENT_OUT',
                '2025-01-05 11:00+00',-11,0,NULL,NULL,NULL,'Reserved stock');
            RAISE EXCEPTION 'FAIL: Reserved stock consumed';
        EXCEPTION WHEN SQLSTATE 'P7304' THEN
            RAISE NOTICE 'PASS: Reserved inventory protected';
        END;
        CALL core.sp_adjust_inventory_reservation(987650,765430,-100);

        -- TEST 27: Reversal restores 40 units, GBP 480, and fulfilment.
        CALL core.sp_record_inventory_movement(
            'TEST-P7C-REVERSE',987650,765430,'REVERSAL',
            '2025-01-06 09:00+00',40,0,NULL,NULL,v_issue,
            'Reverse erroneous shipment');
        SELECT quantity_on_hand,inventory_value_gbp
          INTO v_qty,v_val FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        SELECT quantity_fulfilled INTO v_fulfilled FROM core.sales_order_items
         WHERE sales_order_item_id=v_sales_item;
        IF (v_qty,v_val,v_fulfilled) IS DISTINCT FROM
           (150::numeric,1800::numeric,0::numeric) THEN
            RAISE EXCEPTION 'FAIL: 7C reversal mismatch';
        END IF;
        RAISE NOTICE 'PASS: Sales issue reversal restores stock and fulfilment';

        -- TEST 28: The same movement may not be reversed twice.
        BEGIN
            CALL core.sp_record_inventory_movement(
                'TEST-P7C-REVERSE2',987650,765430,'REVERSAL',
                '2025-01-06 10:00+00',40,0,NULL,NULL,v_issue,
                'Duplicate reversal');
            RAISE EXCEPTION 'FAIL: Duplicate reversal accepted';
        EXCEPTION WHEN SQLSTATE 'P7310' THEN
            RAISE NOTICE 'PASS: Duplicate movement reversal rejected';
        END;

        CALL core.sp_record_inventory_movement(
            'TEST-P7C-ISSUE2',987650,765430,'SALES_ISSUE',
            '2025-01-07 09:00+00',-30,0,v_sales_item);

        -- TEST 29: Customer returns preserve historical issued cost.
        CALL core.sp_record_inventory_movement(
            'TEST-P7C-CUSTOMER-RETURN',987650,765430,'CUSTOMER_RETURN',
            '2025-01-08 09:00+00',10,0,v_sales_item);
        SELECT quantity_on_hand,inventory_value_gbp
          INTO v_qty,v_val FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        SELECT quantity_fulfilled INTO v_fulfilled FROM core.sales_order_items
         WHERE sales_order_item_id=v_sales_item;
        IF (v_qty,v_val,v_fulfilled) IS DISTINCT FROM
           (130::numeric,1560::numeric,30::numeric) THEN
            RAISE EXCEPTION 'FAIL: Customer return history/cost incorrect';
        END IF;
        RAISE NOTICE 'PASS: Customer return restores historical cost';

        -- TEST 30: Supplier returns reduce inventory but not historic receipts.
        CALL core.sp_record_inventory_movement(
            'TEST-P7C-SUPPLIER-RETURN',987650,765430,'SUPPLIER_RETURN',
            '2025-01-09 09:00+00',-10,0,NULL,v_po_item);
        SELECT quantity_on_hand,inventory_value_gbp
          INTO v_qty,v_val FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        SELECT quantity_received INTO v_received FROM core.purchase_order_items
         WHERE purchase_order_item_id=v_po_item;
        IF (v_qty,v_val,v_received) IS DISTINCT FROM
           (120::numeric,1440::numeric,50::numeric) THEN
            RAISE EXCEPTION 'FAIL: Supplier return quantity/value/receipts';
        END IF;
        RAISE NOTICE 'PASS: Supplier return preserves receipt history';

        -- TEST 31: Locked, two-leg transfer conserves stock and value.
        CALL core.sp_transfer_inventory(
            'TEST-P7C-TRANSFER',987650,765430,765431,20,
            '2025-01-10 09:00+00');
        SELECT quantity_on_hand,inventory_value_gbp
          INTO v_qty,v_val FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765430;
        IF (v_qty,v_val) IS DISTINCT FROM (100::numeric,1200::numeric) THEN
            RAISE EXCEPTION 'FAIL: Transfer source mismatch';
        END IF;
        SELECT quantity_on_hand,inventory_value_gbp
          INTO v_qty,v_val FROM core.inventory_balances
         WHERE product_id=987650 AND warehouse_id=765431;
        IF (v_qty,v_val) IS DISTINCT FROM (20::numeric,240::numeric) THEN
            RAISE EXCEPTION 'FAIL: Transfer destination mismatch';
        END IF;
        SET CONSTRAINTS core.trg_inv_transfer_pair IMMEDIATE;
        RAISE NOTICE 'PASS: Warehouse transfer conserves quantity and GBP value';
        SET CONSTRAINTS core.trg_inv_transfer_pair DEFERRED;

        -- TEST 32: A transfer with only an outbound leg is rejected.
        BEGIN
            INSERT INTO core.inventory_movements(
                movement_reference,product_id,warehouse_id,movement_type,
                movement_date,quantity_change,unit_cost_gbp,total_cost_gbp,
                quantity_before,average_cost_before_gbp,average_cost_after_gbp,
                related_warehouse_id,transfer_reference,data_origin)
            VALUES('TEST-P7C-UNPAIRED-OUT',987650,765430,'TRANSFER_OUT',
                   '2025-01-11 09:00+00',-1,0,0,0,0,0,
                   765431,'TEST-P7C-UNPAIRED','SYNTHETIC');
            SET CONSTRAINTS core.trg_inv_transfer_pair IMMEDIATE;
            RAISE EXCEPTION 'FAIL: Single-leg transfer accepted';
        EXCEPTION WHEN SQLSTATE 'P7309' THEN
            RAISE NOTICE 'PASS: Unmatched warehouse transfer rejected';
        END;

        -- TEST 33: Reject backdated ledger insert after later movements.
        BEGIN
            CALL core.sp_record_inventory_movement(
                'TEST-P7C-BACKDATE',987650,765430,'ADJUSTMENT_IN',
                '2025-01-04 08:00+00',1,12,NULL,NULL,NULL,'Backdated');
            RAISE EXCEPTION 'FAIL: Backdated movement accepted';
        EXCEPTION WHEN SQLSTATE 'P7301' THEN
            RAISE NOTICE 'PASS: Backdated inventory movement rejected';
        END;

        -- TEST 34: Movement ledger remains immutable.
        BEGIN
            UPDATE core.inventory_movements SET movement_reason='tamper'
             WHERE inventory_movement_id=v_issue;
            RAISE EXCEPTION 'FAIL: Movement amendment accepted';
        EXCEPTION WHEN SQLSTATE 'P7308' THEN
            RAISE NOTICE 'PASS: Inventory movement mutation rejected';
        END;

        -- TEST 35: Direct stock value manipulation is blocked.
        BEGIN
            UPDATE core.inventory_balances SET inventory_value_gbp=1300,
                   average_unit_cost_gbp=13
             WHERE product_id=987650 AND warehouse_id=765430;
            RAISE EXCEPTION 'FAIL: Direct stock value edit accepted';
        EXCEPTION WHEN SQLSTATE 'P7307' THEN
            RAISE NOTICE 'PASS: Direct inventory valuation edit rejected';
        END;

        -- TEST 36: Manual sales fulfilment cannot bypass the movement ledger.
        BEGIN
            UPDATE core.sales_order_items
               SET quantity_fulfilled=quantity_fulfilled+1
             WHERE sales_order_item_id=v_sales_item;
            RAISE EXCEPTION 'FAIL: Manual sales fulfilment update accepted';
        EXCEPTION WHEN SQLSTATE 'P7312' THEN
            RAISE NOTICE 'PASS: Direct sales fulfilment edit rejected';
        END;

        -- TEST 37: Manual purchase receipt counts are similarly protected.
        BEGIN
            UPDATE core.purchase_order_items
               SET quantity_received=quantity_received+1
             WHERE purchase_order_item_id=v_po_item;
            RAISE EXCEPTION 'FAIL: Manual procurement receipt update accepted';
        EXCEPTION WHEN SQLSTATE 'P7312' THEN
            RAISE NOTICE 'PASS: Direct purchase receipt edit rejected';
        END;

        -- TEST 38: Purchase receipt cannot exceed remaining order quantity.
        BEGIN
            CALL core.sp_record_inventory_movement(
                'TEST-P7C-OVERRECEIPT',987650,765430,'PURCHASE_RECEIPT',
                '2025-01-11 09:00+00',51,816,NULL,v_po_item);
            RAISE EXCEPTION 'FAIL: Excess purchase receipt accepted';
        EXCEPTION WHEN SQLSTATE 'P7306' THEN
            RAISE NOTICE 'PASS: Excess purchase receipt rejected';
        END;

        -- TEST 39: Both inventory grains reconcile exactly to movement ledger.
        SELECT count(*) INTO v_failed
        FROM analytics.vw_inventory_reconciliation
        WHERE product_id=987650 AND warehouse_id IN (765430,765431)
          AND reconciliation_status='FAIL';
        IF v_failed<>0 OR
           (SELECT count(*) FROM analytics.vw_inventory_reconciliation
             WHERE product_id=987650 AND warehouse_id IN(765430,765431))<>2 THEN
            RAISE EXCEPTION 'FAIL: Movement ledger / balance reconciliation';
        END IF;
        RAISE NOTICE 'PASS: Inventory movement ledger reconciles to both balances';

        RAISE EXCEPTION USING ERRCODE='ZX001',
            MESSAGE='Rollback all Part 7C test fixtures';
    EXCEPTION WHEN SQLSTATE 'ZX001' THEN
        NULL;
    END;
END;
$test$;

-- Part 7D: rollback-only banking checks, deferred master FKs.
DO $$
DECLARE a bigint; b bigint; t bigint; x bigint; p bigint; r bigint;
BEGIN
 BEGIN
 SET CONSTRAINTS ALL DEFERRED;
 INSERT INTO core.bank_accounts(account_code,account_name,bank_name,account_type,account_id,opening_balance_date,opened_date) VALUES('TEST-7D-A','Test A','Test','CURRENT',987651,'2025-01-01','2025-01-01') RETURNING bank_account_id INTO a;
 INSERT INTO core.bank_accounts(account_code,account_name,bank_name,account_type,account_id,opening_balance_date,opened_date) VALUES('TEST-7D-B','Test B','Test','CURRENT',987652,'2025-01-01','2025-01-01') RETURNING bank_account_id INTO b;
 BEGIN INSERT INTO core.bank_transactions(bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin) VALUES(a,'TEST-7D-BAD','2024-12-31','DEPOSIT',100,'SYNTHETIC'); RAISE EXCEPTION 'FAIL: early transaction'; EXCEPTION WHEN SQLSTATE 'P7402' THEN RAISE NOTICE 'PASS: Transaction before opening rejected'; END;
 INSERT INTO core.bank_transactions(bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin) VALUES(a,'TEST-7D-DEP','2025-01-01','DEPOSIT',100,'SYNTHETIC') RETURNING bank_transaction_id INTO x;
 BEGIN UPDATE core.bank_transactions SET amount=200 WHERE bank_transaction_id=x; RAISE EXCEPTION 'FAIL: mutation'; EXCEPTION WHEN SQLSTATE 'P7401' THEN RAISE NOTICE 'PASS: Bank transaction mutation rejected'; END;
 INSERT INTO core.bank_transfers(transfer_reference,from_bank_account_id,to_bank_account_id,transfer_date,from_currency_code,to_currency_code,amount_sent,amount_received,transfer_exchange_rate,sent_value_gbp,received_value_gbp,requested_by_employee_id,approved_by_employee_id,transfer_status) VALUES('TEST-7D',a,b,'2025-01-02','GBP','GBP',50,50,1,50,50,1,2,'APPROVED') RETURNING bank_transfer_id INTO t;
 CALL core.sp_post_bank_transfer(t);
 IF (SELECT count(*) FROM core.bank_transactions WHERE transaction_reference IN ('TEST-7D-OUT','TEST-7D-IN'))<>2 OR (SELECT sum(amount) FROM core.bank_transactions WHERE transaction_reference IN ('TEST-7D-OUT','TEST-7D-IN'))<>0 THEN RAISE EXCEPTION 'FAIL: transfer'; END IF;
 RAISE NOTICE 'PASS: Atomic GBP transfer conserves principal';
 BEGIN CALL core.sp_post_bank_transfer(t); RAISE EXCEPTION 'FAIL: duplicate transfer'; EXCEPTION WHEN SQLSTATE 'P7404' THEN RAISE NOTICE 'PASS: Duplicate transfer rejected'; END;
 INSERT INTO core.fiscal_periods(fiscal_year,period_number,period_name,start_date,end_date) VALUES(2025,1,'Test January','2025-01-01','2025-01-31') RETURNING fiscal_period_id INTO p;
 INSERT INTO core.bank_reconciliations(reconciliation_reference,bank_account_id,fiscal_period_id,statement_start_date,statement_end_date,statement_opening_balance,statement_closing_balance,ledger_closing_balance,prepared_by_employee_id) VALUES('TEST-7D',a,p,'2025-01-01','2025-01-31',0,50,50,1) RETURNING bank_reconciliation_id INTO r;
 INSERT INTO core.bank_reconciliation_items(bank_reconciliation_id,bank_transaction_id,item_type,bank_amount) VALUES(r,x,'BANK_ONLY',60);
 IF (SELECT unmatched_amount FROM analytics.vw_bank_transaction_matching WHERE bank_transaction_id=x)<>40 THEN RAISE EXCEPTION 'FAIL: partial allocation'; END IF;
 RAISE NOTICE 'PASS: Partial bank allocation recorded';
 BEGIN INSERT INTO core.bank_reconciliation_items(bank_reconciliation_id,bank_transaction_id,item_type,bank_amount) VALUES(r,x,'BANK_ONLY',41); RAISE EXCEPTION 'FAIL: excessive allocation'; EXCEPTION WHEN SQLSTATE 'P7408' THEN RAISE NOTICE 'PASS: Excessive bank allocation rejected'; END;
 UPDATE core.bank_reconciliations SET reconciliation_status='REVIEWED',reviewed_by_employee_id=2,reviewed_at=clock_timestamp() WHERE bank_reconciliation_id=r;
 BEGIN UPDATE core.bank_reconciliations SET reconciliation_status='CLOSED',closed_at=clock_timestamp() WHERE bank_reconciliation_id=r; RAISE EXCEPTION 'FAIL: unresolved closure'; EXCEPTION WHEN SQLSTATE 'P7406' THEN RAISE NOTICE 'PASS: Unresolved reconciliation closure rejected'; END;
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback banking fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
END $$;

-- Part 7E: rollback-only posted subledger tests.
DO $$
DECLARE a bigint; l bigint; p bigint; t bigint;
BEGIN
 BEGIN
 SET CONSTRAINTS ALL DEFERRED;
 INSERT INTO core.fiscal_periods(fiscal_year,period_number,period_name,start_date,end_date) VALUES(2025,1,'Test January','2025-01-01','2025-01-31') RETURNING fiscal_period_id INTO p;
 INSERT INTO core.fixed_assets(asset_code,asset_name,asset_category_id,branch_id,acquisition_date,available_for_use_date,acquisition_cost,capitalised_cost_gbp,residual_value_gbp,useful_life_months,depreciation_method,depreciation_start_date,data_origin) VALUES('TEST-7E','Test asset',1,1,'2025-01-01','2025-01-01',1000,1000,100,60,'STRAIGHT_LINE','2025-01-01','SYNTHETIC') RETURNING asset_id INTO a;
 INSERT INTO core.fixed_asset_transactions(transaction_reference,asset_id,fiscal_period_id,transaction_date,transaction_type,transaction_status,approved_by_employee_id,posted_at,branch_id,gross_cost_change_gbp,data_origin) VALUES('TEST-7E-A',a,p,'2025-01-01','ACQUISITION','POSTED',1,now(),1,1000,'SYNTHETIC') RETURNING asset_transaction_id INTO t;
 IF (SELECT carrying_value_gbp FROM analytics.vw_asset_carrying_balances WHERE asset_id=a)<>1000 THEN RAISE EXCEPTION 'FAIL: acquisition'; END IF;
 RAISE NOTICE 'PASS: Asset acquisition carrying value';
 BEGIN UPDATE core.fixed_asset_transactions SET description='tamper' WHERE asset_transaction_id=t; RAISE EXCEPTION 'FAIL: asset mutation'; EXCEPTION WHEN SQLSTATE 'P7502' THEN RAISE NOTICE 'PASS: Posted asset protected'; END;
 INSERT INTO core.fixed_asset_transactions(transaction_reference,asset_id,fiscal_period_id,transaction_date,transaction_type,transaction_status,approved_by_employee_id,posted_at,branch_id,accumulated_depreciation_change_gbp,data_origin) VALUES('TEST-7E-D',a,p,'2025-01-02','DEPRECIATION','POSTED',1,now(),1,100,'SYNTHETIC');
 IF (SELECT carrying_value_gbp FROM analytics.vw_asset_carrying_balances WHERE asset_id=a)<>900 THEN RAISE EXCEPTION 'FAIL: depreciation'; END IF;
 RAISE NOTICE 'PASS: Depreciation reduces carrying value';
 BEGIN INSERT INTO core.fixed_asset_transactions(transaction_reference,asset_id,fiscal_period_id,transaction_date,transaction_type,transaction_status,approved_by_employee_id,posted_at,branch_id,accumulated_depreciation_change_gbp,data_origin) VALUES('TEST-7E-BAD',a,p,'2025-01-03','DEPRECIATION','POSTED',1,now(),1,801,'SYNTHETIC'); RAISE EXCEPTION 'FAIL: residual'; EXCEPTION WHEN SQLSTATE 'P7503' THEN RAISE NOTICE 'PASS: Excess depreciation rejected'; END;
 INSERT INTO core.loans(loan_reference,loan_name,lender_name,branch_id,bank_account_id,loan_liability_account_id,interest_expense_account_id,interest_payable_account_id,approved_principal,contract_date,drawdown_start_date,first_repayment_date,maturity_date,annual_interest_rate_pct,repayment_method,term_months,data_origin) VALUES('TEST-7E','Test loan','Test',1,1,1,2,3,1000,'2025-01-01','2025-01-01','2025-02-01','2026-01-01',5,'EQUAL_PRINCIPAL',12,'SYNTHETIC') RETURNING loan_id INTO l;
 INSERT INTO core.loan_transactions(transaction_reference,loan_id,fiscal_period_id,transaction_date,transaction_type,transaction_status,approved_by_employee_id,posted_at,bank_account_id,principal_change,cash_amount,data_origin) VALUES('TEST-7E-L',l,p,'2025-01-01','DRAWDOWN','POSTED',1,now(),1,1000,1000,'SYNTHETIC') RETURNING loan_transaction_id INTO t;
 IF (SELECT outstanding_principal FROM analytics.vw_loan_outstanding_balances WHERE loan_id=l)<>1000 THEN RAISE EXCEPTION 'FAIL: drawdown'; END IF;
 RAISE NOTICE 'PASS: Loan drawdown recorded';
 BEGIN INSERT INTO core.loan_transactions(transaction_reference,loan_id,fiscal_period_id,transaction_date,transaction_type,transaction_status,approved_by_employee_id,posted_at,bank_account_id,principal_change,cash_amount,data_origin) VALUES('TEST-7E-LBAD',l,p,'2025-01-02','DRAWDOWN','POSTED',1,now(),1,1,1,'SYNTHETIC'); RAISE EXCEPTION 'FAIL: drawdown limit'; EXCEPTION WHEN SQLSTATE 'P7504' THEN RAISE NOTICE 'PASS: Excess drawdown rejected'; END;
 BEGIN INSERT INTO core.loan_transactions(transaction_reference,loan_id,fiscal_period_id,transaction_date,transaction_type,transaction_status,approved_by_employee_id,posted_at,bank_account_id,principal_change,cash_amount,data_origin) VALUES('TEST-7E-RBAD',l,p,'2025-01-02','PRINCIPAL_REPAYMENT','POSTED',1,now(),1,-1001,-1001,'SYNTHETIC'); RAISE EXCEPTION 'FAIL: repayment limit'; EXCEPTION WHEN SQLSTATE 'P7504' THEN RAISE NOTICE 'PASS: Excess principal repayment rejected'; END;
 BEGIN DELETE FROM core.loan_transactions WHERE loan_transaction_id=t; RAISE EXCEPTION 'FAIL: loan mutation'; EXCEPTION WHEN SQLSTATE 'P7502' THEN RAISE NOTICE 'PASS: Posted loan protected'; END;
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback Part 7E fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
END $$;

-- Part 7F: rollback-only hierarchy tests
DO $$
DECLARE a bigint; b bigint; c bigint;
BEGIN
 BEGIN
 SET CONSTRAINTS ALL DEFERRED;
 INSERT INTO core.accounts(account_code,account_name,account_type,account_category,normal_balance,financial_statement,reporting_group) VALUES('TEST-7F-A','Root','ASSET','TEST','DEBIT','BALANCE_SHEET','TEST') RETURNING account_id INTO a;
 INSERT INTO core.accounts(account_code,account_name,account_type,account_category,normal_balance,financial_statement,reporting_group,parent_account_id) VALUES('TEST-7F-B','Child','ASSET','TEST','DEBIT','BALANCE_SHEET','TEST',a) RETURNING account_id INTO b;
 INSERT INTO core.accounts(account_code,account_name,account_type,account_category,normal_balance,financial_statement,reporting_group,parent_account_id) VALUES('TEST-7F-C','Grandchild','ASSET','TEST','DEBIT','BALANCE_SHEET','TEST',b) RETURNING account_id INTO c;
 IF NOT EXISTS (SELECT 1 FROM core.accounts WHERE account_id=c AND parent_account_id=b) THEN RAISE EXCEPTION 'FAIL: hierarchy'; END IF;
 RAISE NOTICE 'PASS: Valid account hierarchy accepted';
 BEGIN UPDATE core.accounts SET parent_account_id=a WHERE account_id=a; RAISE EXCEPTION 'FAIL: self cycle'; EXCEPTION WHEN SQLSTATE 'P7601' THEN RAISE NOTICE 'PASS: Self hierarchy cycle rejected'; END;
 BEGIN UPDATE core.accounts SET parent_account_id=c WHERE account_id=a; RAISE EXCEPTION 'FAIL: indirect cycle'; EXCEPTION WHEN SQLSTATE 'P7601' THEN RAISE NOTICE 'PASS: Indirect hierarchy cycle rejected'; END;
 BEGIN UPDATE core.accounts SET parent_account_id=CASE WHEN account_id=a THEN b ELSE a END WHERE account_id IN(a,b); RAISE EXCEPTION 'FAIL: multirow cycle'; EXCEPTION WHEN SQLSTATE 'P7601' THEN RAISE NOTICE 'PASS: Multirow hierarchy cycle rejected'; END;
 UPDATE core.accounts SET parent_account_id=a WHERE account_id=c;
 IF NOT EXISTS (SELECT 1 FROM core.accounts WHERE account_id=c AND parent_account_id=a) THEN RAISE EXCEPTION 'FAIL: reparent'; END IF;
 RAISE NOTICE 'PASS: Valid hierarchy reparenting accepted';
 RAISE EXCEPTION USING ERRCODE='ZX001',MESSAGE='Rollback hierarchy fixtures';
 EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
END $$;
DO $$
BEGIN
 IF (SELECT count(*) FROM pg_trigger WHERE tgname='trg_hierarchy_cycle' AND NOT tgisinternal AND tgenabled IN ('O','A') AND tgrelid IN ('core.departments'::regclass,'core.employees'::regclass,'core.product_categories'::regclass,'core.expense_categories'::regclass,'core.accounts'::regclass,'core.budget_versions'::regclass,'core.fixed_asset_categories'::regclass,'core.fixed_assets'::regclass))<>8 THEN RAISE EXCEPTION 'FAIL: hierarchy trigger coverage'; END IF;
 RAISE NOTICE 'PASS: Eight hierarchy guards installed';
END $$;
