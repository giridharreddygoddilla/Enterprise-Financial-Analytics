-- Part 7B: AR/AP controls. Run once after 7A.
BEGIN;

CREATE FUNCTION core.fn_arap_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document is immutable'; END IF;
 RETURN NULL;
END $$;


CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.customer_invoices FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.customer_payments FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.customer_credit_notes FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.customer_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE FUNCTION core.fn_customer_invoice_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.customer_invoice_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.customer_invoice_id; END IF;
 FOR r IN SELECT document_status FROM core.customer_invoices WHERE customer_invoice_id IN(a,b) ORDER BY customer_invoice_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR UPDATE OR DELETE ON core.customer_invoice_items FOR EACH ROW EXECUTE FUNCTION core.fn_customer_invoice_line_guard();

CREATE FUNCTION core.fn_customer_credit_note_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.customer_credit_note_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.customer_credit_note_id; END IF;
 FOR r IN SELECT document_status FROM core.customer_credit_notes WHERE customer_credit_note_id IN(a,b) ORDER BY customer_credit_note_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR UPDATE OR DELETE ON core.customer_credit_note_items FOR EACH ROW EXECUTE FUNCTION core.fn_customer_credit_note_line_guard();

CREATE FUNCTION core.fn_customer_payment_allocations_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE src core.customer_payments%ROWTYPE; dst core.customer_invoices%ROWTYPE; orig core.customer_payment_allocations%ROWTYPE; used numeric; settled numeric;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Allocations are append-only'; END IF;
 IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7206', MESSAGE='Use READ COMMITTED for allocations'; END IF;
 SELECT * INTO src FROM core.customer_payments WHERE customer_payment_id=NEW.customer_payment_id FOR UPDATE;
 SELECT * INTO dst FROM core.customer_invoices WHERE customer_invoice_id=NEW.customer_invoice_id FOR UPDATE;
 IF src.customer_payment_id IS NULL OR dst.customer_invoice_id IS NULL OR src.document_status<>'POSTED' OR dst.document_status<>'POSTED' OR src.customer_id<>NEW.customer_id OR dst.customer_id<>NEW.customer_id OR src.currency_code<>NEW.currency_code OR dst.currency_code<>NEW.currency_code OR NEW.allocation_date<GREATEST(src.accounting_date,dst.accounting_date) THEN RAISE EXCEPTION USING ERRCODE='P7202', MESSAGE='Invalid allocation parents or date'; END IF;
 IF NEW.allocation_type='REVERSAL' THEN
 SELECT * INTO orig FROM core.customer_payment_allocations WHERE customer_payment_allocation_id=NEW.reversal_of_allocation_id;
 IF NOT FOUND OR orig.allocation_type<>'APPLICATION' OR orig.customer_payment_id<>NEW.customer_payment_id OR orig.customer_invoice_id<>NEW.customer_invoice_id OR orig.allocated_amount<>NEW.allocated_amount OR orig.allocation_date>NEW.allocation_date THEN RAISE EXCEPTION USING ERRCODE='P7203', MESSAGE='Invalid allocation reversal'; END IF;
 END IF;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.customer_payment_allocations WHERE customer_payment_id=NEW.customer_payment_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.customer_refunds WHERE customer_payment_id=NEW.customer_payment_id AND document_status='POSTED');
 IF used<0 OR used>src.amount THEN RAISE EXCEPTION USING ERRCODE='P7204', MESSAGE='Source allocation exceeds available amount'; END IF;
 SELECT (SELECT coalesce(sum(signed_amount),0) FROM core.customer_payment_allocations WHERE customer_invoice_id=NEW.customer_invoice_id)+(SELECT coalesce(sum(signed_amount),0) FROM core.customer_credit_note_allocations WHERE customer_invoice_id=NEW.customer_invoice_id) INTO settled;
 IF settled<0 OR settled>dst.total_amount THEN RAISE EXCEPTION USING ERRCODE='P7205', MESSAGE='Invoice settlement exceeds total'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR UPDATE OR DELETE ON core.customer_payment_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_customer_payment_allocations_guard();

