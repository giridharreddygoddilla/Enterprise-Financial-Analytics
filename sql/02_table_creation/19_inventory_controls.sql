-- ================================================================
-- ENTERPRISE FINANCIAL ANALYTICS | PHASE 7 | PART 7C
-- FILE: sql/02_table_creation/19_inventory_controls.sql
-- Corrected replacement; safe to rerun after the original Part 7C installation.
-- Baseline: perpetual inventory, GBP carrying values, weighted average
-- by (product_id, warehouse_id), append-only movement ledger.
-- No tables or foreign keys are added; historical Part 6 checks preserved.
-- ================================================================

BEGIN;

-- Allow release / reservation changes directly, but prevent outside SQL
-- from changing posted quantity and carrying value by UPDATE / DELETE.
-- Existing legacy fixture INSERTs remain supported; reconciliation detects
-- balance rows inserted with nonzero values but without movement history.
CREATE OR REPLACE FUNCTION core.fn_inv_guard_balance()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE='P7307',
            MESSAGE='Inventory balance deletion is prohibited';
    END IF;

    IF pg_trigger_depth() = 1 AND
       (NEW.quantity_on_hand, NEW.inventory_value_gbp, NEW.average_unit_cost_gbp,
        NEW.last_movement_at) IS DISTINCT FROM
       (OLD.quantity_on_hand, OLD.inventory_value_gbp, OLD.average_unit_cost_gbp,
        OLD.last_movement_at) THEN
        RAISE EXCEPTION USING ERRCODE='P7307',
            MESSAGE='Stock quantities and valuation may only change through inventory movements';
    END IF;
    RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS trg_inv_guard_balance ON core.inventory_balances;
CREATE TRIGGER trg_inv_guard_balance
BEFORE UPDATE OR DELETE ON core.inventory_balances
FOR EACH ROW EXECUTE FUNCTION core.fn_inv_guard_balance();

-- These derived order-line counters are maintained by the inventory
-- movement trigger. Manual updates would otherwise desynchronise the ledger.
CREATE OR REPLACE FUNCTION core.fn_inv_guard_order_line_quantities()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF pg_trigger_depth() = 1 THEN
        IF TG_TABLE_NAME='sales_order_items' THEN
            IF NEW.quantity_fulfilled IS DISTINCT FROM OLD.quantity_fulfilled THEN
                RAISE EXCEPTION USING ERRCODE='P7312',
                    MESSAGE='Sales fulfilment must be changed by inventory movements';
            END IF;
        ELSIF TG_TABLE_NAME='purchase_order_items' THEN
            IF NEW.quantity_received IS DISTINCT FROM OLD.quantity_received THEN
                RAISE EXCEPTION USING ERRCODE='P7312',
                    MESSAGE='Purchase receipts must be changed by inventory movements';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS trg_inv_guard_order_line_quantities ON core.sales_order_items;
CREATE TRIGGER trg_inv_guard_order_line_quantities
BEFORE UPDATE ON core.sales_order_items
FOR EACH ROW EXECUTE FUNCTION core.fn_inv_guard_order_line_quantities();

DROP TRIGGER IF EXISTS trg_inv_guard_order_line_quantities ON core.purchase_order_items;
CREATE TRIGGER trg_inv_guard_order_line_quantities
BEFORE UPDATE ON core.purchase_order_items
FOR EACH ROW EXECUTE FUNCTION core.fn_inv_guard_order_line_quantities();

-- Block modification of historical movement rows, including provenance.
CREATE OR REPLACE FUNCTION core.fn_inv_immutable_movement()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION USING ERRCODE='P7308',
        MESSAGE='Inventory movement history is append-only; record a reversal';
END;
$fn$;

DROP TRIGGER IF EXISTS trg_inv_immutable_movement ON core.inventory_movements;
CREATE TRIGGER trg_inv_immutable_movement
BEFORE UPDATE OR DELETE ON core.inventory_movements
FOR EACH ROW EXECUTE FUNCTION core.fn_inv_immutable_movement();

