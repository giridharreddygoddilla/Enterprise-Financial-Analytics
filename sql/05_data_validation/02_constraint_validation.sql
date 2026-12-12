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