CREATE FUNCTION core.fn_customer_credit_note_allocations_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE src core.customer_credit_notes%ROWTYPE; dst core.customer_invoices%ROWTYPE; orig core.customer_credit_note_allocations%ROWTYPE; used numeric; settled numeric;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Allocations are append-only'; END IF;
 IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7206', MESSAGE='Use READ COMMITTED for allocations'; END IF;
 SELECT * INTO src FROM core.customer_credit_notes WHERE customer_credit_note_id=NEW.customer_credit_note_id FOR UPDATE;
 SELECT * INTO dst FROM core.customer_invoices WHERE customer_invoice_id=NEW.customer_invoice_id FOR UPDATE;
 IF src.customer_credit_note_id IS NULL OR dst.customer_invoice_id IS NULL OR src.document_status<>'POSTED' OR dst.document_status<>'POSTED' OR src.customer_id<>NEW.customer_id OR dst.customer_id<>NEW.customer_id OR src.currency_code<>NEW.currency_code OR dst.currency_code<>NEW.currency_code OR NEW.allocation_date<GREATEST(src.accounting_date,dst.accounting_date) THEN RAISE EXCEPTION USING ERRCODE='P7202', MESSAGE='Invalid allocation parents or date'; END IF;
 IF NEW.allocation_type='REVERSAL' THEN
 SELECT * INTO orig FROM core.customer_credit_note_allocations WHERE customer_credit_note_allocation_id=NEW.reversal_of_allocation_id;
 IF NOT FOUND OR orig.allocation_type<>'APPLICATION' OR orig.customer_credit_note_id<>NEW.customer_credit_note_id OR orig.customer_invoice_id<>NEW.customer_invoice_id OR orig.allocated_amount<>NEW.allocated_amount OR orig.allocation_date>NEW.allocation_date THEN RAISE EXCEPTION USING ERRCODE='P7203', MESSAGE='Invalid allocation reversal'; END IF;
 END IF;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.customer_credit_note_allocations WHERE customer_credit_note_id=NEW.customer_credit_note_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.customer_refunds WHERE customer_credit_note_id=NEW.customer_credit_note_id AND document_status='POSTED');
 IF used<0 OR used>src.total_amount THEN RAISE EXCEPTION USING ERRCODE='P7204', MESSAGE='Source allocation exceeds available amount'; END IF;
 SELECT (SELECT coalesce(sum(signed_amount),0) FROM core.customer_payment_allocations WHERE customer_invoice_id=NEW.customer_invoice_id)+(SELECT coalesce(sum(signed_amount),0) FROM core.customer_credit_note_allocations WHERE customer_invoice_id=NEW.customer_invoice_id) INTO settled;
 IF settled<0 OR settled>dst.total_amount THEN RAISE EXCEPTION USING ERRCODE='P7205', MESSAGE='Invoice settlement exceeds total'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR UPDATE OR DELETE ON core.customer_credit_note_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_customer_credit_note_allocations_guard();

CREATE FUNCTION core.fn_customer_refund_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE lim numeric; used numeric; st text; pid bigint; cur char(3); dt date;
BEGIN
 IF NEW.document_status<>'POSTED' THEN RETURN NULL; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7206', MESSAGE='Use READ COMMITTED for refunds'; END IF;
 IF NEW.customer_payment_id IS NOT NULL THEN
 SELECT amount,document_status,customer_id,currency_code,accounting_date INTO lim,st,pid,cur,dt FROM core.customer_payments WHERE customer_payment_id=NEW.customer_payment_id FOR UPDATE;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.customer_payment_allocations WHERE customer_payment_id=NEW.customer_payment_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.customer_refunds WHERE customer_payment_id=NEW.customer_payment_id AND document_status='POSTED');
 ELSE
 SELECT total_amount,document_status,customer_id,currency_code,accounting_date INTO lim,st,pid,cur,dt FROM core.customer_credit_notes WHERE customer_credit_note_id=NEW.customer_credit_note_id FOR UPDATE;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.customer_credit_note_allocations WHERE customer_credit_note_id=NEW.customer_credit_note_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.customer_refunds WHERE customer_credit_note_id=NEW.customer_credit_note_id AND document_status='POSTED');
 END IF;
 IF lim IS NULL OR st<>'POSTED' OR pid<>NEW.customer_id OR cur<>NEW.currency_code OR NEW.accounting_date<dt THEN RAISE EXCEPTION USING ERRCODE='P7202', MESSAGE='Invalid refund source'; END IF;
 IF used>lim OR used<0 THEN RAISE EXCEPTION USING ERRCODE='P7204', MESSAGE='Refund exceeds available amount'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_refund_guard AFTER INSERT OR UPDATE ON core.customer_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_customer_refund_guard();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.supplier_invoices FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.supplier_payments FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.supplier_credit_notes FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE TRIGGER trg_arap_immutable AFTER UPDATE OR DELETE ON core.supplier_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();