-- Prepare each valid-direction movement, lock the per-warehouse inventory
-- balance, compute authoritative value, and atomically update the balance.
-- Invalid direction rows are deliberately excluded by WHEN, allowing the
-- original table CHECK to remain the first error for Part 6 test 13.
CREATE OR REPLACE FUNCTION core.fn_inv_prepare_movement()
RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE
    b core.inventory_balances%ROWTYPE;
    s core.sales_order_items%ROWTYPE;
    p core.purchase_order_items%ROWTYPE;
    original core.inventory_movements%ROWTYPE;
    v_order_warehouse bigint;
    v_order_status text;
    v_date timestamptz;
    v_issued numeric;
    v_returned numeric;
    v_issued_cost numeric;
    v_received numeric;
    v_sent_back numeric;
    v_after_qty numeric;
    v_after_val numeric;
    v_value numeric;
    v_qty_delta numeric := 0;
    v_status text;
BEGIN
    -- READ COMMITTED gives a fresh snapshot after obtaining a row lock.
    -- The same requirement applies to the existing 7B allocation controls.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION USING ERRCODE='P7311',
            MESSAGE='Inventory writes require READ COMMITTED isolation';
    END IF;

    IF NEW.movement_type = 'REVERSAL' THEN
        SELECT * INTO original FROM core.inventory_movements
        WHERE inventory_movement_id = NEW.reversal_of_movement_id
        FOR SHARE;
        IF NOT FOUND OR original.movement_type IN
             ('REVERSAL','TRANSFER_IN','TRANSFER_OUT') THEN
            RAISE EXCEPTION USING ERRCODE='P7310',
                MESSAGE='Reversal requires a non-transfer, non-reversal original movement';
        END IF;
        IF EXISTS (SELECT 1 FROM core.inventory_movements
                   WHERE reversal_of_movement_id=original.inventory_movement_id) THEN
            RAISE EXCEPTION USING ERRCODE='P7310',
                MESSAGE='Movement has already been reversed';
        END IF;
        IF NEW.product_id<>original.product_id OR
           NEW.warehouse_id<>original.warehouse_id OR
           NEW.movement_date<original.movement_date THEN
            RAISE EXCEPTION USING ERRCODE='P7310',
                MESSAGE='Reversal product, warehouse or date does not match original';
        END IF;
        NEW.purchase_order_item_id := original.purchase_order_item_id;
        NEW.sales_order_item_id := original.sales_order_item_id;
        NEW.quantity_change := -original.quantity_change;
    END IF;

    -- A zero balance is seeded once. The unique product/warehouse constraint
    -- serialises simultaneous initial receipts; both events then use row locks.
    INSERT INTO core.inventory_balances(product_id,warehouse_id)
    VALUES(NEW.product_id,NEW.warehouse_id)
    ON CONFLICT (product_id,warehouse_id) DO NOTHING;

    SELECT * INTO STRICT b FROM core.inventory_balances
    WHERE product_id=NEW.product_id AND warehouse_id=NEW.warehouse_id
    FOR UPDATE;

    IF b.last_movement_at IS NOT NULL AND NEW.movement_date < b.last_movement_at THEN
        RAISE EXCEPTION USING ERRCODE='P7301',
            MESSAGE='Backdated inventory movement rejected';
    END IF;

    -- Business document consistency: protect the linked line from concurrent
    -- quantity modifications while the inventory movement is recorded.
    IF NEW.movement_type IN ('SALES_ISSUE','CUSTOMER_RETURN') OR
       (NEW.movement_type='REVERSAL' AND original.movement_type IN
           ('SALES_ISSUE','CUSTOMER_RETURN')) THEN
        SELECT * INTO s FROM core.sales_order_items
        WHERE sales_order_item_id=NEW.sales_order_item_id FOR UPDATE;
        IF NOT FOUND OR s.product_id<>NEW.product_id OR
           (s.warehouse_id IS NOT NULL AND s.warehouse_id<>NEW.warehouse_id) THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Movement does not match sales order product and warehouse';
        END IF;
        SELECT order_status,order_date INTO v_order_status,v_date
        FROM core.sales_orders WHERE sales_order_id=s.sales_order_id FOR SHARE;
        IF NOT FOUND OR v_order_status='CANCELLED' OR NEW.movement_date<v_date THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Sales movement cannot precede its order or use a cancelled order';
        END IF;
    END IF;

    IF NEW.movement_type IN ('PURCHASE_RECEIPT','SUPPLIER_RETURN') OR
       (NEW.movement_type='REVERSAL' AND original.movement_type IN
           ('PURCHASE_RECEIPT','SUPPLIER_RETURN')) THEN
        SELECT * INTO p FROM core.purchase_order_items
        WHERE purchase_order_item_id=NEW.purchase_order_item_id FOR UPDATE;
        IF NOT FOUND OR p.product_id IS DISTINCT FROM NEW.product_id OR
           p.item_type<>'INVENTORY' THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Movement does not match an inventory purchase order item';
        END IF;
        SELECT warehouse_id,order_date,purchase_status
        INTO v_order_warehouse,v_date,v_order_status
        FROM core.purchase_orders WHERE purchase_order_id=p.purchase_order_id
        FOR SHARE;
        IF NOT FOUND OR (v_order_warehouse IS NOT NULL AND
                         v_order_warehouse<>NEW.warehouse_id) OR
           v_order_status='CANCELLED' OR NEW.movement_date<v_date THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Purchase movement cannot precede or contradict its order';
        END IF;
    END IF;

    -- Carrying values for outward issues use exact GBP inventory value,
    -- never a rounded analytical unit cost. Exhausting stock removes ALL value.
    IF NEW.movement_type = 'REVERSAL' THEN
        v_value := -original.total_cost_gbp;
    ELSIF NEW.quantity_change < 0 THEN
        IF b.quantity_on_hand=0 OR -NEW.quantity_change>b.quantity_on_hand THEN
            RAISE EXCEPTION USING ERRCODE='P7304',
                MESSAGE='Insufficient inventory for outward movement';
        END IF;
        IF b.quantity_on_hand + NEW.quantity_change=0 THEN
            v_value := -b.inventory_value_gbp;
        ELSE
            v_value := -ROUND(
                b.inventory_value_gbp*(-NEW.quantity_change)/b.quantity_on_hand,2);
        END IF;
    ELSIF NEW.movement_type='CUSTOMER_RETURN' THEN
        SELECT coalesce(sum(-quantity_change),0),
               coalesce(sum(-total_cost_gbp),0)
        INTO v_issued,v_issued_cost
        FROM core.inventory_movements
        WHERE sales_order_item_id=NEW.sales_order_item_id
          AND movement_type='SALES_ISSUE';
        SELECT coalesce(sum(quantity_change),0) INTO v_returned
        FROM core.inventory_movements
        WHERE sales_order_item_id=NEW.sales_order_item_id
          AND movement_type='CUSTOMER_RETURN';
        -- Historical sales issues reversed by subsequent reversal rows
        -- are excluded from the remaining returnable quantity and COGS.
        SELECT v_issued - coalesce(sum(r.quantity_change),0),
               v_issued_cost - coalesce(sum(r.total_cost_gbp),0)
        INTO v_issued,v_issued_cost
        FROM core.inventory_movements r
        JOIN core.inventory_movements o
          ON o.inventory_movement_id=r.reversal_of_movement_id
        WHERE r.movement_type='REVERSAL' AND o.movement_type='SALES_ISSUE'
          AND o.sales_order_item_id=NEW.sales_order_item_id;
        SELECT v_returned+coalesce(sum(r.quantity_change),0)
        INTO v_returned FROM core.inventory_movements r
        JOIN core.inventory_movements o
          ON o.inventory_movement_id=r.reversal_of_movement_id
        WHERE r.movement_type='REVERSAL' AND o.movement_type='CUSTOMER_RETURN'
          AND o.sales_order_item_id=NEW.sales_order_item_id;
        IF v_issued<=0 OR NEW.quantity_change>v_issued-v_returned THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Customer return exceeds net original sales issues';
        END IF;
        v_value := ROUND(v_issued_cost*NEW.quantity_change/v_issued,2);
    ELSIF NEW.movement_type='TRANSFER_IN' THEN
        -- A transfer-in must follow the transfer-out in the same transaction;
        -- pair consistency is also checked by a deferred constraint trigger.
        SELECT -total_cost_gbp INTO v_value
        FROM core.inventory_movements
        WHERE transfer_reference=NEW.transfer_reference
          AND movement_type='TRANSFER_OUT';
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE='P7309',
                MESSAGE='Transfer-in requires an existing outbound leg';
        END IF;
    ELSE
        -- Opening, receipt and positive adjustments carry explicit cost.
        v_value := NEW.total_cost_gbp;
    END IF;

    -- Validate the source business quantity limits. Historical fulfilled /
    -- received counts stay unchanged for physical customer/supplier returns.
    IF NEW.movement_type='SALES_ISSUE' THEN
        IF s.quantity_fulfilled+(-NEW.quantity_change)+s.quantity_cancelled
            >s.quantity_ordered THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Sales issue exceeds unfulfilled order quantity';
        END IF;
        v_qty_delta := -NEW.quantity_change;
    ELSIF NEW.movement_type='PURCHASE_RECEIPT' THEN
        IF p.quantity_received+NEW.quantity_change+p.quantity_cancelled
            >p.quantity_ordered THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Purchase receipt exceeds unreceived order quantity';
        END IF;
        v_qty_delta := NEW.quantity_change;
    ELSIF NEW.movement_type='REVERSAL' THEN
        IF original.movement_type='SALES_ISSUE' THEN
            IF (SELECT coalesce(sum(-quantity_change),0) FROM core.inventory_movements
                WHERE sales_order_item_id=NEW.sales_order_item_id
                  AND movement_type='SALES_ISSUE')
               - (SELECT coalesce(sum(r.quantity_change),0) FROM core.inventory_movements r
                  JOIN core.inventory_movements o
                    ON o.inventory_movement_id=r.reversal_of_movement_id
                  WHERE r.movement_type='REVERSAL'
                    AND o.movement_type='SALES_ISSUE'
                    AND o.sales_order_item_id=NEW.sales_order_item_id)
               - (-original.quantity_change)
               < (SELECT coalesce(sum(quantity_change),0) FROM core.inventory_movements
                  WHERE sales_order_item_id=NEW.sales_order_item_id
                    AND movement_type='CUSTOMER_RETURN')
                 + (SELECT coalesce(sum(r.quantity_change),0) FROM core.inventory_movements r
                    JOIN core.inventory_movements o
                      ON o.inventory_movement_id=r.reversal_of_movement_id
                    WHERE r.movement_type='REVERSAL'
                      AND o.movement_type='CUSTOMER_RETURN'
                      AND o.sales_order_item_id=NEW.sales_order_item_id)
            THEN
                RAISE EXCEPTION USING ERRCODE='P7306',
                    MESSAGE='Cannot reverse an issue already covered by customer returns';
            END IF;
            v_qty_delta := -NEW.quantity_change;
            IF s.quantity_fulfilled+v_qty_delta < 0 THEN
                RAISE EXCEPTION USING ERRCODE='P7306',
                    MESSAGE='Reversal would make sales fulfilled quantity negative';
            END IF;
        ELSIF original.movement_type='PURCHASE_RECEIPT' THEN
            IF (SELECT coalesce(sum(quantity_change),0) FROM core.inventory_movements
                WHERE purchase_order_item_id=NEW.purchase_order_item_id
                  AND movement_type='PURCHASE_RECEIPT')
               + (SELECT coalesce(sum(r.quantity_change),0) FROM core.inventory_movements r
                  JOIN core.inventory_movements o
                    ON o.inventory_movement_id=r.reversal_of_movement_id
                  WHERE r.movement_type='REVERSAL'
                    AND o.movement_type='PURCHASE_RECEIPT'
                    AND o.purchase_order_item_id=NEW.purchase_order_item_id)
               - original.quantity_change
               < (SELECT coalesce(sum(-quantity_change),0) FROM core.inventory_movements
                  WHERE purchase_order_item_id=NEW.purchase_order_item_id
                    AND movement_type='SUPPLIER_RETURN')
                 - (SELECT coalesce(sum(-r.quantity_change),0) FROM core.inventory_movements r
                    JOIN core.inventory_movements o
                      ON o.inventory_movement_id=r.reversal_of_movement_id
                    WHERE r.movement_type='REVERSAL'
                      AND o.movement_type='SUPPLIER_RETURN'
                      AND o.purchase_order_item_id=NEW.purchase_order_item_id)
            THEN
                RAISE EXCEPTION USING ERRCODE='P7306',
                    MESSAGE='Cannot reverse a receipt already covered by supplier returns';
            END IF;
            v_qty_delta := NEW.quantity_change;
            IF p.quantity_received+v_qty_delta < 0 THEN
                RAISE EXCEPTION USING ERRCODE='P7306',
                    MESSAGE='Reversal would make purchase received quantity negative';
            END IF;
        END IF;
    END IF;

    IF NEW.movement_type='SUPPLIER_RETURN' THEN
        SELECT coalesce(sum(quantity_change),0) INTO v_received
        FROM core.inventory_movements
        WHERE purchase_order_item_id=NEW.purchase_order_item_id
          AND movement_type='PURCHASE_RECEIPT';
        SELECT v_received+coalesce(sum(r.quantity_change),0) INTO v_received
        FROM core.inventory_movements r
        JOIN core.inventory_movements o
          ON o.inventory_movement_id=r.reversal_of_movement_id
        WHERE r.movement_type='REVERSAL'
          AND o.movement_type='PURCHASE_RECEIPT'
          AND o.purchase_order_item_id=NEW.purchase_order_item_id;
        SELECT coalesce(sum(-quantity_change),0) INTO v_sent_back
        FROM core.inventory_movements
        WHERE purchase_order_item_id=NEW.purchase_order_item_id
          AND movement_type='SUPPLIER_RETURN';
        SELECT v_sent_back-coalesce(sum(r.quantity_change),0) INTO v_sent_back
        FROM core.inventory_movements r
        JOIN core.inventory_movements o
          ON o.inventory_movement_id=r.reversal_of_movement_id
        WHERE r.movement_type='REVERSAL'
          AND o.movement_type='SUPPLIER_RETURN'
          AND o.purchase_order_item_id=NEW.purchase_order_item_id;
        IF -NEW.quantity_change>v_received-v_sent_back THEN
            RAISE EXCEPTION USING ERRCODE='P7306',
                MESSAGE='Supplier return exceeds received quantity';
        END IF;
    END IF;

    IF NEW.movement_type='OPENING_BALANCE' AND
       (b.quantity_on_hand<>0 OR b.inventory_value_gbp<>0 OR
        EXISTS(SELECT 1 FROM core.inventory_movements
               WHERE product_id=NEW.product_id AND warehouse_id=NEW.warehouse_id)) THEN
        RAISE EXCEPTION USING ERRCODE='P7306',
            MESSAGE='Opening balance requires no previous inventory movements';
    END IF;

    v_after_qty := b.quantity_on_hand+NEW.quantity_change;
    v_after_val := b.inventory_value_gbp+v_value;
    IF v_after_qty<0 OR v_after_qty<b.quantity_reserved THEN
        RAISE EXCEPTION USING ERRCODE='P7304',
            MESSAGE='Insufficient unreserved stock';
    END IF;
    IF v_after_val<0 OR
       (v_after_qty=0 AND v_after_val<>0) THEN
        RAISE EXCEPTION USING ERRCODE='P7305',
            MESSAGE='Inventory carrying value would become invalid';
    END IF;

    NEW.quantity_before := b.quantity_on_hand;
    NEW.average_cost_before_gbp := b.average_unit_cost_gbp;
    NEW.average_cost_after_gbp := CASE WHEN v_after_qty>0
        THEN ROUND(v_after_val/v_after_qty,4) ELSE 0 END;
    NEW.total_cost_gbp := v_value;
    NEW.unit_cost_gbp := ROUND(ABS(v_value/NEW.quantity_change),4);

    UPDATE core.inventory_balances
       SET quantity_on_hand=v_after_qty,
           inventory_value_gbp=v_after_val,
           average_unit_cost_gbp=NEW.average_cost_after_gbp,
           last_movement_at=NEW.movement_date
     WHERE inventory_balance_id=b.inventory_balance_id;

    -- Update fulfilled/received counts only for events that actually issue
    -- or receive inventory and reversals of those same events.
    IF (NEW.movement_type='SALES_ISSUE' OR
        (NEW.movement_type='REVERSAL' AND original.movement_type='SALES_ISSUE')) THEN
        UPDATE core.sales_order_items
           SET quantity_fulfilled=quantity_fulfilled+v_qty_delta,
               warehouse_id=NEW.warehouse_id,
               line_status=CASE
                 WHEN quantity_fulfilled+v_qty_delta=0 AND quantity_cancelled=0
                    THEN 'PENDING'
                 WHEN quantity_fulfilled+v_qty_delta=0 AND
                      quantity_cancelled=quantity_ordered THEN 'CANCELLED'
                 WHEN quantity_fulfilled+v_qty_delta=0 THEN 'PARTIALLY_CANCELLED'
                 WHEN quantity_fulfilled+v_qty_delta+quantity_cancelled<quantity_ordered
                    THEN 'PARTIALLY_FULFILLED'
                 WHEN quantity_cancelled=0 THEN 'FULFILLED'
                 ELSE 'CLOSED' END
         WHERE sales_order_item_id=NEW.sales_order_item_id;
    END IF;

    IF (NEW.movement_type='PURCHASE_RECEIPT' OR
        (NEW.movement_type='REVERSAL' AND original.movement_type='PURCHASE_RECEIPT')) THEN
        UPDATE core.purchase_order_items
           SET quantity_received=quantity_received+v_qty_delta,
               line_status=CASE
                 WHEN quantity_received+v_qty_delta=0 AND quantity_cancelled=0
                    THEN 'PENDING'
                 WHEN quantity_received+v_qty_delta=0 AND
                      quantity_cancelled=quantity_ordered THEN 'CANCELLED'
                 WHEN quantity_received+v_qty_delta=0 THEN 'PARTIALLY_CANCELLED'
                 WHEN quantity_received+v_qty_delta+quantity_cancelled<quantity_ordered
                    THEN 'PARTIALLY_RECEIVED'
                 WHEN quantity_cancelled=0 THEN 'RECEIVED'
                 ELSE 'CLOSED' END
         WHERE purchase_order_item_id=NEW.purchase_order_item_id;
    END IF;

    RETURN NEW;
