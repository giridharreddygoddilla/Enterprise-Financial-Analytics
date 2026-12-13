-- Phase 7D: banking controls. PostgreSQL 15+. Run on finance_analytics.
BEGIN;
CREATE OR REPLACE FUNCTION core.fn_bank_transaction_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a core.bank_accounts%ROWTYPE;
BEGIN
 IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7401',MESSAGE='Bank transactions are immutable'; END IF;
 IF NEW.amount=0 THEN RETURN NEW; END IF; -- preserve named local CHECK
 SELECT * INTO a FROM core.bank_accounts WHERE bank_account_id=NEW.bank_account_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P7402',MESSAGE='Bank account missing'; END IF;
 IF NEW.currency_code<>a.currency_code OR NEW.transaction_date<a.opening_balance_date OR NEW.transaction_date>a.closed_date THEN RAISE EXCEPTION USING ERRCODE='P7402',MESSAGE='Invalid bank currency or date'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_bank_transaction_guard ON core.bank_transactions;
CREATE TRIGGER trg_bank_transaction_guard BEFORE INSERT OR UPDATE OR DELETE ON core.bank_transactions FOR EACH ROW EXECUTE FUNCTION core.fn_bank_transaction_guard();
CREATE OR REPLACE FUNCTION core.fn_bank_transfer_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a core.bank_accounts%ROWTYPE; b core.bank_accounts%ROWTYPE; x core.bank_transactions%ROWTYPE; y core.bank_transactions%ROWTYPE;
BEGIN
 IF TG_OP<>'INSERT' THEN IF OLD.transfer_status IN ('POSTED','COMPLETED') THEN RAISE EXCEPTION USING ERRCODE='P7403',MESSAGE='Posted transfer immutable'; END IF; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.from_bank_account_id=NEW.to_bank_account_id THEN RETURN NEW; END IF;
 PERFORM 1 FROM core.bank_accounts WHERE bank_account_id IN (NEW.from_bank_account_id,NEW.to_bank_account_id) ORDER BY bank_account_id FOR UPDATE;
 SELECT * INTO a FROM core.bank_accounts WHERE bank_account_id=NEW.from_bank_account_id;
 SELECT * INTO b FROM core.bank_accounts WHERE bank_account_id=NEW.to_bank_account_id;
 IF a.bank_account_id IS NULL OR b.bank_account_id IS NULL OR a.currency_code<>NEW.from_currency_code OR b.currency_code<>NEW.to_currency_code OR NEW.transfer_date<a.opening_balance_date OR NEW.transfer_date<b.opening_balance_date OR NEW.transfer_date>a.closed_date OR NEW.transfer_date>b.closed_date THEN RAISE EXCEPTION USING ERRCODE='P7402',MESSAGE='Invalid transfer account'; END IF;
 IF NEW.transfer_status IN ('POSTED','COMPLETED') THEN
 SELECT * INTO x FROM core.bank_transactions WHERE bank_transaction_id=NEW.outgoing_bank_transaction_id;
 SELECT * INTO y FROM core.bank_transactions WHERE bank_transaction_id=NEW.incoming_bank_transaction_id;
 IF x.bank_transaction_id IS NULL OR y.bank_transaction_id IS NULL OR x.bank_account_id<>a.bank_account_id OR y.bank_account_id<>b.bank_account_id OR x.amount<>-NEW.amount_sent OR y.amount<>NEW.amount_received OR x.amount_gbp<>-NEW.sent_value_gbp OR y.amount_gbp<>NEW.received_value_gbp OR x.transaction_date<>NEW.transfer_date OR y.transaction_date<>NEW.transfer_date OR NEW.transfer_fee<>0 OR NEW.fee_value_gbp<>0 THEN RAISE EXCEPTION USING ERRCODE='P7404',MESSAGE='Transfer legs invalid; fee-bearing transfers not supported'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_bank_transfer_guard ON core.bank_transfers;