CREATE FUNCTION core.fn_supplier_invoice_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.supplier_invoice_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.supplier_invoice_id; END IF;
 FOR r IN SELECT document_status FROM core.supplier_invoices WHERE supplier_invoice_id IN(a,b) ORDER BY supplier_invoice_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR UPDATE OR DELETE ON core.supplier_invoice_items FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_invoice_line_guard();

CREATE FUNCTION core.fn_supplier_credit_note_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.supplier_credit_note_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.supplier_credit_note_id; END IF;
 FOR r IN SELECT document_status FROM core.supplier_credit_notes WHERE supplier_credit_note_id IN(a,b) ORDER BY supplier_credit_note_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR UPDATE OR DELETE ON core.supplier_credit_note_items FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_credit_note_line_guard();

CREATE FUNCTION core.fn_supplier_payment_allocations_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE src core.supplier_payments%ROWTYPE; dst core.supplier_invoices%ROWTYPE; orig core.supplier_payment_allocations%ROWTYPE; used numeric; settled numeric;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Allocations are append-only'; END IF;
 IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7206', MESSAGE='Use READ COMMITTED for allocations'; END IF;
 SELECT * INTO src FROM core.supplier_payments WHERE supplier_payment_id=NEW.supplier_payment_id FOR UPDATE;
 SELECT * INTO dst FROM core.supplier_invoices WHERE supplier_invoice_id=NEW.supplier_invoice_id FOR UPDATE;
 IF src.supplier_payment_id IS NULL OR dst.supplier_invoice_id IS NULL OR src.document_status<>'POSTED' OR dst.document_status<>'POSTED' OR src.supplier_id<>NEW.supplier_id OR dst.supplier_id<>NEW.supplier_id OR src.currency_code<>NEW.currency_code OR dst.currency_code<>NEW.currency_code OR NEW.allocation_date<GREATEST(src.accounting_date,dst.accounting_date) THEN RAISE EXCEPTION USING ERRCODE='P7202', MESSAGE='Invalid allocation parents or date'; END IF;
 IF NEW.allocation_type='REVERSAL' THEN
 SELECT * INTO orig FROM core.supplier_payment_allocations WHERE supplier_payment_allocation_id=NEW.reversal_of_allocation_id;
 IF NOT FOUND OR orig.allocation_type<>'APPLICATION' OR orig.supplier_payment_id<>NEW.supplier_payment_id OR orig.supplier_invoice_id<>NEW.supplier_invoice_id OR orig.allocated_amount<>NEW.allocated_amount OR orig.allocation_date>NEW.allocation_date THEN RAISE EXCEPTION USING ERRCODE='P7203', MESSAGE='Invalid allocation reversal'; END IF;
 END IF;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.supplier_payment_allocations WHERE supplier_payment_id=NEW.supplier_payment_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.supplier_refunds WHERE supplier_payment_id=NEW.supplier_payment_id AND document_status='POSTED');
 IF used<0 OR used>src.amount THEN RAISE EXCEPTION USING ERRCODE='P7204', MESSAGE='Source allocation exceeds available amount'; END IF;
 SELECT (SELECT coalesce(sum(signed_amount),0) FROM core.supplier_payment_allocations WHERE supplier_invoice_id=NEW.supplier_invoice_id)+(SELECT coalesce(sum(signed_amount),0) FROM core.supplier_credit_note_allocations WHERE supplier_invoice_id=NEW.supplier_invoice_id) INTO settled;
 IF settled<0 OR settled>dst.total_amount THEN RAISE EXCEPTION USING ERRCODE='P7205', MESSAGE='Invoice settlement exceeds total'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR UPDATE OR DELETE ON core.supplier_payment_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_payment_allocations_guard();

