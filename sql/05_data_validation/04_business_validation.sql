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