END;
$fn$;

-- PostgreSQL CHECK constraints are evaluated after BEFORE triggers.
-- The WHEN clause avoids preempting the existing invalid-direction test.
DROP TRIGGER IF EXISTS trg_inv_prepare_movement ON core.inventory_movements;
CREATE TRIGGER trg_inv_prepare_movement
BEFORE INSERT ON core.inventory_movements
FOR EACH ROW
WHEN (
    (NEW.movement_type IN
       ('OPENING_BALANCE','PURCHASE_RECEIPT','CUSTOMER_RETURN',
        'TRANSFER_IN','ADJUSTMENT_IN') AND NEW.quantity_change>0)
 OR (NEW.movement_type IN
       ('SALES_ISSUE','SUPPLIER_RETURN','TRANSFER_OUT',
        'ADJUSTMENT_OUT','WRITE_OFF') AND NEW.quantity_change<0)
 OR (NEW.movement_type='REVERSAL' AND NEW.reversal_of_movement_id IS NOT NULL
     AND NEW.quantity_change<>0)
)
EXECUTE FUNCTION core.fn_inv_prepare_movement();

-- A transfer must have EXACTLY one OUT and one IN leg, matched on product,
-- warehouse direction, signed quantity, and exact GBP carrying value.
-- Checked at COMMIT (or SET CONSTRAINTS ... IMMEDIATE).
CREATE OR REPLACE FUNCTION core.fn_inv_check_transfer_pair()
RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE
    n bigint;
    valid_pairs bigint;