CREATE TRIGGER trg_bank_transfer_guard BEFORE INSERT OR UPDATE OR DELETE ON core.bank_transfers FOR EACH ROW EXECUTE FUNCTION core.fn_bank_transfer_guard();
CREATE OR REPLACE PROCEDURE core.sp_post_bank_transfer(p_id bigint) LANGUAGE plpgsql AS $$
DECLARE t core.bank_transfers%ROWTYPE; x bigint; y bigint;
BEGIN
 SELECT * INTO t FROM core.bank_transfers WHERE bank_transfer_id=p_id FOR UPDATE;
 IF NOT FOUND OR t.transfer_status<>'APPROVED' OR t.from_currency_code<>'GBP' OR t.to_currency_code<>'GBP' OR t.transfer_fee<>0 OR t.fee_value_gbp<>0 THEN RAISE EXCEPTION USING ERRCODE='P7404',MESSAGE='Only approved fee-free GBP transfers supported by procedure'; END IF;
 PERFORM 1 FROM core.bank_accounts WHERE bank_account_id IN(t.from_bank_account_id,t.to_bank_account_id) ORDER BY bank_account_id FOR UPDATE;
 INSERT INTO core.bank_transactions(bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin) VALUES(t.from_bank_account_id,t.transfer_reference||'-OUT',t.transfer_date,'TRANSFER_OUT',-t.amount_sent,'SYNTHETIC') RETURNING bank_transaction_id INTO x;
 INSERT INTO core.bank_transactions(bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin) VALUES(t.to_bank_account_id,t.transfer_reference||'-IN',t.transfer_date,'TRANSFER_IN',t.amount_received,'SYNTHETIC') RETURNING bank_transaction_id INTO y;
 UPDATE core.bank_transfers SET outgoing_bank_transaction_id=x,incoming_bank_transaction_id=y,transfer_status='COMPLETED',posted_at=clock_timestamp(),completed_at=clock_timestamp() WHERE bank_transfer_id=p_id;
END $$;
CREATE OR REPLACE FUNCTION core.fn_bank_reconciliation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p core.fiscal_periods%ROWTYPE;
BEGIN
 IF TG_OP<>'INSERT' THEN IF OLD.reconciliation_status='CLOSED' THEN RAISE EXCEPTION USING ERRCODE='P7405',MESSAGE='Closed reconciliation immutable'; END IF; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 SELECT * INTO p FROM core.fiscal_periods WHERE fiscal_period_id=NEW.fiscal_period_id;
 IF FOUND AND (NEW.statement_start_date<>p.start_date OR NEW.statement_end_date<>p.end_date) THEN RAISE EXCEPTION USING ERRCODE='P7406',MESSAGE='Statement period mismatch'; END IF;
 IF NEW.reconciliation_status='CLOSED' AND NEW.statement_closing_balance+NEW.deposits_in_transit-NEW.outstanding_payments+NEW.bank_adjustments=NEW.ledger_closing_balance+NEW.ledger_adjustments THEN
 IF TG_OP='INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7406',MESSAGE='Review before closing'; END IF;
 IF OLD.reconciliation_status<>'REVIEWED' OR p.fiscal_period_id IS NULL OR NEW.reviewed_by_employee_id IS NULL OR NEW.reviewed_by_employee_id=NEW.prepared_by_employee_id OR NEW.bank_adjustments<>0 OR NEW.ledger_adjustments<>0 OR NEW.deposits_in_transit<>0 OR NEW.outstanding_payments<>0 OR EXISTS(SELECT 1 FROM core.bank_reconciliation_items i WHERE i.bank_reconciliation_id=NEW.bank_reconciliation_id AND (i.matching_status<>'MATCHED' OR i.item_type<>'MATCHED_TRANSACTION' OR i.bank_amount IS DISTINCT FROM i.ledger_amount)) THEN RAISE EXCEPTION USING ERRCODE='P7406',MESSAGE='Closure requires reviewed, fully matched reconciliation without adjustments'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_bank_reconciliation_guard ON core.bank_reconciliations;