CREATE FUNCTION core.fn_supplier_credit_note_allocations_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE src core.supplier_credit_notes%ROWTYPE; dst core.supplier_invoices%ROWTYPE; orig core.supplier_credit_note_allocations%ROWTYPE; used numeric; settled numeric;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Allocations are append-only'; END IF;
 IF current_setting('transaction_isolation') <> 'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7206', MESSAGE='Use READ COMMITTED for allocations'; END IF;
 SELECT * INTO src FROM core.supplier_credit_notes WHERE supplier_credit_note_id=NEW.supplier_credit_note_id FOR UPDATE;
 SELECT * INTO dst FROM core.supplier_invoices WHERE supplier_invoice_id=NEW.supplier_invoice_id FOR UPDATE;
 IF src.supplier_credit_note_id IS NULL OR dst.supplier_invoice_id IS NULL OR src.document_status<>'POSTED' OR dst.document_status<>'POSTED' OR src.supplier_id<>NEW.supplier_id OR dst.supplier_id<>NEW.supplier_id OR src.currency_code<>NEW.currency_code OR dst.currency_code<>NEW.currency_code OR NEW.allocation_date<GREATEST(src.accounting_date,dst.accounting_date) THEN RAISE EXCEPTION USING ERRCODE='P7202', MESSAGE='Invalid allocation parents or date'; END IF;
 IF NEW.allocation_type='REVERSAL' THEN
 SELECT * INTO orig FROM core.supplier_credit_note_allocations WHERE supplier_credit_note_allocation_id=NEW.reversal_of_allocation_id;
 IF NOT FOUND OR orig.allocation_type<>'APPLICATION' OR orig.supplier_credit_note_id<>NEW.supplier_credit_note_id OR orig.supplier_invoice_id<>NEW.supplier_invoice_id OR orig.allocated_amount<>NEW.allocated_amount OR orig.allocation_date>NEW.allocation_date THEN RAISE EXCEPTION USING ERRCODE='P7203', MESSAGE='Invalid allocation reversal'; END IF;
 END IF;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.supplier_credit_note_allocations WHERE supplier_credit_note_id=NEW.supplier_credit_note_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.supplier_refunds WHERE supplier_credit_note_id=NEW.supplier_credit_note_id AND document_status='POSTED');
 IF used<0 OR used>src.total_amount THEN RAISE EXCEPTION USING ERRCODE='P7204', MESSAGE='Source allocation exceeds available amount'; END IF;
 SELECT (SELECT coalesce(sum(signed_amount),0) FROM core.supplier_payment_allocations WHERE supplier_invoice_id=NEW.supplier_invoice_id)+(SELECT coalesce(sum(signed_amount),0) FROM core.supplier_credit_note_allocations WHERE supplier_invoice_id=NEW.supplier_invoice_id) INTO settled;
 IF settled<0 OR settled>dst.total_amount THEN RAISE EXCEPTION USING ERRCODE='P7205', MESSAGE='Invoice settlement exceeds total'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR UPDATE OR DELETE ON core.supplier_credit_note_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_credit_note_allocations_guard();

CREATE FUNCTION core.fn_supplier_refund_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE lim numeric; used numeric; st text; pid bigint; cur char(3); dt date;
BEGIN
 IF NEW.document_status<>'POSTED' THEN RETURN NULL; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7206', MESSAGE='Use READ COMMITTED for refunds'; END IF;
 IF NEW.supplier_payment_id IS NOT NULL THEN
 SELECT amount,document_status,supplier_id,currency_code,accounting_date INTO lim,st,pid,cur,dt FROM core.supplier_payments WHERE supplier_payment_id=NEW.supplier_payment_id FOR UPDATE;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.supplier_payment_allocations WHERE supplier_payment_id=NEW.supplier_payment_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.supplier_refunds WHERE supplier_payment_id=NEW.supplier_payment_id AND document_status='POSTED');
 ELSE
 SELECT total_amount,document_status,supplier_id,currency_code,accounting_date INTO lim,st,pid,cur,dt FROM core.supplier_credit_notes WHERE supplier_credit_note_id=NEW.supplier_credit_note_id FOR UPDATE;
 SELECT coalesce(sum(signed_amount),0) INTO used FROM core.supplier_credit_note_allocations WHERE supplier_credit_note_id=NEW.supplier_credit_note_id;
 used:=used+(SELECT coalesce(sum(amount),0) FROM core.supplier_refunds WHERE supplier_credit_note_id=NEW.supplier_credit_note_id AND document_status='POSTED');
 END IF;
 IF lim IS NULL OR st<>'POSTED' OR pid<>NEW.supplier_id OR cur<>NEW.currency_code OR NEW.accounting_date<dt THEN RAISE EXCEPTION USING ERRCODE='P7202', MESSAGE='Invalid refund source'; END IF;
 IF used>lim OR used<0 THEN RAISE EXCEPTION USING ERRCODE='P7204', MESSAGE='Refund exceeds available amount'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER trg_arap_refund_guard AFTER INSERT OR UPDATE ON core.supplier_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_refund_guard();

COMMIT;