BEGIN
    SELECT count(*) INTO n FROM core.inventory_movements
    WHERE transfer_reference=NEW.transfer_reference
      AND movement_type IN ('TRANSFER_IN','TRANSFER_OUT');

    SELECT count(*) INTO valid_pairs
    FROM core.inventory_movements out_leg
    JOIN core.inventory_movements in_leg
      ON in_leg.transfer_reference=out_leg.transfer_reference
     AND in_leg.movement_type='TRANSFER_IN'
    WHERE out_leg.transfer_reference=NEW.transfer_reference
      AND out_leg.movement_type='TRANSFER_OUT'
      AND out_leg.product_id=in_leg.product_id
      AND out_leg.warehouse_id=in_leg.related_warehouse_id
      AND out_leg.related_warehouse_id=in_leg.warehouse_id
      AND out_leg.quantity_change=-in_leg.quantity_change
      AND out_leg.total_cost_gbp=-in_leg.total_cost_gbp;

    IF n<>2 OR valid_pairs<>1 THEN
        RAISE EXCEPTION USING ERRCODE='P7309',
            MESSAGE='Warehouse transfer requires one exactly matched outbound and inbound leg';
    END IF;
    RETURN NULL;
END;
$fn$;

DROP TRIGGER IF EXISTS trg_inv_transfer_pair ON core.inventory_movements;
CREATE CONSTRAINT TRIGGER trg_inv_transfer_pair
AFTER INSERT ON core.inventory_movements
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW
WHEN (NEW.movement_type IN ('TRANSFER_IN','TRANSFER_OUT'))
EXECUTE FUNCTION core.fn_inv_check_transfer_pair();