CREATE TRIGGER trg_bank_reconciliation_guard BEFORE INSERT OR UPDATE OR DELETE ON core.bank_reconciliations FOR EACH ROW EXECUTE FUNCTION core.fn_bank_reconciliation_guard();
CREATE OR REPLACE FUNCTION core.fn_bank_match_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r core.bank_reconciliations%ROWTYPE; b core.bank_transactions%ROWTYPE; l core.journal_entry_lines%ROWTYPE; j core.journal_entries%ROWTYPE; used numeric; cap numeric;
BEGIN
 IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='P7407',MESSAGE='Delete and recreate draft match'; END IF;
 IF TG_OP='DELETE' THEN SELECT * INTO r FROM core.bank_reconciliations WHERE bank_reconciliation_id=OLD.bank_reconciliation_id FOR UPDATE; IF r.reconciliation_status<>'DRAFT' THEN RAISE EXCEPTION USING ERRCODE='P7405',MESSAGE='Non-draft match immutable'; END IF; RETURN OLD; END IF;
 IF NEW.bank_transaction_id IS NULL AND NEW.journal_entry_line_id IS NULL THEN RETURN NEW; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION USING ERRCODE='P7407',MESSAGE='Use READ COMMITTED'; END IF;
 SELECT * INTO r FROM core.bank_reconciliations WHERE bank_reconciliation_id=NEW.bank_reconciliation_id FOR UPDATE;
 IF NOT FOUND OR r.reconciliation_status<>'DRAFT' THEN RAISE EXCEPTION USING ERRCODE='P7405',MESSAGE='Draft reconciliation required'; END IF;
 PERFORM 1 FROM core.bank_accounts WHERE bank_account_id=r.bank_account_id FOR UPDATE;
 IF NEW.bank_transaction_id IS NOT NULL THEN
 SELECT * INTO b FROM core.bank_transactions WHERE bank_transaction_id=NEW.bank_transaction_id;
 SELECT coalesce(sum(abs(i.bank_amount)),0) INTO used FROM core.bank_reconciliation_items i JOIN core.bank_reconciliations h USING(bank_reconciliation_id) WHERE i.bank_transaction_id=NEW.bank_transaction_id AND h.reconciliation_status<>'VOID';
 IF b.bank_transaction_id IS NULL OR b.bank_account_id<>r.bank_account_id OR b.transaction_date NOT BETWEEN r.statement_start_date AND r.statement_end_date OR NEW.bank_amount IS NULL OR sign(NEW.bank_amount)<>sign(b.amount) OR used+abs(NEW.bank_amount)>abs(b.amount) THEN RAISE EXCEPTION USING ERRCODE='P7408',MESSAGE='Invalid bank allocation'; END IF;
 END IF;
 IF NEW.journal_entry_line_id IS NOT NULL THEN
 SELECT * INTO l FROM core.journal_entry_lines WHERE journal_entry_line_id=NEW.journal_entry_line_id;
 SELECT * INTO j FROM core.journal_entries WHERE journal_entry_id=l.journal_entry_id;
 cap:=l.debit_amount-l.credit_amount;
 SELECT coalesce(sum(abs(i.ledger_amount)),0) INTO used FROM core.bank_reconciliation_items i JOIN core.bank_reconciliations h USING(bank_reconciliation_id) WHERE i.journal_entry_line_id=NEW.journal_entry_line_id AND h.reconciliation_status<>'VOID';
 IF l.journal_entry_line_id IS NULL OR l.bank_account_id IS DISTINCT FROM r.bank_account_id OR j.journal_status IS DISTINCT FROM 'POSTED' OR j.posting_date>r.statement_end_date OR NEW.ledger_amount IS NULL OR sign(NEW.ledger_amount)<>sign(cap) OR cap=0 OR used+abs(NEW.ledger_amount)>abs(cap) THEN RAISE EXCEPTION USING ERRCODE='P7408',MESSAGE='Invalid ledger allocation'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_bank_match_guard ON core.bank_reconciliation_items;
CREATE TRIGGER trg_bank_match_guard BEFORE INSERT OR UPDATE OR DELETE ON core.bank_reconciliation_items FOR EACH ROW EXECUTE FUNCTION core.fn_bank_match_guard();
CREATE OR REPLACE VIEW analytics.vw_bank_transaction_matching AS SELECT b.bank_transaction_id,b.bank_account_id,b.transaction_date,b.amount,coalesce(m.allocated,0) AS allocated_amount,b.amount-coalesce(m.allocated,0) AS unmatched_amount FROM core.bank_transactions b LEFT JOIN (SELECT i.bank_transaction_id,sum(i.bank_amount) allocated FROM core.bank_reconciliation_items i JOIN core.bank_reconciliations r USING(bank_reconciliation_id) WHERE r.reconciliation_status<>'VOID' GROUP BY i.bank_transaction_id) m USING(bank_transaction_id);
COMMIT;