-- Controlled single-event entry; snapshot values are populated by trigger.
-- Positive receipts/openings/adjustments supply their actual total GBP cost.
-- Outbound events, customer returns, transfers and reversals compute it.
CREATE OR REPLACE PROCEDURE core.sp_record_inventory_movement(
    p_reference varchar, p_product_id bigint, p_warehouse_id bigint,
    p_type varchar, p_date timestamptz, p_qty numeric,
    p_total_cost_gbp numeric DEFAULT 0,
    p_sales_order_item_id bigint DEFAULT NULL,
    p_purchase_order_item_id bigint DEFAULT NULL,
    p_reversal_of_movement_id bigint DEFAULT NULL,
    p_reason text DEFAULT NULL,
    p_data_origin varchar DEFAULT 'SYNTHETIC'
) LANGUAGE plpgsql AS $proc$
BEGIN
    INSERT INTO core.inventory_movements(
        movement_reference,product_id,warehouse_id,movement_type,
        movement_date,quantity_change,unit_cost_gbp,total_cost_gbp,
        quantity_before,average_cost_before_gbp,average_cost_after_gbp,
        sales_order_item_id,purchase_order_item_id,reversal_of_movement_id,
        movement_reason,data_origin)
    VALUES(p_reference,p_product_id,p_warehouse_id,p_type,
           p_date,p_qty,0,coalesce(p_total_cost_gbp,0),0,0,0,
           p_sales_order_item_id,p_purchase_order_item_id,
           p_reversal_of_movement_id,p_reason,p_data_origin);
END;
$proc$;

-- Canonical product/warehouse lock ordering prevents opposite-direction
-- transfers deadlocking on the pair of inventory balance rows.
CREATE OR REPLACE PROCEDURE core.sp_transfer_inventory(
    p_transfer_reference varchar, p_product_id bigint,
    p_from_warehouse_id bigint, p_to_warehouse_id bigint,
    p_quantity numeric, p_transfer_date timestamptz,
    p_data_origin varchar DEFAULT 'SYNTHETIC'
) LANGUAGE plpgsql AS $proc$
DECLARE
    v_b record;
    v_cost numeric;
BEGIN
    IF p_from_warehouse_id=p_to_warehouse_id OR p_quantity<=0 OR
       p_transfer_reference IS NULL OR btrim(p_transfer_reference)='' THEN
        RAISE EXCEPTION USING ERRCODE='P7309',MESSAGE='Invalid transfer parameters';
    END IF;

    -- Ensure both balances exist, then lock them in deterministic key order.
    INSERT INTO core.inventory_balances(product_id,warehouse_id)
    SELECT p_product_id,warehouse_id
    FROM (VALUES(p_from_warehouse_id),(p_to_warehouse_id)) AS w(warehouse_id)
    ORDER BY warehouse_id
    ON CONFLICT (product_id,warehouse_id) DO NOTHING;

    FOR v_b IN
        SELECT inventory_balance_id FROM core.inventory_balances
        WHERE product_id=p_product_id
          AND warehouse_id IN(p_from_warehouse_id,p_to_warehouse_id)
        ORDER BY product_id,warehouse_id
        FOR UPDATE
    LOOP NULL; END LOOP;

    IF EXISTS (SELECT 1 FROM core.inventory_movements
               WHERE transfer_reference=p_transfer_reference) THEN
        RAISE EXCEPTION USING ERRCODE='P7309',
            MESSAGE='Transfer reference already used';
    END IF;

    INSERT INTO core.inventory_movements(
        movement_reference,product_id,warehouse_id,movement_type,
        movement_date,quantity_change,unit_cost_gbp,total_cost_gbp,
        quantity_before,average_cost_before_gbp,average_cost_after_gbp,
        related_warehouse_id,transfer_reference,data_origin)
    VALUES(p_transfer_reference||'-OUT',p_product_id,p_from_warehouse_id,
           'TRANSFER_OUT',p_transfer_date,-p_quantity,0,0,0,0,0,
           p_to_warehouse_id,p_transfer_reference,p_data_origin)
    RETURNING -total_cost_gbp INTO v_cost;

    INSERT INTO core.inventory_movements(
        movement_reference,product_id,warehouse_id,movement_type,
        movement_date,quantity_change,unit_cost_gbp,total_cost_gbp,
        quantity_before,average_cost_before_gbp,average_cost_after_gbp,
        related_warehouse_id,transfer_reference,data_origin)
    VALUES(p_transfer_reference||'-IN',p_product_id,p_to_warehouse_id,
           'TRANSFER_IN',p_transfer_date,p_quantity,0,v_cost,0,0,0,
           p_from_warehouse_id,p_transfer_reference,p_data_origin);
END;
$proc$;

-- Reservation (+) / release (-); atomically restrict to available stock.
CREATE OR REPLACE PROCEDURE core.sp_adjust_inventory_reservation(
    p_product_id bigint,p_warehouse_id bigint,p_delta numeric
) LANGUAGE plpgsql AS $proc$
BEGIN
    IF p_delta IS NULL OR p_delta=0 THEN
        RAISE EXCEPTION USING ERRCODE='P7304',MESSAGE='Reservation delta must be nonzero';
    END IF;
    UPDATE core.inventory_balances
       SET quantity_reserved=quantity_reserved+p_delta
     WHERE product_id=p_product_id AND warehouse_id=p_warehouse_id
       AND quantity_reserved+p_delta BETWEEN 0 AND quantity_on_hand;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='P7304',
            MESSAGE='Insufficient unreserved stock or invalid reservation release';
    END IF;
END;
$proc$;

-- Read-only reconciliation: movement quantities and GBP carrying values
-- must equal the current balance at each product/warehouse grain.
CREATE OR REPLACE VIEW analytics.vw_inventory_reconciliation AS
WITH ledger AS (
    SELECT product_id,warehouse_id,
           SUM(quantity_change) AS movement_quantity,
           SUM(total_cost_gbp) AS movement_value_gbp,
           count(*) AS movement_count
      FROM core.inventory_movements
     GROUP BY product_id,warehouse_id
), grain AS (
    SELECT product_id,warehouse_id FROM core.inventory_balances
    UNION
    SELECT product_id,warehouse_id FROM ledger
)
SELECT g.product_id,g.warehouse_id,
       coalesce(b.quantity_on_hand,0) AS balance_quantity,
       coalesce(l.movement_quantity,0) AS ledger_quantity,
       coalesce(b.inventory_value_gbp,0) AS balance_value_gbp,
       coalesce(l.movement_value_gbp,0) AS ledger_value_gbp,
       coalesce(l.movement_count,0) AS movement_count,
       CASE WHEN coalesce(b.quantity_on_hand,0)=coalesce(l.movement_quantity,0)
             AND coalesce(b.inventory_value_gbp,0)=coalesce(l.movement_value_gbp,0)
            THEN 'PASS' ELSE 'FAIL' END AS reconciliation_status
  FROM grain g
  LEFT JOIN core.inventory_balances b USING(product_id,warehouse_id)
  LEFT JOIN ledger l USING(product_id,warehouse_id);

COMMIT;

-- Optional read-only inspection after installation:
SELECT proname,prokind FROM pg_proc
WHERE pronamespace='core'::regnamespace AND proname LIKE '%inv%'
ORDER BY proname;
