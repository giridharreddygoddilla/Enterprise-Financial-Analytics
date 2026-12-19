--
-- PostgreSQL database dump
--

\restrict Ixh3RISZymIPoKi3uATHvhH7q9LzUZYViaWgftCBOtDYsj4gmQl99a354nckeVE

-- Dumped from database version 18.7
-- Dumped by pg_dump version 18.7

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: analytics; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA analytics;


--
-- Name: SCHEMA analytics; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA analytics IS 'Analytical views, materialized views, reporting facts
and dimensions.';


--
-- Name: core; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA core;


--
-- Name: SCHEMA core; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA core IS 'Validated operational and financial relational tables.';


--
-- Name: staging; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA staging;


--
-- Name: SCHEMA staging; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA staging IS 'Raw source data, imported datasets and intermediate
data transformation tables.';


--
-- Name: btree_gist; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;


--
-- Name: EXTENSION btree_gist; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION btree_gist IS 'support for indexing common datatypes in GiST';


--
-- Name: pg_trgm; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;


--
-- Name: EXTENSION pg_trgm; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION pg_trgm IS 'text similarity measurement and index searching based on trigrams';


--
-- Name: fn_arap_immutable(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_arap_immutable() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF OLD.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document is immutable'; END IF;
 RETURN NULL;
END $$;


--
-- Name: fn_asset_loan_period(bigint, date); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_asset_loan_period(p bigint, d date) RETURNS void
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM core.fiscal_periods WHERE fiscal_period_id=p AND period_status='OPEN' AND d BETWEEN start_date AND end_date FOR SHARE) THEN RAISE EXCEPTION USING ERRCODE='P7501',MESSAGE='Posting requires an open fiscal period'; END IF;
END $$;


--
-- Name: fn_asset_post_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_asset_post_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a core.fixed_assets%ROWTYPE; o core.fixed_asset_transactions%ROWTYPE; g numeric; d numeric; i numeric; n bigint; last_date date;
BEGIN
 IF TG_OP<>'INSERT' THEN IF OLD.transaction_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7502',MESSAGE='Posted asset transaction immutable'; END IF; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.transaction_status<>'POSTED' THEN RETURN NEW; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Use READ COMMITTED'; END IF;
 SELECT * INTO STRICT a FROM core.fixed_assets WHERE asset_id=NEW.asset_id FOR UPDATE;
 PERFORM core.fn_asset_loan_period(NEW.fiscal_period_id,NEW.transaction_date);
 SELECT coalesce(sum(gross_cost_change_gbp),0),coalesce(sum(accumulated_depreciation_change_gbp),0),coalesce(sum(accumulated_impairment_change_gbp),0),count(*),max(transaction_date) INTO g,d,i,n,last_date FROM core.fixed_asset_transactions WHERE asset_id=NEW.asset_id AND transaction_status='POSTED';
 IF NEW.transaction_date<a.acquisition_date OR NEW.transaction_date<last_date THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Invalid asset chronology'; END IF;
 IF NEW.transaction_type IN ('OPENING_BALANCE','ACQUISITION') AND (n<>0 OR NEW.gross_cost_change_gbp<>a.capitalised_cost_gbp) THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Invalid initial asset cost'; END IF;
 IF n=0 AND NEW.transaction_type NOT IN ('OPENING_BALANCE','ACQUISITION') THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Initial asset event required'; END IF;
 IF NEW.transaction_type='DEPRECIATION' AND (a.depreciation_method='NONE' OR a.depreciation_start_date IS NULL OR NEW.transaction_date<a.depreciation_start_date OR g-d-i-NEW.accumulated_depreciation_change_gbp<a.residual_value_gbp) THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Invalid depreciation'; END IF;
 IF NEW.transaction_type='REVERSAL' THEN
 SELECT * INTO STRICT o FROM core.fixed_asset_transactions WHERE asset_transaction_id=NEW.reversal_of_transaction_id;
 IF o.asset_id<>NEW.asset_id OR o.transaction_status<>'POSTED' OR o.transaction_type IN ('REVERSAL','TRANSFER','DISPOSAL','WRITE_OFF') OR NEW.gross_cost_change_gbp<>-o.gross_cost_change_gbp OR NEW.accumulated_depreciation_change_gbp<>-o.accumulated_depreciation_change_gbp OR NEW.accumulated_impairment_change_gbp<>-o.accumulated_impairment_change_gbp THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Invalid asset reversal'; END IF;
 END IF;
 IF NEW.transaction_type IN ('DISPOSAL','WRITE_OFF') AND (NEW.gross_cost_change_gbp<>-g OR NEW.accumulated_depreciation_change_gbp<>-d OR NEW.accumulated_impairment_change_gbp<>-i) THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Disposal must clear carrying balances'; END IF;
 g:=g+NEW.gross_cost_change_gbp; d:=d+NEW.accumulated_depreciation_change_gbp; i:=i+NEW.accumulated_impairment_change_gbp;
 IF least(g,d,i,g-d-i)<0 THEN RAISE EXCEPTION USING ERRCODE='P7503',MESSAGE='Invalid asset carrying balances'; END IF;
 RETURN NEW;
END $$;


--
-- Name: fn_bank_match_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_bank_match_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_bank_reconciliation_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_bank_reconciliation_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_bank_transaction_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_bank_transaction_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a core.bank_accounts%ROWTYPE;
BEGIN
 IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7401',MESSAGE='Bank transactions are immutable'; END IF;
 IF NEW.amount=0 THEN RETURN NEW; END IF; -- preserve named local CHECK
 SELECT * INTO a FROM core.bank_accounts WHERE bank_account_id=NEW.bank_account_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P7402',MESSAGE='Bank account missing'; END IF;
 IF NEW.currency_code<>a.currency_code OR NEW.transaction_date<a.opening_balance_date OR NEW.transaction_date>a.closed_date THEN RAISE EXCEPTION USING ERRCODE='P7402',MESSAGE='Invalid bank currency or date'; END IF;
 RETURN NEW;
END $$;


--
-- Name: fn_bank_transfer_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_bank_transfer_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_check_hierarchy_cycles(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_check_hierarchy_cycles() RETURNS trigger
    LANGUAGE plpgsql
    AS $_$
DECLARE has_cycle boolean;
BEGIN
    -- Serialize hierarchy writers. READ COMMITTED is required for fresh snapshots.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Hierarchy writes require READ COMMITTED' USING ERRCODE='P7602';
    END IF;
    PERFORM pg_advisory_xact_lock(76001, TG_RELID::integer);
    EXECUTE format('WITH RECURSIVE walk AS (
        SELECT %1$I AS node, %2$I AS parent, ARRAY[%1$I] AS path, false AS cycle
        FROM %3$I.%4$I WHERE %2$I IS NOT NULL
        UNION ALL
        SELECT t.%1$I, t.%2$I, w.path || t.%1$I, t.%1$I = ANY(w.path)
        FROM walk w JOIN %3$I.%4$I t ON t.%1$I=w.parent WHERE NOT w.cycle
    ) SELECT EXISTS (SELECT 1 FROM walk WHERE cycle)', TG_ARGV[0], TG_ARGV[1], TG_TABLE_SCHEMA, TG_TABLE_NAME) INTO has_cycle;
    IF has_cycle THEN RAISE EXCEPTION 'Circular hierarchy in %', TG_TABLE_NAME USING ERRCODE='P7601'; END IF;
    RETURN NULL;
END $_$;


--
-- Name: fn_customer_credit_note_allocations_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_customer_credit_note_allocations_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_customer_credit_note_line_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_customer_credit_note_line_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.customer_credit_note_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.customer_credit_note_id; END IF;
 FOR r IN SELECT document_status FROM core.customer_credit_notes WHERE customer_credit_note_id IN(a,b) ORDER BY customer_credit_note_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;


--
-- Name: fn_customer_invoice_line_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_customer_invoice_line_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.customer_invoice_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.customer_invoice_id; END IF;
 FOR r IN SELECT document_status FROM core.customer_invoices WHERE customer_invoice_id IN(a,b) ORDER BY customer_invoice_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;


--
-- Name: fn_customer_payment_allocations_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_customer_payment_allocations_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_customer_refund_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_customer_refund_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_guard_journal(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_guard_journal() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE p core.fiscal_periods%ROWTYPE; n bigint; balance numeric;
BEGIN
 IF TG_OP <> 'INSERT' THEN
  IF OLD.journal_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7101', MESSAGE='Posted journal is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.journal_status='POSTED' THEN
  IF TG_OP='INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7102', MESSAGE='Create journal before posting'; END IF;
  IF OLD.journal_status <> 'APPROVED' THEN RAISE EXCEPTION USING ERRCODE='P7102', MESSAGE='Journal must be approved before posting'; END IF;
  SELECT * INTO p FROM core.fiscal_periods WHERE fiscal_period_id=NEW.fiscal_period_id FOR SHARE;
  IF NOT FOUND OR p.period_status <> 'OPEN' OR NEW.posting_date NOT BETWEEN p.start_date AND p.end_date OR NEW.posting_date < NEW.entry_date THEN
   RAISE EXCEPTION USING ERRCODE='P7103', MESSAGE='Invalid or closed posting period'; END IF;
  SELECT count(*),coalesce(sum(net_amount_gbp),0) INTO n,balance FROM core.journal_entry_lines WHERE journal_entry_id=NEW.journal_entry_id;
  IF n<2 OR balance<>0 THEN RAISE EXCEPTION USING ERRCODE='P7104', MESSAGE='Journal must have at least two balanced lines'; END IF;
  IF EXISTS (SELECT 1 FROM core.journal_entry_lines l LEFT JOIN core.accounts a ON a.account_id=l.account_id WHERE l.journal_entry_id=NEW.journal_entry_id AND (a.account_id IS NULL OR NOT a.is_active OR NOT a.is_postable)) THEN
   RAISE EXCEPTION USING ERRCODE='P7105', MESSAGE='Journal requires active postable accounts'; END IF;
 END IF;
 RETURN NEW;
END $$;


--
-- Name: fn_guard_journal_line(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_guard_journal_line() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE j record; old_id bigint; new_id bigint;
BEGIN
 IF TG_OP<>'INSERT' THEN old_id:=OLD.journal_entry_id; END IF;
 IF TG_OP<>'DELETE' THEN new_id:=NEW.journal_entry_id; END IF;
 FOR j IN SELECT journal_entry_id,journal_status FROM core.journal_entries WHERE journal_entry_id IN (old_id,new_id) ORDER BY journal_entry_id FOR UPDATE LOOP
  IF j.journal_status IN ('POSTED','APPROVED','VOID') THEN RAISE EXCEPTION USING ERRCODE='P7106', MESSAGE='Journal lines cannot change in this status'; END IF;
 END LOOP;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
END $$;


--
-- Name: fn_inv_check_transfer_pair(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_inv_check_transfer_pair() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: fn_inv_guard_balance(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_inv_guard_balance() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: fn_inv_guard_order_line_quantities(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_inv_guard_order_line_quantities() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: fn_inv_immutable_movement(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_inv_immutable_movement() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE='P7308',
        MESSAGE='Inventory movement history is append-only; record a reversal';
END;
$$;


--
-- Name: fn_inv_prepare_movement(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_inv_prepare_movement() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: fn_loan_post_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_loan_post_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a core.loans%ROWTYPE; o core.loan_transactions%ROWTYPE; p numeric; i numeric; last_date date;
BEGIN
 IF TG_OP<>'INSERT' THEN IF OLD.transaction_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7502',MESSAGE='Posted loan transaction immutable'; END IF; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.transaction_status<>'POSTED' THEN RETURN NEW; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Use READ COMMITTED'; END IF;
 SELECT * INTO STRICT a FROM core.loans WHERE loan_id=NEW.loan_id FOR UPDATE;
 PERFORM core.fn_asset_loan_period(NEW.fiscal_period_id,NEW.transaction_date);
 SELECT coalesce(sum(principal_change),0),coalesce(sum(interest_payable_change),0),max(transaction_date) INTO p,i,last_date FROM core.loan_transactions WHERE loan_id=NEW.loan_id AND transaction_status='POSTED';
 IF a.loan_status IN ('CLOSED','CANCELLED') OR NEW.currency_code<>a.currency_code OR NEW.transaction_date<a.drawdown_start_date OR NEW.transaction_date<last_date OR (NEW.cash_amount<>0 AND NEW.bank_account_id IS DISTINCT FROM a.bank_account_id) THEN RAISE EXCEPTION USING ERRCODE='P7504',MESSAGE='Invalid loan posting context'; END IF;
 IF NEW.transaction_type='OPENING_BALANCE' AND last_date IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='P7504',MESSAGE='Opening balance must be first'; END IF;
 IF NEW.transaction_type='REVERSAL' THEN
 SELECT * INTO STRICT o FROM core.loan_transactions WHERE loan_transaction_id=NEW.reversal_of_transaction_id;
 IF o.loan_id<>NEW.loan_id OR o.transaction_status<>'POSTED' OR o.transaction_type='REVERSAL' OR NEW.principal_change<>-o.principal_change OR NEW.interest_payable_change<>-o.interest_payable_change OR NEW.interest_expense_amount<>-o.interest_expense_amount OR NEW.fee_expense_amount<>-o.fee_expense_amount OR NEW.cash_amount<>-o.cash_amount THEN RAISE EXCEPTION USING ERRCODE='P7504',MESSAGE='Invalid loan reversal'; END IF;
 END IF;
 IF p+NEW.principal_change NOT BETWEEN 0 AND a.approved_principal OR i+NEW.interest_payable_change<0 THEN RAISE EXCEPTION USING ERRCODE='P7504',MESSAGE='Loan balance limit exceeded'; END IF;
 RETURN NEW;
END $$;


--
-- Name: fn_supplier_credit_note_allocations_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_supplier_credit_note_allocations_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_supplier_credit_note_line_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_supplier_credit_note_line_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.supplier_credit_note_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.supplier_credit_note_id; END IF;
 FOR r IN SELECT document_status FROM core.supplier_credit_notes WHERE supplier_credit_note_id IN(a,b) ORDER BY supplier_credit_note_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;


--
-- Name: fn_supplier_invoice_line_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_supplier_invoice_line_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE a bigint; b bigint; r record;
BEGIN
 IF TG_OP<>'INSERT' THEN a:=OLD.supplier_invoice_id; END IF;
 IF TG_OP<>'DELETE' THEN b:=NEW.supplier_invoice_id; END IF;
 FOR r IN SELECT document_status FROM core.supplier_invoices WHERE supplier_invoice_id IN(a,b) ORDER BY supplier_invoice_id FOR UPDATE LOOP
 IF r.document_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7201', MESSAGE='Posted document lines are immutable'; END IF;
 END LOOP;
 RETURN NULL;
END $$;


--
-- Name: fn_supplier_payment_allocations_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_supplier_payment_allocations_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_supplier_refund_guard(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_supplier_refund_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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


--
-- Name: fn_touch_updated_at(); Type: FUNCTION; Schema: core; Owner: -
--

CREATE FUNCTION core.fn_touch_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN NEW.updated_at := clock_timestamp(); RETURN NEW; END $$;


--
-- Name: sp_adjust_inventory_reservation(bigint, bigint, numeric); Type: PROCEDURE; Schema: core; Owner: -
--

CREATE PROCEDURE core.sp_adjust_inventory_reservation(IN p_product_id bigint, IN p_warehouse_id bigint, IN p_delta numeric)
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: sp_post_bank_transfer(bigint); Type: PROCEDURE; Schema: core; Owner: -
--

CREATE PROCEDURE core.sp_post_bank_transfer(IN p_id bigint)
    LANGUAGE plpgsql
    AS $$
DECLARE t core.bank_transfers%ROWTYPE; x bigint; y bigint;
BEGIN
 SELECT * INTO t FROM core.bank_transfers WHERE bank_transfer_id=p_id FOR UPDATE;
 IF NOT FOUND OR t.transfer_status<>'APPROVED' OR t.from_currency_code<>'GBP' OR t.to_currency_code<>'GBP' OR t.transfer_fee<>0 OR t.fee_value_gbp<>0 THEN RAISE EXCEPTION USING ERRCODE='P7404',MESSAGE='Only approved fee-free GBP transfers supported by procedure'; END IF;
 PERFORM 1 FROM core.bank_accounts WHERE bank_account_id IN(t.from_bank_account_id,t.to_bank_account_id) ORDER BY bank_account_id FOR UPDATE;
 INSERT INTO core.bank_transactions(bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin) VALUES(t.from_bank_account_id,t.transfer_reference||'-OUT',t.transfer_date,'TRANSFER_OUT',-t.amount_sent,'SYNTHETIC') RETURNING bank_transaction_id INTO x;
 INSERT INTO core.bank_transactions(bank_account_id,transaction_reference,transaction_date,transaction_type,amount,data_origin) VALUES(t.to_bank_account_id,t.transfer_reference||'-IN',t.transfer_date,'TRANSFER_IN',t.amount_received,'SYNTHETIC') RETURNING bank_transaction_id INTO y;
 UPDATE core.bank_transfers SET outgoing_bank_transaction_id=x,incoming_bank_transaction_id=y,transfer_status='COMPLETED',posted_at=clock_timestamp(),completed_at=clock_timestamp() WHERE bank_transfer_id=p_id;
END $$;


--
-- Name: sp_post_journal(bigint, date); Type: PROCEDURE; Schema: core; Owner: -
--

CREATE PROCEDURE core.sp_post_journal(IN p_journal_id bigint, IN p_posting_date date)
    LANGUAGE plpgsql
    AS $$
BEGIN
 UPDATE core.journal_entries SET journal_status='POSTED',posting_date=p_posting_date,posted_at=clock_timestamp() WHERE journal_entry_id=p_journal_id AND journal_status='APPROVED';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P7102', MESSAGE='Approved journal not found'; END IF;
END $$;


--
-- Name: sp_record_inventory_movement(character varying, bigint, bigint, character varying, timestamp with time zone, numeric, numeric, bigint, bigint, bigint, text, character varying); Type: PROCEDURE; Schema: core; Owner: -
--

CREATE PROCEDURE core.sp_record_inventory_movement(IN p_reference character varying, IN p_product_id bigint, IN p_warehouse_id bigint, IN p_type character varying, IN p_date timestamp with time zone, IN p_qty numeric, IN p_total_cost_gbp numeric DEFAULT 0, IN p_sales_order_item_id bigint DEFAULT NULL::bigint, IN p_purchase_order_item_id bigint DEFAULT NULL::bigint, IN p_reversal_of_movement_id bigint DEFAULT NULL::bigint, IN p_reason text DEFAULT NULL::text, IN p_data_origin character varying DEFAULT 'SYNTHETIC'::character varying)
    LANGUAGE plpgsql
    AS $$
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
$$;


--
-- Name: sp_transfer_inventory(character varying, bigint, bigint, bigint, numeric, timestamp with time zone, character varying); Type: PROCEDURE; Schema: core; Owner: -
--

CREATE PROCEDURE core.sp_transfer_inventory(IN p_transfer_reference character varying, IN p_product_id bigint, IN p_from_warehouse_id bigint, IN p_to_warehouse_id bigint, IN p_quantity numeric, IN p_transfer_date timestamp with time zone, IN p_data_origin character varying DEFAULT 'SYNTHETIC'::character varying)
    LANGUAGE plpgsql
    AS $$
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
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: fixed_asset_transactions; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.fixed_asset_transactions (
    asset_transaction_id bigint NOT NULL,
    transaction_reference character varying(50) NOT NULL,
    asset_id bigint NOT NULL,
    fiscal_period_id bigint NOT NULL,
    transaction_date date NOT NULL,
    transaction_type character varying(30) NOT NULL,
    transaction_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    approved_by_employee_id bigint,
    posted_at timestamp with time zone,
    branch_id bigint NOT NULL,
    department_id bigint,
    from_branch_id bigint,
    to_branch_id bigint,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    transaction_amount numeric(18,2) DEFAULT 0 NOT NULL,
    gross_cost_change_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    accumulated_depreciation_change_gbp numeric(18,2) DEFAULT 0 CONSTRAINT fixed_asset_transactions_accumulated_depreciation_chan_not_null NOT NULL,
    accumulated_impairment_change_gbp numeric(18,2) DEFAULT 0 CONSTRAINT fixed_asset_transactions_accumulated_impairment_change_not_null NOT NULL,
    carrying_value_change_gbp numeric(18,2) GENERATED ALWAYS AS (((gross_cost_change_gbp - accumulated_depreciation_change_gbp) - accumulated_impairment_change_gbp)) STORED,
    disposal_proceeds_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    disposal_cost_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    supplier_invoice_item_id bigint,
    journal_entry_id bigint,
    reversal_of_transaction_id bigint,
    description text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_asset_depreciation_direction CHECK ((((transaction_type)::text <> 'DEPRECIATION'::text) OR ((gross_cost_change_gbp = (0)::numeric) AND (accumulated_depreciation_change_gbp > (0)::numeric) AND (accumulated_impairment_change_gbp = (0)::numeric)))),
    CONSTRAINT chk_asset_transfer CHECK ((((transaction_type)::text <> 'TRANSFER'::text) OR ((from_branch_id IS NOT NULL) AND (to_branch_id IS NOT NULL) AND (from_branch_id <> to_branch_id) AND (gross_cost_change_gbp = (0)::numeric) AND (accumulated_depreciation_change_gbp = (0)::numeric) AND (accumulated_impairment_change_gbp = (0)::numeric)))),
    CONSTRAINT fixed_asset_transactions_check CHECK ((((transaction_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT fixed_asset_transactions_check1 CHECK ((((transaction_status)::text <> ALL ((ARRAY['APPROVED'::character varying, 'POSTED'::character varying])::text[])) OR (approved_by_employee_id IS NOT NULL))),
    CONSTRAINT fixed_asset_transactions_check10 CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT fixed_asset_transactions_check2 CHECK (((exchange_rate_to_gbp > (0)::numeric) AND (((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL))))),
    CONSTRAINT fixed_asset_transactions_check3 CHECK ((((transaction_type)::text <> ALL ((ARRAY['ACQUISITION'::character varying, 'CAPITAL_IMPROVEMENT'::character varying])::text[])) OR ((gross_cost_change_gbp > (0)::numeric) AND (accumulated_depreciation_change_gbp = (0)::numeric) AND (accumulated_impairment_change_gbp = (0)::numeric)))),
    CONSTRAINT fixed_asset_transactions_check4 CHECK ((((transaction_type)::text <> 'IMPAIRMENT'::text) OR ((gross_cost_change_gbp = (0)::numeric) AND (accumulated_depreciation_change_gbp = (0)::numeric) AND (accumulated_impairment_change_gbp > (0)::numeric)))),
    CONSTRAINT fixed_asset_transactions_check5 CHECK ((((transaction_type)::text <> 'IMPAIRMENT_REVERSAL'::text) OR ((gross_cost_change_gbp = (0)::numeric) AND (accumulated_depreciation_change_gbp = (0)::numeric) AND (accumulated_impairment_change_gbp < (0)::numeric)))),
    CONSTRAINT fixed_asset_transactions_check6 CHECK ((((transaction_type)::text <> ALL ((ARRAY['DISPOSAL'::character varying, 'WRITE_OFF'::character varying])::text[])) OR ((gross_cost_change_gbp < (0)::numeric) AND (accumulated_depreciation_change_gbp <= (0)::numeric) AND (accumulated_impairment_change_gbp <= (0)::numeric)))),
    CONSTRAINT fixed_asset_transactions_check7 CHECK ((((transaction_type)::text = ANY ((ARRAY['DISPOSAL'::character varying, 'WRITE_OFF'::character varying, 'REVERSAL'::character varying])::text[])) OR ((disposal_proceeds_gbp = (0)::numeric) AND (disposal_cost_gbp = (0)::numeric)))),
    CONSTRAINT fixed_asset_transactions_check8 CHECK ((((transaction_type)::text = 'REVERSAL'::text) = (reversal_of_transaction_id IS NOT NULL))),
    CONSTRAINT fixed_asset_transactions_check9 CHECK ((reversal_of_transaction_id IS DISTINCT FROM asset_transaction_id)),
    CONSTRAINT fixed_asset_transactions_data_origin_check CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT fixed_asset_transactions_disposal_cost_gbp_check CHECK ((disposal_cost_gbp >= (0)::numeric)),
    CONSTRAINT fixed_asset_transactions_disposal_proceeds_gbp_check CHECK ((disposal_proceeds_gbp >= (0)::numeric)),
    CONSTRAINT fixed_asset_transactions_transaction_amount_check CHECK ((transaction_amount >= (0)::numeric)),
    CONSTRAINT fixed_asset_transactions_transaction_status_check CHECK (((transaction_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT fixed_asset_transactions_transaction_type_check CHECK (((transaction_type)::text = ANY ((ARRAY['OPENING_BALANCE'::character varying, 'ACQUISITION'::character varying, 'CAPITAL_IMPROVEMENT'::character varying, 'DEPRECIATION'::character varying, 'IMPAIRMENT'::character varying, 'IMPAIRMENT_REVERSAL'::character varying, 'TRANSFER'::character varying, 'DISPOSAL'::character varying, 'WRITE_OFF'::character varying, 'ADJUSTMENT'::character varying, 'REVERSAL'::character varying])::text[])))
);


--
-- Name: fixed_assets; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.fixed_assets (
    asset_id bigint NOT NULL,
    asset_code character varying(40) NOT NULL,
    asset_name character varying(150) NOT NULL,
    asset_category_id bigint NOT NULL,
    parent_asset_id bigint,
    branch_id bigint NOT NULL,
    department_id bigint,
    warehouse_id bigint,
    supplier_id bigint,
    purchase_order_item_id bigint,
    supplier_invoice_item_id bigint,
    responsible_employee_id bigint,
    serial_number character varying(100),
    manufacturer character varying(100),
    model_name character varying(100),
    acquisition_date date NOT NULL,
    available_for_use_date date,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    acquisition_cost numeric(18,2) NOT NULL,
    capitalised_cost_gbp numeric(18,2) NOT NULL,
    residual_value_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    useful_life_months integer,
    depreciation_method character varying(20) NOT NULL,
    depreciation_rate_pct numeric(8,4),
    depreciation_start_date date,
    warranty_expiry_date date,
    asset_status character varying(20) DEFAULT 'CIP'::character varying NOT NULL,
    condition_status character varying(20),
    disposal_date date,
    location_description text,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_asset_residual CHECK (((residual_value_gbp >= (0)::numeric) AND (residual_value_gbp <= capitalised_cost_gbp))),
    CONSTRAINT fixed_assets_acquisition_cost_check CHECK ((acquisition_cost >= (0)::numeric)),
    CONSTRAINT fixed_assets_asset_status_check CHECK (((asset_status)::text = ANY ((ARRAY['CIP'::character varying, 'ACTIVE'::character varying, 'IDLE'::character varying, 'DISPOSED'::character varying, 'WRITTEN_OFF'::character varying])::text[]))),
    CONSTRAINT fixed_assets_capitalised_cost_gbp_check CHECK ((capitalised_cost_gbp > (0)::numeric)),
    CONSTRAINT fixed_assets_check CHECK (((exchange_rate_to_gbp > (0)::numeric) AND (((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL))))),
    CONSTRAINT fixed_assets_check1 CHECK ((parent_asset_id IS DISTINCT FROM asset_id)),
    CONSTRAINT fixed_assets_check2 CHECK ((available_for_use_date >= acquisition_date)),
    CONSTRAINT fixed_assets_check3 CHECK (((depreciation_start_date IS NULL) OR ((available_for_use_date IS NOT NULL) AND (depreciation_start_date >= available_for_use_date)))),
    CONSTRAINT fixed_assets_check4 CHECK ((((asset_status)::text <> ALL ((ARRAY['ACTIVE'::character varying, 'IDLE'::character varying])::text[])) OR (available_for_use_date IS NOT NULL))),
    CONSTRAINT fixed_assets_check5 CHECK ((((asset_status)::text = ANY ((ARRAY['DISPOSED'::character varying, 'WRITTEN_OFF'::character varying])::text[])) = (disposal_date IS NOT NULL))),
    CONSTRAINT fixed_assets_check6 CHECK ((disposal_date >= acquisition_date)),
    CONSTRAINT fixed_assets_check7 CHECK (((((depreciation_method)::text = 'NONE'::text) AND (useful_life_months IS NULL) AND (depreciation_start_date IS NULL)) OR (((depreciation_method)::text <> 'NONE'::text) AND (useful_life_months IS NOT NULL) AND (useful_life_months > 0)))),
    CONSTRAINT fixed_assets_check8 CHECK (((((depreciation_method)::text = 'DECLINING_BALANCE'::text) AND (depreciation_rate_pct IS NOT NULL) AND (depreciation_rate_pct > (0)::numeric) AND (depreciation_rate_pct <= (100)::numeric)) OR (((depreciation_method)::text <> 'DECLINING_BALANCE'::text) AND (depreciation_rate_pct IS NULL)))),
    CONSTRAINT fixed_assets_check9 CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT fixed_assets_data_origin_check CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT fixed_assets_depreciation_method_check CHECK (((depreciation_method)::text = ANY ((ARRAY['STRAIGHT_LINE'::character varying, 'DECLINING_BALANCE'::character varying, 'NONE'::character varying])::text[])))
);


--
-- Name: vw_asset_carrying_balances; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.vw_asset_carrying_balances AS
 SELECT a.asset_id,
    COALESCE(sum(t.gross_cost_change_gbp), (0)::numeric) AS gross_cost_gbp,
    COALESCE(sum(t.accumulated_depreciation_change_gbp), (0)::numeric) AS accumulated_depreciation_gbp,
    COALESCE(sum(t.accumulated_impairment_change_gbp), (0)::numeric) AS accumulated_impairment_gbp,
    COALESCE(sum(t.carrying_value_change_gbp), (0)::numeric) AS carrying_value_gbp
   FROM (core.fixed_assets a
     LEFT JOIN core.fixed_asset_transactions t ON (((t.asset_id = a.asset_id) AND ((t.transaction_status)::text = 'POSTED'::text))))
  GROUP BY a.asset_id;


--
-- Name: bank_reconciliation_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.bank_reconciliation_items (
    bank_reconciliation_item_id bigint NOT NULL,
    bank_reconciliation_id bigint NOT NULL,
    bank_transaction_id bigint,
    journal_entry_line_id bigint,
    matching_group_reference character varying(50),
    item_type character varying(30) NOT NULL,
    bank_amount numeric(18,2),
    ledger_amount numeric(18,2),
    difference_amount numeric(18,2) GENERATED ALWAYS AS ((COALESCE(bank_amount, (0)::numeric) - COALESCE(ledger_amount, (0)::numeric))) STORED,
    matching_method character varying(30),
    matching_status character varying(30) DEFAULT 'UNMATCHED'::character varying NOT NULL,
    matched_by_employee_id bigint,
    matched_at timestamp with time zone,
    exception_reason text,
    resolution_notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT bank_reconciliation_items_check CHECK (((bank_transaction_id IS NULL) = (bank_amount IS NULL))),
    CONSTRAINT bank_reconciliation_items_check1 CHECK (((journal_entry_line_id IS NULL) = (ledger_amount IS NULL))),
    CONSTRAINT bank_reconciliation_items_check2 CHECK (((matched_at IS NULL) = (matched_by_employee_id IS NULL))),
    CONSTRAINT bank_reconciliation_items_item_type_check CHECK (((item_type)::text = ANY ((ARRAY['MATCHED_TRANSACTION'::character varying, 'DEPOSIT_IN_TRANSIT'::character varying, 'OUTSTANDING_PAYMENT'::character varying, 'BANK_ONLY'::character varying, 'LEDGER_ONLY'::character varying, 'BANK_ERROR'::character varying, 'LEDGER_ERROR'::character varying])::text[]))),
    CONSTRAINT bank_reconciliation_items_matching_status_check CHECK (((matching_status)::text = ANY ((ARRAY['UNMATCHED'::character varying, 'MATCHED'::character varying, 'EXCEPTION'::character varying, 'RESOLVED'::character varying])::text[]))),
    CONSTRAINT chk_bank_reconciliation_items_source CHECK (((bank_transaction_id IS NOT NULL) OR (journal_entry_line_id IS NOT NULL)))
);


--
-- Name: bank_reconciliations; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.bank_reconciliations (
    bank_reconciliation_id bigint NOT NULL,
    reconciliation_reference character varying(50) NOT NULL,
    bank_account_id bigint NOT NULL,
    fiscal_period_id bigint NOT NULL,
    reconciliation_version integer DEFAULT 1 NOT NULL,
    statement_start_date date NOT NULL,
    statement_end_date date NOT NULL,
    statement_opening_balance numeric(18,2) NOT NULL,
    statement_closing_balance numeric(18,2) NOT NULL,
    ledger_closing_balance numeric(18,2) NOT NULL,
    deposits_in_transit numeric(18,2) DEFAULT 0 NOT NULL,
    outstanding_payments numeric(18,2) DEFAULT 0 NOT NULL,
    bank_adjustments numeric(18,2) DEFAULT 0 NOT NULL,
    ledger_adjustments numeric(18,2) DEFAULT 0 NOT NULL,
    adjusted_bank_balance numeric(18,2) GENERATED ALWAYS AS ((((statement_closing_balance + deposits_in_transit) - outstanding_payments) + bank_adjustments)) STORED,
    adjusted_ledger_balance numeric(18,2) GENERATED ALWAYS AS ((ledger_closing_balance + ledger_adjustments)) STORED,
    reconciliation_difference numeric(18,2) GENERATED ALWAYS AS ((((((statement_closing_balance + deposits_in_transit) - outstanding_payments) + bank_adjustments) - ledger_closing_balance) - ledger_adjustments)) STORED,
    reconciliation_status character varying(30) DEFAULT 'DRAFT'::character varying NOT NULL,
    prepared_by_employee_id bigint NOT NULL,
    reviewed_by_employee_id bigint,
    prepared_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    reviewed_at timestamp with time zone,
    closed_at timestamp with time zone,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT bank_reconciliations_check CHECK ((statement_end_date >= statement_start_date)),
    CONSTRAINT bank_reconciliations_check1 CHECK (((reviewed_at IS NULL) = (reviewed_by_employee_id IS NULL))),
    CONSTRAINT bank_reconciliations_check2 CHECK (((reviewed_by_employee_id IS NULL) OR (reviewed_by_employee_id <> prepared_by_employee_id))),
    CONSTRAINT bank_reconciliations_check3 CHECK ((((reconciliation_status)::text <> ALL ((ARRAY['REVIEWED'::character varying, 'CLOSED'::character varying])::text[])) OR (reviewed_at IS NOT NULL))),
    CONSTRAINT bank_reconciliations_check4 CHECK ((((reconciliation_status)::text = 'CLOSED'::text) = (closed_at IS NOT NULL))),
    CONSTRAINT bank_reconciliations_deposits_in_transit_check CHECK ((deposits_in_transit >= (0)::numeric)),
    CONSTRAINT bank_reconciliations_outstanding_payments_check CHECK ((outstanding_payments >= (0)::numeric)),
    CONSTRAINT bank_reconciliations_reconciliation_status_check CHECK (((reconciliation_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'REVIEWED'::character varying, 'CLOSED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT bank_reconciliations_reconciliation_version_check CHECK ((reconciliation_version > 0)),
    CONSTRAINT chk_bank_reconciliations_balanced CHECK ((((reconciliation_status)::text <> 'CLOSED'::text) OR ((((statement_closing_balance + deposits_in_transit) - outstanding_payments) + bank_adjustments) = (ledger_closing_balance + ledger_adjustments))))
);


--
-- Name: bank_transactions; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.bank_transactions (
    bank_transaction_id bigint NOT NULL,
    bank_account_id bigint NOT NULL,
    transaction_reference character varying(100) NOT NULL,
    statement_reference character varying(100),
    transaction_date date NOT NULL,
    value_date date,
    transaction_type character varying(30) NOT NULL,
    description text,
    amount numeric(18,2) NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    amount_gbp numeric(18,2) GENERATED ALWAYS AS (round((amount * exchange_rate_to_gbp), 2)) STORED,
    statement_balance numeric(18,2),
    external_reference character varying(100),
    import_batch_id character varying(50),
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT bank_transactions_check CHECK (((exchange_rate_to_gbp > (0)::numeric) AND (((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL))))),
    CONSTRAINT bank_transactions_check1 CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT bank_transactions_data_origin_check CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_bank_transactions_amount CHECK ((amount <> (0)::numeric))
);


--
-- Name: vw_bank_transaction_matching; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.vw_bank_transaction_matching AS
 SELECT b.bank_transaction_id,
    b.bank_account_id,
    b.transaction_date,
    b.amount,
    COALESCE(m.allocated, (0)::numeric) AS allocated_amount,
    (b.amount - COALESCE(m.allocated, (0)::numeric)) AS unmatched_amount
   FROM (core.bank_transactions b
     LEFT JOIN ( SELECT i.bank_transaction_id,
            sum(i.bank_amount) AS allocated
           FROM (core.bank_reconciliation_items i
             JOIN core.bank_reconciliations r USING (bank_reconciliation_id))
          WHERE ((r.reconciliation_status)::text <> 'VOID'::text)
          GROUP BY i.bank_transaction_id) m USING (bank_transaction_id));


--
-- Name: inventory_balances; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.inventory_balances (
    inventory_balance_id bigint NOT NULL,
    product_id bigint NOT NULL,
    warehouse_id bigint NOT NULL,
    quantity_on_hand numeric(15,3) DEFAULT 0 NOT NULL,
    quantity_reserved numeric(15,3) DEFAULT 0 NOT NULL,
    quantity_available numeric(15,3) GENERATED ALWAYS AS ((quantity_on_hand - quantity_reserved)) STORED,
    average_unit_cost_gbp numeric(18,4) DEFAULT 0 NOT NULL,
    inventory_value_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    reorder_level numeric(15,3) DEFAULT 0 NOT NULL,
    reorder_quantity numeric(15,3) DEFAULT 0 NOT NULL,
    safety_stock_quantity numeric(15,3) DEFAULT 0 NOT NULL,
    last_movement_at timestamp with time zone,
    last_counted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_inventory_balances_average_cost CHECK ((average_unit_cost_gbp >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_cost_consistency CHECK ((average_unit_cost_gbp =
CASE
    WHEN (quantity_on_hand > (0)::numeric) THEN round((inventory_value_gbp / quantity_on_hand), 4)
    ELSE (0)::numeric
END)),
    CONSTRAINT chk_inventory_balances_on_hand CHECK ((quantity_on_hand >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_reorder_level CHECK ((reorder_level >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_reorder_quantity CHECK ((reorder_quantity >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_reservation_limit CHECK ((quantity_reserved <= quantity_on_hand)),
    CONSTRAINT chk_inventory_balances_reserved CHECK ((quantity_reserved >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_safety_stock CHECK ((safety_stock_quantity >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_value CHECK ((inventory_value_gbp >= (0)::numeric)),
    CONSTRAINT chk_inventory_balances_zero_stock CHECK (((quantity_on_hand > (0)::numeric) OR ((inventory_value_gbp = (0)::numeric) AND (average_unit_cost_gbp = (0)::numeric))))
);


--
-- Name: TABLE inventory_balances; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.inventory_balances IS 'Current inventory quantities, reservations and carrying
values maintained at product and warehouse grain.';


--
-- Name: COLUMN inventory_balances.inventory_value_gbp; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.inventory_balances.inventory_value_gbp IS 'Authoritative inventory carrying value derived from
inventory movement events, not rounded unit cost.';


--
-- Name: inventory_movements; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.inventory_movements (
    inventory_movement_id bigint NOT NULL,
    movement_reference character varying(50) NOT NULL,
    product_id bigint NOT NULL,
    warehouse_id bigint NOT NULL,
    movement_type character varying(30) NOT NULL,
    movement_date timestamp with time zone NOT NULL,
    quantity_change numeric(15,3) NOT NULL,
    unit_cost_gbp numeric(18,4) NOT NULL,
    total_cost_gbp numeric(18,2) NOT NULL,
    quantity_before numeric(15,3) NOT NULL,
    quantity_after numeric(15,3) GENERATED ALWAYS AS ((quantity_before + quantity_change)) STORED,
    average_cost_before_gbp numeric(18,4) NOT NULL,
    average_cost_after_gbp numeric(18,4) NOT NULL,
    purchase_order_item_id bigint,
    sales_order_item_id bigint,
    related_warehouse_id bigint,
    transfer_reference character varying(50),
    reversal_of_movement_id bigint,
    reference_type character varying(40),
    reference_id bigint,
    performed_by_employee_id bigint,
    movement_reason text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_inventory_movements_average_cost CHECK (((average_cost_before_gbp >= (0)::numeric) AND (average_cost_after_gbp >= (0)::numeric))),
    CONSTRAINT chk_inventory_movements_cost_direction CHECK ((((quantity_change > (0)::numeric) AND (total_cost_gbp >= (0)::numeric)) OR ((quantity_change < (0)::numeric) AND (total_cost_gbp <= (0)::numeric)))),
    CONSTRAINT chk_inventory_movements_direction CHECK (((((movement_type)::text = ANY ((ARRAY['OPENING_BALANCE'::character varying, 'PURCHASE_RECEIPT'::character varying, 'CUSTOMER_RETURN'::character varying, 'TRANSFER_IN'::character varying, 'ADJUSTMENT_IN'::character varying])::text[])) AND (quantity_change > (0)::numeric)) OR (((movement_type)::text = ANY ((ARRAY['SALES_ISSUE'::character varying, 'SUPPLIER_RETURN'::character varying, 'TRANSFER_OUT'::character varying, 'ADJUSTMENT_OUT'::character varying, 'WRITE_OFF'::character varying])::text[])) AND (quantity_change < (0)::numeric)) OR ((movement_type)::text = 'REVERSAL'::text))),
    CONSTRAINT chk_inventory_movements_nonzero_quantity CHECK ((quantity_change <> (0)::numeric)),
    CONSTRAINT chk_inventory_movements_opening CHECK ((((movement_type)::text <> 'OPENING_BALANCE'::text) OR (quantity_before = (0)::numeric))),
    CONSTRAINT chk_inventory_movements_order_reference CHECK ((num_nonnulls(purchase_order_item_id, sales_order_item_id) <= 1)),
    CONSTRAINT chk_inventory_movements_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_inventory_movements_purchase_reference CHECK ((((movement_type)::text <> ALL ((ARRAY['PURCHASE_RECEIPT'::character varying, 'SUPPLIER_RETURN'::character varying])::text[])) OR (purchase_order_item_id IS NOT NULL))),
    CONSTRAINT chk_inventory_movements_quantity_after CHECK ((quantity_after >= (0)::numeric)),
    CONSTRAINT chk_inventory_movements_quantity_before CHECK ((quantity_before >= (0)::numeric)),
    CONSTRAINT chk_inventory_movements_reason CHECK ((((movement_type)::text <> ALL ((ARRAY['ADJUSTMENT_IN'::character varying, 'ADJUSTMENT_OUT'::character varying, 'WRITE_OFF'::character varying, 'REVERSAL'::character varying])::text[])) OR (NULLIF(btrim(movement_reason), ''::text) IS NOT NULL))),
    CONSTRAINT chk_inventory_movements_reference_pair CHECK (((reference_type IS NULL) = (reference_id IS NULL))),
    CONSTRAINT chk_inventory_movements_reversal CHECK ((((movement_type)::text = 'REVERSAL'::text) = (reversal_of_movement_id IS NOT NULL))),
    CONSTRAINT chk_inventory_movements_sales_reference CHECK ((((movement_type)::text <> ALL ((ARRAY['SALES_ISSUE'::character varying, 'CUSTOMER_RETURN'::character varying])::text[])) OR (sales_order_item_id IS NOT NULL))),
    CONSTRAINT chk_inventory_movements_self_reversal CHECK (((reversal_of_movement_id IS NULL) OR (reversal_of_movement_id <> inventory_movement_id))),
    CONSTRAINT chk_inventory_movements_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_inventory_movements_transfer CHECK (((((movement_type)::text = ANY ((ARRAY['TRANSFER_IN'::character varying, 'TRANSFER_OUT'::character varying])::text[])) AND (related_warehouse_id IS NOT NULL) AND (transfer_reference IS NOT NULL)) OR (((movement_type)::text <> ALL ((ARRAY['TRANSFER_IN'::character varying, 'TRANSFER_OUT'::character varying, 'REVERSAL'::character varying])::text[])) AND (related_warehouse_id IS NULL) AND (transfer_reference IS NULL)) OR (((movement_type)::text = 'REVERSAL'::text) AND ((related_warehouse_id IS NULL) = (transfer_reference IS NULL))))),
    CONSTRAINT chk_inventory_movements_transfer_warehouse CHECK (((related_warehouse_id IS NULL) OR (related_warehouse_id <> warehouse_id))),
    CONSTRAINT chk_inventory_movements_type CHECK (((movement_type)::text = ANY ((ARRAY['OPENING_BALANCE'::character varying, 'PURCHASE_RECEIPT'::character varying, 'SALES_ISSUE'::character varying, 'CUSTOMER_RETURN'::character varying, 'SUPPLIER_RETURN'::character varying, 'TRANSFER_IN'::character varying, 'TRANSFER_OUT'::character varying, 'ADJUSTMENT_IN'::character varying, 'ADJUSTMENT_OUT'::character varying, 'WRITE_OFF'::character varying, 'REVERSAL'::character varying])::text[]))),
    CONSTRAINT chk_inventory_movements_unit_cost CHECK ((unit_cost_gbp >= (0)::numeric)),
    CONSTRAINT chk_inventory_movements_zero_stock CHECK ((((quantity_before > (0)::numeric) OR (average_cost_before_gbp = (0)::numeric)) AND ((quantity_after > (0)::numeric) OR (average_cost_after_gbp = (0)::numeric))))
);


--
-- Name: TABLE inventory_movements; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.inventory_movements IS 'Append-only inventory movement ledger containing signed
quantities, carrying values, receipts, issues, transfers,
adjustments and reversals.';


--
-- Name: COLUMN inventory_movements.quantity_change; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.inventory_movements.quantity_change IS 'Positive for stock entering a warehouse and negative
for stock leaving a warehouse.';


--
-- Name: COLUMN inventory_movements.unit_cost_gbp; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.inventory_movements.unit_cost_gbp IS 'Rounded unit cost for analysis. The signed total cost
is authoritative for financial reconciliation.';


--
-- Name: COLUMN inventory_movements.total_cost_gbp; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.inventory_movements.total_cost_gbp IS 'Authoritative signed inventory carrying value change.
Positive for increases and negative for decreases.';


--
-- Name: vw_inventory_reconciliation; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.vw_inventory_reconciliation AS
 WITH ledger AS (
         SELECT inventory_movements.product_id,
            inventory_movements.warehouse_id,
            sum(inventory_movements.quantity_change) AS movement_quantity,
            sum(inventory_movements.total_cost_gbp) AS movement_value_gbp,
            count(*) AS movement_count
           FROM core.inventory_movements
          GROUP BY inventory_movements.product_id, inventory_movements.warehouse_id
        ), grain AS (
         SELECT inventory_balances.product_id,
            inventory_balances.warehouse_id
           FROM core.inventory_balances
        UNION
         SELECT ledger.product_id,
            ledger.warehouse_id
           FROM ledger
        )
 SELECT g.product_id,
    g.warehouse_id,
    COALESCE(b.quantity_on_hand, (0)::numeric) AS balance_quantity,
    COALESCE(l.movement_quantity, (0)::numeric) AS ledger_quantity,
    COALESCE(b.inventory_value_gbp, (0)::numeric) AS balance_value_gbp,
    COALESCE(l.movement_value_gbp, (0)::numeric) AS ledger_value_gbp,
    COALESCE(l.movement_count, (0)::bigint) AS movement_count,
        CASE
            WHEN ((COALESCE(b.quantity_on_hand, (0)::numeric) = COALESCE(l.movement_quantity, (0)::numeric)) AND (COALESCE(b.inventory_value_gbp, (0)::numeric) = COALESCE(l.movement_value_gbp, (0)::numeric))) THEN 'PASS'::text
            ELSE 'FAIL'::text
        END AS reconciliation_status
   FROM ((grain g
     LEFT JOIN core.inventory_balances b USING (product_id, warehouse_id))
     LEFT JOIN ledger l USING (product_id, warehouse_id));


--
-- Name: loan_transactions; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.loan_transactions (
    loan_transaction_id bigint NOT NULL,
    transaction_reference character varying(50) NOT NULL,
    payment_group_reference character varying(50),
    loan_id bigint NOT NULL,
    schedule_id bigint,
    fiscal_period_id bigint NOT NULL,
    transaction_date date NOT NULL,
    transaction_type character varying(30) NOT NULL,
    transaction_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    approved_by_employee_id bigint,
    posted_at timestamp with time zone,
    bank_account_id bigint,
    bank_transaction_id bigint,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    principal_change numeric(18,2) DEFAULT 0 NOT NULL,
    interest_payable_change numeric(18,2) DEFAULT 0 NOT NULL,
    interest_expense_amount numeric(18,2) DEFAULT 0 NOT NULL,
    fee_expense_amount numeric(18,2) DEFAULT 0 NOT NULL,
    cash_amount numeric(18,2) DEFAULT 0 NOT NULL,
    cash_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round((cash_amount * exchange_rate_to_gbp), 2)) STORED,
    journal_entry_id bigint,
    reversal_of_transaction_id bigint,
    description text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_loan_drawdown CHECK ((((transaction_type)::text <> 'DRAWDOWN'::text) OR ((principal_change > (0)::numeric) AND (cash_amount = principal_change) AND (interest_payable_change = (0)::numeric) AND (interest_expense_amount = (0)::numeric) AND (fee_expense_amount = (0)::numeric)))),
    CONSTRAINT chk_loan_repayment CHECK ((((transaction_type)::text <> 'PRINCIPAL_REPAYMENT'::text) OR ((principal_change < (0)::numeric) AND (cash_amount = principal_change) AND (interest_payable_change = (0)::numeric) AND (interest_expense_amount = (0)::numeric) AND (fee_expense_amount = (0)::numeric)))),
    CONSTRAINT loan_transactions_check CHECK ((((transaction_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT loan_transactions_check1 CHECK ((((transaction_status)::text <> ALL ((ARRAY['APPROVED'::character varying, 'POSTED'::character varying])::text[])) OR (approved_by_employee_id IS NOT NULL))),
    CONSTRAINT loan_transactions_check2 CHECK (((exchange_rate_to_gbp > (0)::numeric) AND (((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL))))),
    CONSTRAINT loan_transactions_check3 CHECK ((((transaction_type)::text <> 'INTEREST_ACCRUAL'::text) OR ((principal_change = (0)::numeric) AND (cash_amount = (0)::numeric) AND (interest_expense_amount > (0)::numeric) AND (interest_payable_change = interest_expense_amount) AND (fee_expense_amount = (0)::numeric)))),
    CONSTRAINT loan_transactions_check4 CHECK ((((transaction_type)::text <> 'INTEREST_PAYMENT'::text) OR ((principal_change = (0)::numeric) AND (interest_payable_change < (0)::numeric) AND (cash_amount = interest_payable_change) AND (interest_expense_amount = (0)::numeric) AND (fee_expense_amount = (0)::numeric)))),
    CONSTRAINT loan_transactions_check5 CHECK ((((transaction_type)::text <> 'FEE_PAYMENT'::text) OR ((principal_change = (0)::numeric) AND (interest_payable_change = (0)::numeric) AND (interest_expense_amount = (0)::numeric) AND (fee_expense_amount > (0)::numeric) AND (cash_amount = (- fee_expense_amount))))),
    CONSTRAINT loan_transactions_check6 CHECK (((cash_amount = (0)::numeric) OR (bank_account_id IS NOT NULL))),
    CONSTRAINT loan_transactions_check7 CHECK ((((transaction_type)::text = 'REVERSAL'::text) = (reversal_of_transaction_id IS NOT NULL))),
    CONSTRAINT loan_transactions_check8 CHECK ((reversal_of_transaction_id IS DISTINCT FROM loan_transaction_id)),
    CONSTRAINT loan_transactions_check9 CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT loan_transactions_data_origin_check CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT loan_transactions_transaction_status_check CHECK (((transaction_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT loan_transactions_transaction_type_check CHECK (((transaction_type)::text = ANY ((ARRAY['OPENING_BALANCE'::character varying, 'DRAWDOWN'::character varying, 'PRINCIPAL_REPAYMENT'::character varying, 'INTEREST_ACCRUAL'::character varying, 'INTEREST_PAYMENT'::character varying, 'FEE_PAYMENT'::character varying, 'ADJUSTMENT'::character varying, 'REVERSAL'::character varying])::text[])))
);


--
-- Name: loans; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.loans (
    loan_id bigint NOT NULL,
    loan_reference character varying(50) NOT NULL,
    loan_name character varying(100) NOT NULL,
    lender_name character varying(150) NOT NULL,
    loan_type character varying(20) DEFAULT 'TERM'::character varying NOT NULL,
    loan_purpose text,
    branch_id bigint NOT NULL,
    bank_account_id bigint NOT NULL,
    loan_liability_account_id bigint NOT NULL,
    interest_expense_account_id bigint NOT NULL,
    interest_payable_account_id bigint NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    approved_principal numeric(18,2) NOT NULL,
    contract_date date NOT NULL,
    drawdown_start_date date NOT NULL,
    first_repayment_date date NOT NULL,
    maturity_date date NOT NULL,
    interest_rate_type character varying(20) DEFAULT 'FIXED'::character varying NOT NULL,
    annual_interest_rate_pct numeric(8,4) NOT NULL,
    reference_rate_name character varying(100),
    interest_margin_pct numeric(8,4),
    repayment_method character varying(30) NOT NULL,
    repayment_frequency character varying(20) DEFAULT 'MONTHLY'::character varying NOT NULL,
    term_months integer NOT NULL,
    arrangement_fee numeric(18,2) DEFAULT 0 NOT NULL,
    is_secured boolean DEFAULT false NOT NULL,
    security_description text,
    loan_status character varying(20) DEFAULT 'APPROVED'::character varying NOT NULL,
    closed_date date,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_loan_dates CHECK (((contract_date <= drawdown_start_date) AND (drawdown_start_date < first_repayment_date) AND (first_repayment_date <= maturity_date))),
    CONSTRAINT loans_annual_interest_rate_pct_check CHECK (((annual_interest_rate_pct >= (0)::numeric) AND (annual_interest_rate_pct <= (100)::numeric))),
    CONSTRAINT loans_approved_principal_check CHECK ((approved_principal > (0)::numeric)),
    CONSTRAINT loans_arrangement_fee_check CHECK ((arrangement_fee >= (0)::numeric)),
    CONSTRAINT loans_check CHECK (((reference_rate_name IS NULL) AND (interest_margin_pct IS NULL))),
    CONSTRAINT loans_check1 CHECK ((((loan_status)::text = 'CLOSED'::text) = (closed_date IS NOT NULL))),
    CONSTRAINT loans_check2 CHECK ((closed_date >= drawdown_start_date)),
    CONSTRAINT loans_check3 CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT loans_data_origin_check CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT loans_interest_rate_type_check CHECK (((interest_rate_type)::text = 'FIXED'::text)),
    CONSTRAINT loans_loan_status_check CHECK (((loan_status)::text = ANY ((ARRAY['APPROVED'::character varying, 'ACTIVE'::character varying, 'CLOSED'::character varying, 'CANCELLED'::character varying])::text[]))),
    CONSTRAINT loans_loan_type_check CHECK (((loan_type)::text = 'TERM'::text)),
    CONSTRAINT loans_repayment_frequency_check CHECK (((repayment_frequency)::text = ANY ((ARRAY['MONTHLY'::character varying, 'QUARTERLY'::character varying, 'ANNUAL'::character varying])::text[]))),
    CONSTRAINT loans_repayment_method_check CHECK (((repayment_method)::text = ANY ((ARRAY['EQUAL_PAYMENT'::character varying, 'EQUAL_PRINCIPAL'::character varying, 'BULLET'::character varying])::text[]))),
    CONSTRAINT loans_term_months_check CHECK ((term_months > 0))
);


--
-- Name: vw_loan_outstanding_balances; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.vw_loan_outstanding_balances AS
 SELECT a.loan_id,
    a.currency_code,
    COALESCE(sum(t.principal_change), (0)::numeric) AS outstanding_principal,
    COALESCE(sum(t.interest_payable_change), (0)::numeric) AS interest_payable
   FROM (core.loans a
     LEFT JOIN core.loan_transactions t ON (((t.loan_id = a.loan_id) AND ((t.transaction_status)::text = 'POSTED'::text))))
  GROUP BY a.loan_id, a.currency_code;


--
-- Name: fiscal_periods; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.fiscal_periods (
    fiscal_period_id bigint NOT NULL,
    fiscal_year smallint NOT NULL,
    period_number smallint NOT NULL,
    period_name character varying(30) NOT NULL,
    start_date date NOT NULL,
    end_date date NOT NULL,
    period_status character varying(15) DEFAULT 'OPEN'::character varying NOT NULL,
    closed_at timestamp with time zone,
    closed_by_employee_id bigint,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_fiscal_periods_closure CHECK (((((period_status)::text = 'OPEN'::text) AND (closed_at IS NULL) AND (closed_by_employee_id IS NULL)) OR (((period_status)::text = ANY ((ARRAY['CLOSED'::character varying, 'LOCKED'::character varying])::text[])) AND (closed_at IS NOT NULL) AND (closed_by_employee_id IS NOT NULL)))),
    CONSTRAINT chk_fiscal_periods_dates CHECK ((end_date >= start_date)),
    CONSTRAINT chk_fiscal_periods_number CHECK (((period_number >= 1) AND (period_number <= 12))),
    CONSTRAINT chk_fiscal_periods_status CHECK (((period_status)::text = ANY ((ARRAY['OPEN'::character varying, 'CLOSED'::character varying, 'LOCKED'::character varying])::text[]))),
    CONSTRAINT chk_fiscal_periods_year CHECK (((fiscal_year >= 1900) AND (fiscal_year <= 2200)))
);


--
-- Name: TABLE fiscal_periods; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.fiscal_periods IS 'Monthly accounting periods and financial posting
closure controls.';


--
-- Name: journal_entries; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.journal_entries (
    journal_entry_id bigint NOT NULL,
    journal_reference character varying(50) NOT NULL,
    fiscal_period_id bigint NOT NULL,
    entry_date date NOT NULL,
    posting_date date,
    journal_type character varying(30) NOT NULL,
    journal_status character varying(30) DEFAULT 'DRAFT'::character varying NOT NULL,
    functional_currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    source_type character varying(30),
    source_id bigint,
    posting_event_key character varying(150) NOT NULL,
    description text NOT NULL,
    reversal_of_journal_entry_id bigint,
    prepared_by_employee_id bigint NOT NULL,
    approved_by_employee_id bigint,
    approved_at timestamp with time zone,
    posted_at timestamp with time zone,
    is_system_generated boolean DEFAULT false NOT NULL,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_journal_entries_posting CHECK (((((journal_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL)) AND (((journal_status)::text = 'POSTED'::text) = (posting_date IS NOT NULL)))),
    CONSTRAINT journal_entries_check CHECK (((source_type IS NULL) = (source_id IS NULL))),
    CONSTRAINT journal_entries_check1 CHECK (((approved_at IS NULL) = (approved_by_employee_id IS NULL))),
    CONSTRAINT journal_entries_check2 CHECK (((approved_by_employee_id IS NULL) OR (approved_by_employee_id <> prepared_by_employee_id))),
    CONSTRAINT journal_entries_check3 CHECK ((((journal_status)::text <> ALL ((ARRAY['APPROVED'::character varying, 'POSTED'::character varying])::text[])) OR (approved_at IS NOT NULL))),
    CONSTRAINT journal_entries_functional_currency_code_check CHECK ((functional_currency_code = 'GBP'::bpchar)),
    CONSTRAINT journal_entries_journal_status_check CHECK (((journal_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'VALIDATED'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: journal_entry_lines; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.journal_entry_lines (
    journal_entry_line_id bigint NOT NULL,
    journal_entry_id bigint NOT NULL,
    line_number integer NOT NULL,
    account_id bigint NOT NULL,
    branch_id bigint,
    department_id bigint,
    customer_id bigint,
    supplier_id bigint,
    product_id bigint,
    warehouse_id bigint,
    bank_account_id bigint,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    debit_amount numeric(18,2) DEFAULT 0 NOT NULL,
    credit_amount numeric(18,2) DEFAULT 0 NOT NULL,
    debit_amount_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    credit_amount_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount_gbp numeric(18,2) GENERATED ALWAYS AS ((debit_amount_gbp - credit_amount_gbp)) STORED,
    cash_flow_category character varying(30),
    cash_flow_subcategory character varying(50),
    line_description text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_journal_entry_lines_side CHECK ((((debit_amount_gbp > (0)::numeric) AND (credit_amount_gbp = (0)::numeric) AND (credit_amount = (0)::numeric)) OR ((credit_amount_gbp > (0)::numeric) AND (debit_amount_gbp = (0)::numeric) AND (debit_amount = (0)::numeric)))),
    CONSTRAINT journal_entry_lines_check CHECK (((exchange_rate_to_gbp > (0)::numeric) AND (((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL))))),
    CONSTRAINT journal_entry_lines_check1 CHECK (((currency_code <> 'GBP'::bpchar) OR ((debit_amount = debit_amount_gbp) AND (credit_amount = credit_amount_gbp)))),
    CONSTRAINT journal_entry_lines_credit_amount_check CHECK ((credit_amount >= (0)::numeric)),
    CONSTRAINT journal_entry_lines_credit_amount_gbp_check CHECK ((credit_amount_gbp >= (0)::numeric)),
    CONSTRAINT journal_entry_lines_debit_amount_check CHECK ((debit_amount >= (0)::numeric)),
    CONSTRAINT journal_entry_lines_debit_amount_gbp_check CHECK ((debit_amount_gbp >= (0)::numeric)),
    CONSTRAINT journal_entry_lines_line_number_check CHECK ((line_number > 0))
);


--
-- Name: vw_posted_journal_integrity; Type: VIEW; Schema: analytics; Owner: -
--

CREATE VIEW analytics.vw_posted_journal_integrity AS
 SELECT j.journal_entry_id,
    j.journal_reference,
    count(l.journal_entry_line_id) AS line_count,
    COALESCE(sum(l.debit_amount_gbp), (0)::numeric) AS debit_gbp,
    COALESCE(sum(l.credit_amount_gbp), (0)::numeric) AS credit_gbp,
        CASE
            WHEN ((count(l.journal_entry_line_id) >= 2) AND (COALESCE(sum(l.net_amount_gbp), (0)::numeric) = (0)::numeric) AND ((j.posting_date >= p.start_date) AND (j.posting_date <= p.end_date))) THEN 'PASS'::text
            ELSE 'FAIL'::text
        END AS validation_status
   FROM ((core.journal_entries j
     LEFT JOIN core.journal_entry_lines l USING (journal_entry_id))
     LEFT JOIN core.fiscal_periods p USING (fiscal_period_id))
  WHERE ((j.journal_status)::text = 'POSTED'::text)
  GROUP BY j.journal_entry_id, j.journal_reference, j.posting_date, p.start_date, p.end_date;


--
-- Name: accounts; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.accounts (
    account_id bigint NOT NULL,
    account_code character varying(30) NOT NULL,
    account_name character varying(100) NOT NULL,
    account_type character varying(30) NOT NULL,
    account_category character varying(50) NOT NULL,
    parent_account_id bigint,
    normal_balance character varying(6) NOT NULL,
    financial_statement character varying(30) NOT NULL,
    reporting_group character varying(50) NOT NULL,
    cash_flow_default_category character varying(30),
    is_control_account boolean DEFAULT false NOT NULL,
    is_postable boolean DEFAULT true NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    display_order integer,
    description text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT accounts_account_type_check CHECK (((account_type)::text = ANY ((ARRAY['ASSET'::character varying, 'LIABILITY'::character varying, 'EQUITY'::character varying, 'REVENUE'::character varying, 'EXPENSE'::character varying])::text[]))),
    CONSTRAINT accounts_check CHECK ((((account_type)::text = ANY ((ARRAY['ASSET'::character varying, 'LIABILITY'::character varying, 'EQUITY'::character varying])::text[])) = ((financial_statement)::text = 'BALANCE_SHEET'::text))),
    CONSTRAINT accounts_financial_statement_check CHECK (((financial_statement)::text = ANY ((ARRAY['BALANCE_SHEET'::character varying, 'PROFIT_AND_LOSS'::character varying])::text[]))),
    CONSTRAINT accounts_normal_balance_check CHECK (((normal_balance)::text = ANY ((ARRAY['DEBIT'::character varying, 'CREDIT'::character varying])::text[])))
);


--
-- Name: accounts_account_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.accounts ALTER COLUMN account_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.accounts_account_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: bank_accounts; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.bank_accounts (
    bank_account_id bigint NOT NULL,
    account_code character varying(30) NOT NULL,
    account_name character varying(100) NOT NULL,
    bank_name character varying(100) NOT NULL,
    account_type character varying(30) NOT NULL,
    masked_account_number character varying(30),
    branch_id bigint,
    account_id bigint NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    opening_balance numeric(18,2) DEFAULT 0 NOT NULL,
    opening_balance_date date NOT NULL,
    overdraft_limit numeric(18,2) DEFAULT 0 NOT NULL,
    opened_date date NOT NULL,
    closed_date date,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT bank_accounts_check CHECK ((opening_balance_date >= opened_date)),
    CONSTRAINT bank_accounts_check1 CHECK (((closed_date IS NULL) OR (closed_date >= opening_balance_date))),
    CONSTRAINT bank_accounts_overdraft_limit_check CHECK ((overdraft_limit >= (0)::numeric))
);


--
-- Name: bank_accounts_bank_account_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.bank_accounts ALTER COLUMN bank_account_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.bank_accounts_bank_account_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: bank_reconciliation_items_bank_reconciliation_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.bank_reconciliation_items ALTER COLUMN bank_reconciliation_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.bank_reconciliation_items_bank_reconciliation_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: bank_reconciliations_bank_reconciliation_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.bank_reconciliations ALTER COLUMN bank_reconciliation_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.bank_reconciliations_bank_reconciliation_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: bank_transactions_bank_transaction_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.bank_transactions ALTER COLUMN bank_transaction_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.bank_transactions_bank_transaction_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: bank_transfers; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.bank_transfers (
    bank_transfer_id bigint NOT NULL,
    transfer_reference character varying(50) NOT NULL,
    from_bank_account_id bigint NOT NULL,
    to_bank_account_id bigint NOT NULL,
    transfer_date date NOT NULL,
    from_currency_code character(3) NOT NULL,
    to_currency_code character(3) NOT NULL,
    amount_sent numeric(18,2) NOT NULL,
    amount_received numeric(18,2) NOT NULL,
    transfer_exchange_rate numeric(18,8) NOT NULL,
    sent_value_gbp numeric(18,2) NOT NULL,
    received_value_gbp numeric(18,2) NOT NULL,
    transfer_fee numeric(18,2) DEFAULT 0 NOT NULL,
    fee_currency_code character(3),
    fee_value_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    transfer_status character varying(30) DEFAULT 'DRAFT'::character varying NOT NULL,
    outgoing_bank_transaction_id bigint,
    incoming_bank_transaction_id bigint,
    requested_by_employee_id bigint NOT NULL,
    approved_by_employee_id bigint,
    posted_at timestamp with time zone,
    completed_at timestamp with time zone,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT bank_transfers_amount_received_check CHECK ((amount_received > (0)::numeric)),
    CONSTRAINT bank_transfers_amount_sent_check CHECK ((amount_sent > (0)::numeric)),
    CONSTRAINT bank_transfers_check CHECK ((amount_received = round((amount_sent * transfer_exchange_rate), 2))),
    CONSTRAINT bank_transfers_check1 CHECK (((from_currency_code <> to_currency_code) OR ((amount_sent = amount_received) AND (transfer_exchange_rate = (1)::numeric)))),
    CONSTRAINT bank_transfers_check2 CHECK (((approved_by_employee_id IS NULL) OR (approved_by_employee_id <> requested_by_employee_id))),
    CONSTRAINT bank_transfers_check3 CHECK ((((transfer_status)::text <> ALL ((ARRAY['APPROVED'::character varying, 'POSTED'::character varying, 'COMPLETED'::character varying])::text[])) OR (approved_by_employee_id IS NOT NULL))),
    CONSTRAINT bank_transfers_check4 CHECK ((((transfer_status)::text = ANY ((ARRAY['POSTED'::character varying, 'COMPLETED'::character varying])::text[])) = (posted_at IS NOT NULL))),
    CONSTRAINT bank_transfers_check5 CHECK ((((transfer_status)::text = 'COMPLETED'::text) = (completed_at IS NOT NULL))),
    CONSTRAINT bank_transfers_check6 CHECK (((completed_at IS NULL) OR (completed_at >= posted_at))),
    CONSTRAINT bank_transfers_check7 CHECK (((transfer_fee = (0)::numeric) OR (fee_currency_code IS NOT NULL))),
    CONSTRAINT bank_transfers_fee_value_gbp_check CHECK ((fee_value_gbp >= (0)::numeric)),
    CONSTRAINT bank_transfers_received_value_gbp_check CHECK ((received_value_gbp > (0)::numeric)),
    CONSTRAINT bank_transfers_sent_value_gbp_check CHECK ((sent_value_gbp > (0)::numeric)),
    CONSTRAINT bank_transfers_transfer_exchange_rate_check CHECK ((transfer_exchange_rate > (0)::numeric)),
    CONSTRAINT bank_transfers_transfer_fee_check CHECK ((transfer_fee >= (0)::numeric)),
    CONSTRAINT bank_transfers_transfer_status_check CHECK (((transfer_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'COMPLETED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT chk_bank_transfers_distinct_accounts CHECK ((from_bank_account_id <> to_bank_account_id))
);


--
-- Name: bank_transfers_bank_transfer_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.bank_transfers ALTER COLUMN bank_transfer_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.bank_transfers_bank_transfer_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: branches; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.branches (
    branch_id bigint NOT NULL,
    branch_code character varying(20) NOT NULL,
    branch_name character varying(100) NOT NULL,
    branch_type character varying(25) NOT NULL,
    manager_id bigint,
    address_line character varying(200),
    city character varying(100) NOT NULL,
    region character varying(100),
    postcode character varying(20),
    country_code character(2) DEFAULT 'GB'::bpchar NOT NULL,
    contact_number character varying(30),
    opened_date date NOT NULL,
    closed_date date,
    branch_status character varying(15) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_branches_closure CHECK ((((branch_status)::text = 'CLOSED'::text) = (closed_date IS NOT NULL))),
    CONSTRAINT chk_branches_country CHECK ((country_code ~ '^[A-Z]{2}$'::text)),
    CONSTRAINT chk_branches_dates CHECK (((closed_date IS NULL) OR (closed_date >= opened_date))),
    CONSTRAINT chk_branches_status CHECK (((branch_status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'INACTIVE'::character varying, 'CLOSED'::character varying])::text[]))),
    CONSTRAINT chk_branches_type CHECK (((branch_type)::text = ANY ((ARRAY['HEAD_OFFICE'::character varying, 'RETAIL'::character varying, 'WHOLESALE'::character varying, 'MIXED'::character varying, 'DISTRIBUTION'::character varying])::text[])))
);


--
-- Name: TABLE branches; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.branches IS 'Retail, wholesale, distribution and administrative
business locations.';


--
-- Name: branches_branch_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.branches ALTER COLUMN branch_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.branches_branch_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: budget_versions; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.budget_versions (
    budget_version_id bigint NOT NULL,
    budget_version_code character varying(50) NOT NULL,
    budget_version_name character varying(100) NOT NULL,
    fiscal_year integer NOT NULL,
    version_number integer NOT NULL,
    budget_type character varying(30) NOT NULL,
    scenario_type character varying(30) NOT NULL,
    forecast_as_of_date date,
    parent_budget_version_id bigint,
    budget_status character varying(30) DEFAULT 'DRAFT'::character varying NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    is_baseline boolean DEFAULT false NOT NULL,
    prepared_by_employee_id bigint NOT NULL,
    approved_by_employee_id bigint,
    approved_at timestamp with time zone,
    description text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT budget_versions_budget_status_check CHECK (((budget_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'ARCHIVED'::character varying])::text[]))),
    CONSTRAINT budget_versions_budget_type_check CHECK (((budget_type)::text = ANY ((ARRAY['BUDGET'::character varying, 'FORECAST'::character varying])::text[]))),
    CONSTRAINT budget_versions_check CHECK (((approved_at IS NULL) = (approved_by_employee_id IS NULL))),
    CONSTRAINT budget_versions_check1 CHECK (((approved_by_employee_id IS NULL) OR (approved_by_employee_id <> prepared_by_employee_id))),
    CONSTRAINT budget_versions_check2 CHECK ((((budget_status)::text <> 'APPROVED'::text) OR (approved_at IS NOT NULL))),
    CONSTRAINT budget_versions_check3 CHECK (((NOT is_baseline) OR ((budget_type)::text = 'BUDGET'::text))),
    CONSTRAINT budget_versions_check4 CHECK ((((budget_type)::text <> 'FORECAST'::text) OR (forecast_as_of_date IS NOT NULL))),
    CONSTRAINT budget_versions_currency_code_check CHECK ((currency_code = 'GBP'::bpchar)),
    CONSTRAINT budget_versions_scenario_type_check CHECK (((scenario_type)::text = ANY ((ARRAY['BASE'::character varying, 'OPTIMISTIC'::character varying, 'PESSIMISTIC'::character varying])::text[]))),
    CONSTRAINT budget_versions_version_number_check CHECK ((version_number > 0))
);


--
-- Name: budget_versions_budget_version_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.budget_versions ALTER COLUMN budget_version_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.budget_versions_budget_version_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: budgets; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.budgets (
    budget_id bigint NOT NULL,
    budget_version_id bigint NOT NULL,
    fiscal_period_id bigint NOT NULL,
    account_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    department_id bigint,
    budget_amount_gbp numeric(18,2) NOT NULL,
    budget_quantity numeric(15,3),
    budget_unit_amount numeric(18,4),
    planning_method character varying(30),
    assumption_notes text,
    created_by_employee_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: budgets_budget_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.budgets ALTER COLUMN budget_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.budgets_budget_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: currencies; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.currencies (
    currency_code character(3) NOT NULL,
    currency_name character varying(100) NOT NULL,
    currency_symbol character varying(10),
    decimal_places smallint DEFAULT 2 NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_currencies_code CHECK ((currency_code ~ '^[A-Z]{3}$'::text)),
    CONSTRAINT chk_currencies_decimal_places CHECK ((decimal_places = 2))
);


--
-- Name: TABLE currencies; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.currencies IS 'Supported currencies used in financial transactions.';


--
-- Name: customer_credit_note_allocations; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_credit_note_allocations (
    customer_credit_note_allocation_id bigint CONSTRAINT customer_credit_note_alloca_customer_credit_note_alloc_not_null NOT NULL,
    allocation_reference character varying(50) NOT NULL,
    customer_credit_note_id bigint CONSTRAINT customer_credit_note_allocatio_customer_credit_note_id_not_null NOT NULL,
    customer_invoice_id bigint NOT NULL,
    customer_id bigint NOT NULL,
    currency_code character(3) NOT NULL,
    allocation_date date NOT NULL,
    allocation_type character varying(15) DEFAULT 'APPLICATION'::character varying NOT NULL,
    allocated_amount numeric(18,2) NOT NULL,
    signed_amount numeric(18,2) GENERATED ALWAYS AS (
CASE
    WHEN ((allocation_type)::text = 'APPLICATION'::text) THEN allocated_amount
    ELSE (- allocated_amount)
END) STORED,
    reversal_of_allocation_id bigint,
    performed_by_employee_id bigint,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_credit_note_allocations_amount CHECK ((allocated_amount > (0)::numeric)),
    CONSTRAINT chk_customer_credit_note_allocations_reversal CHECK ((((allocation_type)::text = 'REVERSAL'::text) = (reversal_of_allocation_id IS NOT NULL))),
    CONSTRAINT chk_customer_credit_note_allocations_self_reversal CHECK (((reversal_of_allocation_id IS NULL) OR (reversal_of_allocation_id <> customer_credit_note_allocation_id))),
    CONSTRAINT chk_customer_credit_note_allocations_type CHECK (((allocation_type)::text = ANY ((ARRAY['APPLICATION'::character varying, 'REVERSAL'::character varying])::text[])))
);


--
-- Name: customer_credit_note_allocati_customer_credit_note_allocati_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_credit_note_allocations ALTER COLUMN customer_credit_note_allocation_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_credit_note_allocati_customer_credit_note_allocati_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_credit_note_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_credit_note_items (
    customer_credit_note_item_id bigint CONSTRAINT customer_credit_note_items_customer_credit_note_item_i_not_null NOT NULL,
    customer_credit_note_id bigint NOT NULL,
    line_number integer NOT NULL,
    product_id bigint,
    line_description text,
    sales_order_item_id bigint,
    quantity numeric(15,3) NOT NULL,
    unit_price numeric(18,4) NOT NULL,
    gross_amount numeric(18,2) GENERATED ALWAYS AS (round((quantity * unit_price), 2)) STORED,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount numeric(18,2) GENERATED ALWAYS AS ((round((quantity * unit_price), 2) - discount_amount)) STORED,
    tax_rate_id bigint,
    tax_rate_applied numeric(8,4) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    line_total numeric(18,2) GENERATED ALWAYS AS (((round((quantity * unit_price), 2) - discount_amount) + tax_amount)) STORED,
    customer_invoice_item_id bigint,
    credit_reason character varying(25) NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_credit_note_items_description CHECK (((product_id IS NOT NULL) OR (NULLIF(btrim(line_description), ''::text) IS NOT NULL))),
    CONSTRAINT chk_customer_credit_note_items_discount CHECK (((discount_amount >= (0)::numeric) AND (discount_amount <= gross_amount))),
    CONSTRAINT chk_customer_credit_note_items_line CHECK ((line_number > 0)),
    CONSTRAINT chk_customer_credit_note_items_price CHECK ((unit_price >= (0)::numeric)),
    CONSTRAINT chk_customer_credit_note_items_quantity CHECK ((quantity > (0)::numeric)),
    CONSTRAINT chk_customer_credit_note_items_reason CHECK (((credit_reason)::text = ANY ((ARRAY['RETURN'::character varying, 'PRICE_ADJUSTMENT'::character varying, 'BILLING_ERROR'::character varying, 'DISCOUNT'::character varying, 'OTHER'::character varying])::text[]))),
    CONSTRAINT chk_customer_credit_note_items_tax CHECK ((((tax_rate_applied >= (0)::numeric) AND (tax_rate_applied <= (100)::numeric)) AND (tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2)))),
    CONSTRAINT chk_customer_credit_note_items_tax_reference CHECK (((tax_rate_id IS NOT NULL) OR ((tax_rate_applied = (0)::numeric) AND (tax_amount = (0)::numeric))))
);


--
-- Name: customer_credit_note_items_customer_credit_note_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_credit_note_items ALTER COLUMN customer_credit_note_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_credit_note_items_customer_credit_note_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_credit_notes; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_credit_notes (
    customer_credit_note_id bigint NOT NULL,
    credit_note_number character varying(50) NOT NULL,
    customer_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    customer_invoice_id bigint,
    credit_note_date date NOT NULL,
    accounting_date date,
    credit_reason text NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    subtotal_amount numeric(18,2) DEFAULT 0 NOT NULL,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    shipping_amount numeric(18,2) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    total_amount numeric(18,2) GENERATED ALWAYS AS ((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount)) STORED,
    total_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_credit_notes_amounts CHECK (((subtotal_amount >= (0)::numeric) AND ((discount_amount >= (0)::numeric) AND (discount_amount <= subtotal_amount)) AND (shipping_amount >= (0)::numeric) AND (tax_amount >= (0)::numeric))),
    CONSTRAINT chk_customer_credit_notes_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_customer_credit_notes_dates CHECK (((accounting_date IS NULL) OR (accounting_date >= credit_note_date))),
    CONSTRAINT chk_customer_credit_notes_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_customer_credit_notes_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_customer_credit_notes_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_customer_credit_notes_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_customer_credit_notes_reason CHECK ((btrim(credit_reason) <> ''::text)),
    CONSTRAINT chk_customer_credit_notes_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_customer_credit_notes_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: customer_credit_notes_customer_credit_note_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_credit_notes ALTER COLUMN customer_credit_note_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_credit_notes_customer_credit_note_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_invoice_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_invoice_items (
    customer_invoice_item_id bigint NOT NULL,
    customer_invoice_id bigint NOT NULL,
    line_number integer NOT NULL,
    product_id bigint,
    line_description text,
    sales_order_item_id bigint,
    quantity numeric(15,3) NOT NULL,
    unit_price numeric(18,4) NOT NULL,
    gross_amount numeric(18,2) GENERATED ALWAYS AS (round((quantity * unit_price), 2)) STORED,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount numeric(18,2) GENERATED ALWAYS AS ((round((quantity * unit_price), 2) - discount_amount)) STORED,
    tax_rate_id bigint,
    tax_rate_applied numeric(8,4) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    line_total numeric(18,2) GENERATED ALWAYS AS (((round((quantity * unit_price), 2) - discount_amount) + tax_amount)) STORED,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_invoice_items_description CHECK (((product_id IS NOT NULL) OR (NULLIF(btrim(line_description), ''::text) IS NOT NULL))),
    CONSTRAINT chk_customer_invoice_items_discount CHECK (((discount_amount >= (0)::numeric) AND (discount_amount <= gross_amount))),
    CONSTRAINT chk_customer_invoice_items_line CHECK ((line_number > 0)),
    CONSTRAINT chk_customer_invoice_items_price CHECK ((unit_price >= (0)::numeric)),
    CONSTRAINT chk_customer_invoice_items_quantity CHECK ((quantity > (0)::numeric)),
    CONSTRAINT chk_customer_invoice_items_tax CHECK ((((tax_rate_applied >= (0)::numeric) AND (tax_rate_applied <= (100)::numeric)) AND (tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2)))),
    CONSTRAINT chk_customer_invoice_items_tax_reference CHECK (((tax_rate_id IS NOT NULL) OR ((tax_rate_applied = (0)::numeric) AND (tax_amount = (0)::numeric))))
);


--
-- Name: customer_invoice_items_customer_invoice_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_invoice_items ALTER COLUMN customer_invoice_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_invoice_items_customer_invoice_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_invoices; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_invoices (
    customer_invoice_id bigint NOT NULL,
    invoice_number character varying(50) NOT NULL,
    customer_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    sales_order_id bigint,
    invoice_date date NOT NULL,
    due_date date NOT NULL,
    accounting_date date,
    payment_terms_days smallint DEFAULT 30 NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    subtotal_amount numeric(18,2) DEFAULT 0 NOT NULL,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    shipping_amount numeric(18,2) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    total_amount numeric(18,2) GENERATED ALWAYS AS ((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount)) STORED,
    total_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_invoices_amounts CHECK (((subtotal_amount >= (0)::numeric) AND ((discount_amount >= (0)::numeric) AND (discount_amount <= subtotal_amount)) AND (shipping_amount >= (0)::numeric) AND (tax_amount >= (0)::numeric))),
    CONSTRAINT chk_customer_invoices_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_customer_invoices_dates CHECK (((due_date >= invoice_date) AND ((accounting_date IS NULL) OR (accounting_date >= invoice_date)))),
    CONSTRAINT chk_customer_invoices_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_customer_invoices_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_customer_invoices_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_customer_invoices_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_customer_invoices_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_customer_invoices_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT chk_customer_invoices_terms CHECK (((payment_terms_days >= 0) AND (payment_terms_days <= 180)))
);


--
-- Name: customer_invoices_customer_invoice_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_invoices ALTER COLUMN customer_invoice_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_invoices_customer_invoice_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_payment_allocations; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_payment_allocations (
    customer_payment_allocation_id bigint CONSTRAINT customer_payment_allocation_customer_payment_allocatio_not_null NOT NULL,
    allocation_reference character varying(50) NOT NULL,
    customer_payment_id bigint NOT NULL,
    customer_invoice_id bigint NOT NULL,
    customer_id bigint NOT NULL,
    currency_code character(3) NOT NULL,
    allocation_date date NOT NULL,
    allocation_type character varying(15) DEFAULT 'APPLICATION'::character varying NOT NULL,
    allocated_amount numeric(18,2) NOT NULL,
    signed_amount numeric(18,2) GENERATED ALWAYS AS (
CASE
    WHEN ((allocation_type)::text = 'APPLICATION'::text) THEN allocated_amount
    ELSE (- allocated_amount)
END) STORED,
    reversal_of_allocation_id bigint,
    performed_by_employee_id bigint,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_payment_allocations_amount CHECK ((allocated_amount > (0)::numeric)),
    CONSTRAINT chk_customer_payment_allocations_reversal CHECK ((((allocation_type)::text = 'REVERSAL'::text) = (reversal_of_allocation_id IS NOT NULL))),
    CONSTRAINT chk_customer_payment_allocations_self_reversal CHECK (((reversal_of_allocation_id IS NULL) OR (reversal_of_allocation_id <> customer_payment_allocation_id))),
    CONSTRAINT chk_customer_payment_allocations_type CHECK (((allocation_type)::text = ANY ((ARRAY['APPLICATION'::character varying, 'REVERSAL'::character varying])::text[])))
);


--
-- Name: customer_payment_allocations_customer_payment_allocation_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_payment_allocations ALTER COLUMN customer_payment_allocation_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_payment_allocations_customer_payment_allocation_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_payments; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_payments (
    customer_payment_id bigint NOT NULL,
    payment_reference character varying(50) NOT NULL,
    customer_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    payment_date date NOT NULL,
    accounting_date date,
    payment_method_id bigint NOT NULL,
    bank_account_id bigint,
    external_reference character varying(100),
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    amount numeric(18,2) NOT NULL,
    amount_gbp numeric(18,2) GENERATED ALWAYS AS (round((amount * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_payments_amount CHECK ((amount > (0)::numeric)),
    CONSTRAINT chk_customer_payments_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_customer_payments_dates CHECK (((accounting_date IS NULL) OR (accounting_date >= payment_date))),
    CONSTRAINT chk_customer_payments_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_customer_payments_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_customer_payments_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_customer_payments_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_customer_payments_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_customer_payments_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: customer_payments_customer_payment_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_payments ALTER COLUMN customer_payment_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_payments_customer_payment_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_refunds; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customer_refunds (
    customer_refund_id bigint NOT NULL,
    refund_reference character varying(50) NOT NULL,
    customer_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    customer_payment_id bigint,
    customer_credit_note_id bigint,
    refund_date date NOT NULL,
    accounting_date date,
    refund_reason text NOT NULL,
    payment_method_id bigint NOT NULL,
    bank_account_id bigint,
    external_reference character varying(100),
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    amount numeric(18,2) NOT NULL,
    amount_gbp numeric(18,2) GENERATED ALWAYS AS (round((amount * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customer_refunds_amount CHECK ((amount > (0)::numeric)),
    CONSTRAINT chk_customer_refunds_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_customer_refunds_dates CHECK (((accounting_date IS NULL) OR (accounting_date >= refund_date))),
    CONSTRAINT chk_customer_refunds_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_customer_refunds_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_customer_refunds_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_customer_refunds_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_customer_refunds_reason CHECK ((btrim(refund_reason) <> ''::text)),
    CONSTRAINT chk_customer_refunds_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_customer_refunds_source_choice CHECK ((num_nonnulls(customer_payment_id, customer_credit_note_id) = 1)),
    CONSTRAINT chk_customer_refunds_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: customer_refunds_customer_refund_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customer_refunds ALTER COLUMN customer_refund_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customer_refunds_customer_refund_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customers; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.customers (
    customer_id bigint NOT NULL,
    customer_code character varying(25) NOT NULL,
    customer_type character varying(15) NOT NULL,
    customer_name character varying(150) NOT NULL,
    company_name character varying(150),
    email character varying(150),
    phone_number character varying(30),
    address_line character varying(200),
    city character varying(100),
    region character varying(100),
    postcode character varying(20),
    country_code character(2) DEFAULT 'GB'::bpchar NOT NULL,
    registration_date date NOT NULL,
    home_branch_id bigint,
    account_manager_id bigint,
    customer_segment character varying(30),
    credit_limit numeric(18,2) DEFAULT 0 NOT NULL,
    credit_limit_currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    payment_terms_days smallint DEFAULT 0 NOT NULL,
    preferred_currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    credit_risk_rating character varying(15),
    customer_status character varying(15) DEFAULT 'ACTIVE'::character varying NOT NULL,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_customers_country CHECK ((country_code ~ '^[A-Z]{2}$'::text)),
    CONSTRAINT chk_customers_credit_limit CHECK ((credit_limit >= (0)::numeric)),
    CONSTRAINT chk_customers_credit_risk CHECK (((credit_risk_rating)::text = ANY ((ARRAY['LOW'::character varying, 'MEDIUM'::character varying, 'HIGH'::character varying, 'VERY_HIGH'::character varying, 'UNRATED'::character varying])::text[]))),
    CONSTRAINT chk_customers_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_customers_payment_terms CHECK (((payment_terms_days >= 0) AND (payment_terms_days <= 180))),
    CONSTRAINT chk_customers_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_customers_status CHECK (((customer_status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'INACTIVE'::character varying, 'SUSPENDED'::character varying, 'CLOSED'::character varying])::text[]))),
    CONSTRAINT chk_customers_type CHECK (((customer_type)::text = ANY ((ARRAY['RETAIL'::character varying, 'WHOLESALE'::character varying])::text[])))
);


--
-- Name: TABLE customers; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.customers IS 'Retail and wholesale customer master records, credit
terms, segmentation and source provenance.';


--
-- Name: customers_customer_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.customers ALTER COLUMN customer_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.customers_customer_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: departments; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.departments (
    department_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    department_code character varying(25) NOT NULL,
    department_name character varying(100) NOT NULL,
    department_type character varying(30) NOT NULL,
    parent_department_id bigint,
    manager_id bigint,
    cost_centre_code character varying(30) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_departments_self_parent CHECK (((parent_department_id IS NULL) OR (parent_department_id <> department_id))),
    CONSTRAINT chk_departments_type CHECK (((department_type)::text = ANY ((ARRAY['FINANCE'::character varying, 'SALES'::character varying, 'PROCUREMENT'::character varying, 'OPERATIONS'::character varying, 'WAREHOUSE'::character varying, 'LOGISTICS'::character varying, 'MARKETING'::character varying, 'HR'::character varying, 'IT'::character varying, 'CUSTOMER_SERVICE'::character varying, 'ADMINISTRATION'::character varying, 'OTHER'::character varying])::text[])))
);


--
-- Name: TABLE departments; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.departments IS 'Branch-specific departments, organisational hierarchy
and financial cost centres.';


--
-- Name: departments_department_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.departments ALTER COLUMN department_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.departments_department_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: employees; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.employees (
    employee_id bigint NOT NULL,
    employee_code character varying(25) NOT NULL,
    first_name character varying(75) NOT NULL,
    last_name character varying(75) NOT NULL,
    email character varying(150),
    branch_id bigint NOT NULL,
    department_id bigint NOT NULL,
    manager_id bigint,
    job_title character varying(100) NOT NULL,
    employment_type character varying(20) NOT NULL,
    hire_date date NOT NULL,
    termination_date date,
    annual_salary numeric(18,2),
    salary_currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    employment_status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_employees_dates CHECK (((termination_date IS NULL) OR (termination_date >= hire_date))),
    CONSTRAINT chk_employees_employment_type CHECK (((employment_type)::text = ANY ((ARRAY['FULL_TIME'::character varying, 'PART_TIME'::character varying, 'CONTRACT'::character varying, 'TEMPORARY'::character varying])::text[]))),
    CONSTRAINT chk_employees_salary CHECK (((annual_salary IS NULL) OR (annual_salary >= (0)::numeric))),
    CONSTRAINT chk_employees_self_manager CHECK (((manager_id IS NULL) OR (manager_id <> employee_id))),
    CONSTRAINT chk_employees_status CHECK (((employment_status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'ON_LEAVE'::character varying, 'SUSPENDED'::character varying, 'TERMINATED'::character varying])::text[]))),
    CONSTRAINT chk_employees_termination CHECK ((((employment_status)::text = 'TERMINATED'::text) = (termination_date IS NOT NULL)))
);


--
-- Name: TABLE employees; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.employees IS 'Employee master records, current organisational
assignments and management relationships.';


--
-- Name: employees_employee_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.employees ALTER COLUMN employee_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.employees_employee_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: exchange_rates; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.exchange_rates (
    exchange_rate_id bigint NOT NULL,
    base_currency_code character(3) NOT NULL,
    quote_currency_code character(3) NOT NULL,
    effective_date date NOT NULL,
    rate_type character varying(25) NOT NULL,
    exchange_rate numeric(18,8) NOT NULL,
    rate_source character varying(100),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_exchange_rates_currency_pair CHECK ((base_currency_code <> quote_currency_code)),
    CONSTRAINT chk_exchange_rates_positive CHECK ((exchange_rate > (0)::numeric)),
    CONSTRAINT chk_exchange_rates_type CHECK (((rate_type)::text = ANY ((ARRAY['SPOT'::character varying, 'MONTHLY_AVERAGE'::character varying, 'MONTH_END'::character varying, 'BUDGET'::character varying])::text[])))
);


--
-- Name: TABLE exchange_rates; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.exchange_rates IS 'Historical and planning exchange rates by currency
pair, effective date and rate type.';


--
-- Name: COLUMN exchange_rates.exchange_rate; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.exchange_rates.exchange_rate IS 'Number of quote currency units per one base currency unit.';


--
-- Name: exchange_rates_exchange_rate_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.exchange_rates ALTER COLUMN exchange_rate_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.exchange_rates_exchange_rate_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: expense_categories; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.expense_categories (
    expense_category_id bigint NOT NULL,
    category_code character varying(30) NOT NULL,
    category_name character varying(100) NOT NULL,
    parent_category_id bigint,
    default_account_id bigint NOT NULL,
    expense_type character varying(30) NOT NULL,
    cost_behaviour character varying(30) NOT NULL,
    description text,
    requires_approval boolean DEFAULT true NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT expense_categories_cost_behaviour_check CHECK (((cost_behaviour)::text = ANY ((ARRAY['FIXED'::character varying, 'VARIABLE'::character varying, 'MIXED'::character varying])::text[])))
);


--
-- Name: expense_categories_expense_category_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.expense_categories ALTER COLUMN expense_category_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.expense_categories_expense_category_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: expenses; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.expenses (
    expense_id bigint NOT NULL,
    expense_reference character varying(50) NOT NULL,
    expense_category_id bigint NOT NULL,
    account_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    department_id bigint,
    employee_id bigint,
    supplier_id bigint,
    expense_date date NOT NULL,
    payment_date date,
    expense_description text NOT NULL,
    expense_status character varying(30) DEFAULT 'DRAFT'::character varying NOT NULL,
    payment_method_id bigint,
    bank_account_id bigint,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    net_amount numeric(18,2) NOT NULL,
    tax_rate_id bigint,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    recoverable_tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    gross_amount numeric(18,2) GENERATED ALWAYS AS ((net_amount + tax_amount)) STORED,
    gross_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((net_amount + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    recognised_cost numeric(18,2) GENERATED ALWAYS AS (((net_amount + tax_amount) - recoverable_tax_amount)) STORED,
    receipt_reference character varying(100),
    approved_by_employee_id bigint,
    approved_at timestamp with time zone,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_expenses_recoverable_tax CHECK (((recoverable_tax_amount >= (0)::numeric) AND (recoverable_tax_amount <= tax_amount))),
    CONSTRAINT expenses_check CHECK (((exchange_rate_to_gbp > (0)::numeric) AND (((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL))))),
    CONSTRAINT expenses_check1 CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT expenses_check2 CHECK (((payment_date IS NULL) OR (payment_date >= expense_date))),
    CONSTRAINT expenses_check3 CHECK (((approved_at IS NULL) = (approved_by_employee_id IS NULL))),
    CONSTRAINT expenses_check4 CHECK ((((expense_status)::text <> ALL ((ARRAY['APPROVED'::character varying, 'POSTED'::character varying])::text[])) OR (approved_at IS NOT NULL))),
    CONSTRAINT expenses_check5 CHECK ((((expense_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT expenses_data_origin_check CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT expenses_expense_status_check CHECK (((expense_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT expenses_net_amount_check CHECK ((net_amount > (0)::numeric)),
    CONSTRAINT expenses_tax_amount_check CHECK ((tax_amount >= (0)::numeric))
);


--
-- Name: expenses_expense_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.expenses ALTER COLUMN expense_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.expenses_expense_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: fiscal_periods_fiscal_period_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.fiscal_periods ALTER COLUMN fiscal_period_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.fiscal_periods_fiscal_period_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: fixed_asset_categories; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.fixed_asset_categories (
    asset_category_id bigint NOT NULL,
    category_code character varying(30) NOT NULL,
    category_name character varying(100) NOT NULL,
    parent_category_id bigint,
    asset_account_id bigint NOT NULL,
    accumulated_depreciation_account_id bigint,
    depreciation_expense_account_id bigint,
    impairment_expense_account_id bigint,
    accumulated_impairment_account_id bigint,
    disposal_gain_account_id bigint NOT NULL,
    disposal_loss_account_id bigint NOT NULL,
    default_depreciation_method character varying(20) NOT NULL,
    default_useful_life_months integer,
    default_depreciation_rate_pct numeric(8,4),
    default_residual_value_pct numeric(8,4) DEFAULT 0 NOT NULL,
    capitalisation_threshold_gbp numeric(18,2) DEFAULT 0 NOT NULL,
    is_depreciable boolean DEFAULT true NOT NULL,
    description text,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_asset_category_policy CHECK (((is_depreciable AND ((default_depreciation_method)::text <> 'NONE'::text) AND (default_useful_life_months IS NOT NULL) AND (default_useful_life_months > 0) AND (accumulated_depreciation_account_id IS NOT NULL) AND (depreciation_expense_account_id IS NOT NULL)) OR ((NOT is_depreciable) AND ((default_depreciation_method)::text = 'NONE'::text) AND (default_useful_life_months IS NULL)))),
    CONSTRAINT fixed_asset_categories_capitalisation_threshold_gbp_check CHECK ((capitalisation_threshold_gbp >= (0)::numeric)),
    CONSTRAINT fixed_asset_categories_check CHECK ((parent_category_id IS DISTINCT FROM asset_category_id)),
    CONSTRAINT fixed_asset_categories_check1 CHECK (((((default_depreciation_method)::text = 'DECLINING_BALANCE'::text) AND (default_depreciation_rate_pct IS NOT NULL) AND (default_depreciation_rate_pct > (0)::numeric) AND (default_depreciation_rate_pct <= (100)::numeric)) OR (((default_depreciation_method)::text <> 'DECLINING_BALANCE'::text) AND (default_depreciation_rate_pct IS NULL)))),
    CONSTRAINT fixed_asset_categories_default_depreciation_method_check CHECK (((default_depreciation_method)::text = ANY ((ARRAY['STRAIGHT_LINE'::character varying, 'DECLINING_BALANCE'::character varying, 'NONE'::character varying])::text[]))),
    CONSTRAINT fixed_asset_categories_default_residual_value_pct_check CHECK (((default_residual_value_pct >= (0)::numeric) AND (default_residual_value_pct <= (100)::numeric)))
);


--
-- Name: fixed_asset_categories_asset_category_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.fixed_asset_categories ALTER COLUMN asset_category_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.fixed_asset_categories_asset_category_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: fixed_asset_transactions_asset_transaction_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.fixed_asset_transactions ALTER COLUMN asset_transaction_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.fixed_asset_transactions_asset_transaction_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: fixed_assets_asset_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.fixed_assets ALTER COLUMN asset_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.fixed_assets_asset_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inventory_balances_inventory_balance_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.inventory_balances ALTER COLUMN inventory_balance_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.inventory_balances_inventory_balance_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inventory_movements_inventory_movement_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.inventory_movements ALTER COLUMN inventory_movement_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.inventory_movements_inventory_movement_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: journal_entries_journal_entry_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.journal_entries ALTER COLUMN journal_entry_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.journal_entries_journal_entry_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: journal_entry_lines_journal_entry_line_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.journal_entry_lines ALTER COLUMN journal_entry_line_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.journal_entry_lines_journal_entry_line_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: loan_repayment_schedules; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.loan_repayment_schedules (
    schedule_id bigint NOT NULL,
    loan_id bigint NOT NULL,
    schedule_version integer DEFAULT 1 NOT NULL,
    version_effective_date date NOT NULL,
    installment_number integer NOT NULL,
    due_date date NOT NULL,
    interest_period_start date NOT NULL,
    interest_period_end date NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    opening_principal numeric(18,2) NOT NULL,
    applied_interest_rate_pct numeric(8,4) NOT NULL,
    scheduled_principal numeric(18,2) NOT NULL,
    scheduled_interest numeric(18,2) NOT NULL,
    scheduled_fees numeric(18,2) DEFAULT 0 NOT NULL,
    scheduled_total_payment numeric(18,2) GENERATED ALWAYS AS (((scheduled_principal + scheduled_interest) + scheduled_fees)) STORED,
    closing_principal numeric(18,2) NOT NULL,
    schedule_status character varying(20) DEFAULT 'SCHEDULED'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_loan_schedule_principal CHECK (((closing_principal = (opening_principal - scheduled_principal)) AND (closing_principal >= (0)::numeric))),
    CONSTRAINT loan_repayment_schedules_applied_interest_rate_pct_check CHECK (((applied_interest_rate_pct >= (0)::numeric) AND (applied_interest_rate_pct <= (100)::numeric))),
    CONSTRAINT loan_repayment_schedules_check CHECK (((interest_period_start < interest_period_end) AND (interest_period_end <= due_date) AND (version_effective_date <= due_date))),
    CONSTRAINT loan_repayment_schedules_installment_number_check CHECK ((installment_number > 0)),
    CONSTRAINT loan_repayment_schedules_opening_principal_check CHECK ((opening_principal >= (0)::numeric)),
    CONSTRAINT loan_repayment_schedules_schedule_status_check CHECK (((schedule_status)::text = ANY ((ARRAY['SCHEDULED'::character varying, 'CANCELLED'::character varying])::text[]))),
    CONSTRAINT loan_repayment_schedules_schedule_version_check CHECK ((schedule_version = 1)),
    CONSTRAINT loan_repayment_schedules_scheduled_fees_check CHECK ((scheduled_fees >= (0)::numeric)),
    CONSTRAINT loan_repayment_schedules_scheduled_interest_check CHECK ((scheduled_interest >= (0)::numeric)),
    CONSTRAINT loan_repayment_schedules_scheduled_principal_check CHECK ((scheduled_principal >= (0)::numeric))
);


--
-- Name: loan_repayment_schedules_schedule_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.loan_repayment_schedules ALTER COLUMN schedule_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.loan_repayment_schedules_schedule_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: loan_transactions_loan_transaction_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.loan_transactions ALTER COLUMN loan_transaction_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.loan_transactions_loan_transaction_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: loans_loan_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.loans ALTER COLUMN loan_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.loans_loan_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: payment_methods; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.payment_methods (
    payment_method_id bigint NOT NULL,
    method_code character varying(30) NOT NULL,
    method_name character varying(100) NOT NULL,
    method_category character varying(30) NOT NULL,
    is_electronic boolean DEFAULT false NOT NULL,
    requires_bank_account boolean DEFAULT false NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_payment_methods_category CHECK (((method_category)::text = ANY ((ARRAY['CASH'::character varying, 'CARD'::character varying, 'BANK_TRANSFER'::character varying, 'DIRECT_DEBIT'::character varying, 'CHEQUE'::character varying, 'DIGITAL_WALLET'::character varying, 'OTHER'::character varying])::text[])))
);


--
-- Name: TABLE payment_methods; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.payment_methods IS 'Reference classifications for customer payments,
supplier payments, expenses and refunds.';


--
-- Name: payment_methods_payment_method_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.payment_methods ALTER COLUMN payment_method_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.payment_methods_payment_method_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: product_categories; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.product_categories (
    category_id bigint NOT NULL,
    category_code character varying(25) NOT NULL,
    category_name character varying(100) NOT NULL,
    parent_category_id bigint,
    description text,
    default_tax_rate_id bigint,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_product_categories_self_parent CHECK (((parent_category_id IS NULL) OR (parent_category_id <> category_id)))
);


--
-- Name: TABLE product_categories; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.product_categories IS 'Hierarchical product categories and subcategories
used for commercial and financial reporting.';


--
-- Name: product_categories_category_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.product_categories ALTER COLUMN category_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.product_categories_category_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: products; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.products (
    product_id bigint NOT NULL,
    sku character varying(40) NOT NULL,
    product_name character varying(200) NOT NULL,
    category_id bigint NOT NULL,
    brand_name character varying(100),
    product_description text,
    unit_of_measure character varying(20) DEFAULT 'UNIT'::character varying NOT NULL,
    standard_unit_cost numeric(18,4) NOT NULL,
    retail_unit_price numeric(18,4) NOT NULL,
    wholesale_unit_price numeric(18,4),
    price_currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    default_tax_rate_id bigint NOT NULL,
    default_reorder_level numeric(15,3) DEFAULT 0 NOT NULL,
    default_reorder_quantity numeric(15,3) DEFAULT 0 NOT NULL,
    default_supplier_id bigint,
    launch_date date NOT NULL,
    discontinued_date date,
    product_status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_products_dates CHECK (((discontinued_date IS NULL) OR (discontinued_date >= launch_date))),
    CONSTRAINT chk_products_discontinued CHECK ((((product_status)::text = 'DISCONTINUED'::text) = (discontinued_date IS NOT NULL))),
    CONSTRAINT chk_products_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_products_reorder_level CHECK ((default_reorder_level >= (0)::numeric)),
    CONSTRAINT chk_products_reorder_quantity CHECK ((default_reorder_quantity >= (0)::numeric)),
    CONSTRAINT chk_products_retail_price CHECK ((retail_unit_price >= (0)::numeric)),
    CONSTRAINT chk_products_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_products_standard_cost CHECK ((standard_unit_cost >= (0)::numeric)),
    CONSTRAINT chk_products_status CHECK (((product_status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'INACTIVE'::character varying, 'DISCONTINUED'::character varying])::text[]))),
    CONSTRAINT chk_products_unit_of_measure CHECK (((unit_of_measure)::text = ANY ((ARRAY['UNIT'::character varying, 'PACK'::character varying, 'BOX'::character varying, 'CASE'::character varying, 'KG'::character varying, 'GRAM'::character varying, 'LITRE'::character varying, 'METRE'::character varying])::text[]))),
    CONSTRAINT chk_products_wholesale_price CHECK (((wholesale_unit_price IS NULL) OR (wholesale_unit_price >= (0)::numeric)))
);


--
-- Name: TABLE products; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.products IS 'Product catalogue containing current standard costs,
selling prices, stock policies and source provenance.';


--
-- Name: COLUMN products.standard_unit_cost; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.products.standard_unit_cost IS 'Current planning cost. Not the authoritative historical
cost of goods sold.';


--
-- Name: products_product_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.products ALTER COLUMN product_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.products_product_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.purchase_order_items (
    purchase_order_item_id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    line_number integer NOT NULL,
    product_id bigint,
    line_description text,
    item_type character varying(25) NOT NULL,
    quantity_ordered numeric(15,3) NOT NULL,
    quantity_received numeric(15,3) DEFAULT 0 NOT NULL,
    quantity_cancelled numeric(15,3) DEFAULT 0 NOT NULL,
    quantity_outstanding numeric(15,3) GENERATED ALWAYS AS (((quantity_ordered - quantity_received) - quantity_cancelled)) STORED,
    unit_cost numeric(18,4) NOT NULL,
    gross_amount numeric(18,2) GENERATED ALWAYS AS (round((quantity_ordered * unit_cost), 2)) STORED,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount numeric(18,2) GENERATED ALWAYS AS ((round((quantity_ordered * unit_cost), 2) - discount_amount)) STORED,
    tax_rate_id bigint,
    tax_rate_applied numeric(8,4) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    line_total numeric(18,2) GENERATED ALWAYS AS (((round((quantity_ordered * unit_cost), 2) - discount_amount) + tax_amount)) STORED,
    expected_delivery_date date,
    line_status character varying(25) DEFAULT 'PENDING'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_purchase_order_items_cancelled CHECK ((quantity_cancelled >= (0)::numeric)),
    CONSTRAINT chk_purchase_order_items_cost CHECK ((unit_cost >= (0)::numeric)),
    CONSTRAINT chk_purchase_order_items_description CHECK (((product_id IS NOT NULL) OR (NULLIF(btrim(line_description), ''::text) IS NOT NULL))),
    CONSTRAINT chk_purchase_order_items_discount CHECK (((discount_amount >= (0)::numeric) AND (discount_amount <= gross_amount))),
    CONSTRAINT chk_purchase_order_items_line_number CHECK ((line_number > 0)),
    CONSTRAINT chk_purchase_order_items_product CHECK ((((item_type)::text <> 'INVENTORY'::text) OR (product_id IS NOT NULL))),
    CONSTRAINT chk_purchase_order_items_quantity CHECK ((quantity_ordered > (0)::numeric)),
    CONSTRAINT chk_purchase_order_items_quantity_limit CHECK (((quantity_received + quantity_cancelled) <= quantity_ordered)),
    CONSTRAINT chk_purchase_order_items_received CHECK ((quantity_received >= (0)::numeric)),
    CONSTRAINT chk_purchase_order_items_status CHECK (((((line_status)::text = 'PENDING'::text) AND (quantity_received = (0)::numeric) AND (quantity_cancelled = (0)::numeric)) OR (((line_status)::text = 'PARTIALLY_RECEIVED'::text) AND (quantity_received > (0)::numeric) AND (quantity_outstanding > (0)::numeric)) OR (((line_status)::text = 'PARTIALLY_CANCELLED'::text) AND (quantity_received = (0)::numeric) AND (quantity_cancelled > (0)::numeric) AND (quantity_outstanding > (0)::numeric)) OR (((line_status)::text = 'RECEIVED'::text) AND (quantity_received = quantity_ordered)) OR (((line_status)::text = 'CANCELLED'::text) AND (quantity_cancelled = quantity_ordered)) OR (((line_status)::text = 'CLOSED'::text) AND (quantity_received > (0)::numeric) AND (quantity_cancelled > (0)::numeric) AND (quantity_outstanding = (0)::numeric)))),
    CONSTRAINT chk_purchase_order_items_tax_amount CHECK ((tax_amount >= (0)::numeric)),
    CONSTRAINT chk_purchase_order_items_tax_calculation CHECK ((tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2))),
    CONSTRAINT chk_purchase_order_items_tax_rate CHECK (((tax_rate_applied >= (0)::numeric) AND (tax_rate_applied <= (100)::numeric))),
    CONSTRAINT chk_purchase_order_items_tax_reference CHECK (((tax_rate_id IS NOT NULL) OR ((tax_rate_applied = (0)::numeric) AND (tax_amount = (0)::numeric)))),
    CONSTRAINT chk_purchase_order_items_type CHECK (((item_type)::text = ANY ((ARRAY['INVENTORY'::character varying, 'SUPPLY'::character varying, 'SERVICE'::character varying, 'FIXED_ASSET'::character varying])::text[])))
);


--
-- Name: TABLE purchase_order_items; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.purchase_order_items IS 'Purchase order lines for inventory, supplies, services
and fixed asset procurement.';


--
-- Name: purchase_order_items_purchase_order_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.purchase_order_items ALTER COLUMN purchase_order_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.purchase_order_items_purchase_order_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_orders; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.purchase_orders (
    purchase_order_id bigint NOT NULL,
    purchase_order_number character varying(40) NOT NULL,
    supplier_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    warehouse_id bigint,
    ordered_by_employee_id bigint NOT NULL,
    approved_by_employee_id bigint,
    order_date timestamp with time zone NOT NULL,
    approved_at timestamp with time zone,
    expected_delivery_date date,
    completed_at timestamp with time zone,
    cancelled_at timestamp with time zone,
    purchase_type character varying(25) NOT NULL,
    purchase_status character varying(25) DEFAULT 'DRAFT'::character varying NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    payment_terms_days smallint DEFAULT 30 NOT NULL,
    subtotal_amount numeric(18,2) DEFAULT 0 NOT NULL,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    shipping_amount numeric(18,2) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    total_amount numeric(18,2) GENERATED ALWAYS AS ((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount)) STORED,
    total_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    supplier_reference character varying(100),
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_purchase_orders_amounts CHECK (((subtotal_amount >= (0)::numeric) AND (discount_amount >= (0)::numeric) AND (shipping_amount >= (0)::numeric) AND (tax_amount >= (0)::numeric))),
    CONSTRAINT chk_purchase_orders_approval_date CHECK (((approved_at IS NULL) OR (approved_at >= order_date))),
    CONSTRAINT chk_purchase_orders_approval_pair CHECK (((approved_at IS NULL) = (approved_by_employee_id IS NULL))),
    CONSTRAINT chk_purchase_orders_approval_status CHECK ((((purchase_status)::text <> ALL ((ARRAY['APPROVED'::character varying, 'ORDERED'::character varying, 'PARTIALLY_RECEIVED'::character varying, 'RECEIVED'::character varying, 'COMPLETED'::character varying])::text[])) OR (approved_at IS NOT NULL))),
    CONSTRAINT chk_purchase_orders_cancellation_date CHECK (((cancelled_at IS NULL) OR (cancelled_at >= order_date))),
    CONSTRAINT chk_purchase_orders_cancellation_status CHECK ((((purchase_status)::text = 'CANCELLED'::text) = (cancelled_at IS NOT NULL))),
    CONSTRAINT chk_purchase_orders_completion_date CHECK (((completed_at IS NULL) OR (completed_at >= order_date))),
    CONSTRAINT chk_purchase_orders_completion_status CHECK ((((purchase_status)::text = 'COMPLETED'::text) = (completed_at IS NOT NULL))),
    CONSTRAINT chk_purchase_orders_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_purchase_orders_delivery_date CHECK (((expected_delivery_date IS NULL) OR (expected_delivery_date >= ((order_date AT TIME ZONE 'Europe/London'::text))::date))),
    CONSTRAINT chk_purchase_orders_discount CHECK ((discount_amount <= subtotal_amount)),
    CONSTRAINT chk_purchase_orders_exchange_rate CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_purchase_orders_independent_approval CHECK (((approved_by_employee_id IS NULL) OR (approved_by_employee_id <> ordered_by_employee_id))),
    CONSTRAINT chk_purchase_orders_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_purchase_orders_payment_terms CHECK (((payment_terms_days >= 0) AND (payment_terms_days <= 180))),
    CONSTRAINT chk_purchase_orders_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_purchase_orders_status CHECK (((purchase_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'PENDING_APPROVAL'::character varying, 'APPROVED'::character varying, 'ORDERED'::character varying, 'PARTIALLY_RECEIVED'::character varying, 'RECEIVED'::character varying, 'COMPLETED'::character varying, 'CANCELLED'::character varying])::text[]))),
    CONSTRAINT chk_purchase_orders_type CHECK (((purchase_type)::text = ANY ((ARRAY['INVENTORY'::character varying, 'SUPPLY'::character varying, 'SERVICE'::character varying, 'FIXED_ASSET'::character varying, 'MIXED'::character varying])::text[]))),
    CONSTRAINT chk_purchase_orders_warehouse CHECK ((((purchase_type)::text <> 'INVENTORY'::text) OR (warehouse_id IS NOT NULL)))
);


--
-- Name: TABLE purchase_orders; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.purchase_orders IS 'Supplier purchase order headers containing procurement
commitments, approvals, delivery and financial details.';


--
-- Name: COLUMN purchase_orders.total_amount; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.purchase_orders.total_amount IS 'Original purchase commitment including tax and shipping.
Not necessarily an incurred expense or cash payment.';


--
-- Name: purchase_orders_purchase_order_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.purchase_orders ALTER COLUMN purchase_order_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.purchase_orders_purchase_order_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_order_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.sales_order_items (
    sales_order_item_id bigint NOT NULL,
    sales_order_id bigint NOT NULL,
    line_number integer NOT NULL,
    product_id bigint NOT NULL,
    warehouse_id bigint,
    quantity_ordered numeric(15,3) NOT NULL,
    quantity_fulfilled numeric(15,3) DEFAULT 0 NOT NULL,
    quantity_cancelled numeric(15,3) DEFAULT 0 NOT NULL,
    quantity_outstanding numeric(15,3) GENERATED ALWAYS AS (((quantity_ordered - quantity_fulfilled) - quantity_cancelled)) STORED,
    unit_price numeric(18,4) NOT NULL,
    estimated_unit_cost_gbp numeric(18,4),
    gross_amount numeric(18,2) GENERATED ALWAYS AS (round((quantity_ordered * unit_price), 2)) STORED,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount numeric(18,2) GENERATED ALWAYS AS ((round((quantity_ordered * unit_price), 2) - discount_amount)) STORED,
    tax_rate_id bigint,
    tax_rate_applied numeric(8,4) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    line_total numeric(18,2) GENERATED ALWAYS AS (((round((quantity_ordered * unit_price), 2) - discount_amount) + tax_amount)) STORED,
    line_status character varying(25) DEFAULT 'PENDING'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_sales_order_items_cancelled CHECK ((quantity_cancelled >= (0)::numeric)),
    CONSTRAINT chk_sales_order_items_cost CHECK (((estimated_unit_cost_gbp IS NULL) OR (estimated_unit_cost_gbp >= (0)::numeric))),
    CONSTRAINT chk_sales_order_items_discount CHECK (((discount_amount >= (0)::numeric) AND (discount_amount <= gross_amount))),
    CONSTRAINT chk_sales_order_items_fulfilled CHECK ((quantity_fulfilled >= (0)::numeric)),
    CONSTRAINT chk_sales_order_items_line_number CHECK ((line_number > 0)),
    CONSTRAINT chk_sales_order_items_price CHECK ((unit_price >= (0)::numeric)),
    CONSTRAINT chk_sales_order_items_quantity CHECK ((quantity_ordered > (0)::numeric)),
    CONSTRAINT chk_sales_order_items_quantity_limit CHECK (((quantity_fulfilled + quantity_cancelled) <= quantity_ordered)),
    CONSTRAINT chk_sales_order_items_status CHECK (((((line_status)::text = 'PENDING'::text) AND (quantity_fulfilled = (0)::numeric) AND (quantity_cancelled = (0)::numeric)) OR (((line_status)::text = 'PARTIALLY_FULFILLED'::text) AND (quantity_fulfilled > (0)::numeric) AND (quantity_outstanding > (0)::numeric)) OR (((line_status)::text = 'PARTIALLY_CANCELLED'::text) AND (quantity_fulfilled = (0)::numeric) AND (quantity_cancelled > (0)::numeric) AND (quantity_outstanding > (0)::numeric)) OR (((line_status)::text = 'FULFILLED'::text) AND (quantity_fulfilled = quantity_ordered)) OR (((line_status)::text = 'CANCELLED'::text) AND (quantity_cancelled = quantity_ordered)) OR (((line_status)::text = 'CLOSED'::text) AND (quantity_fulfilled > (0)::numeric) AND (quantity_cancelled > (0)::numeric) AND (quantity_outstanding = (0)::numeric)))),
    CONSTRAINT chk_sales_order_items_tax_amount CHECK ((tax_amount >= (0)::numeric)),
    CONSTRAINT chk_sales_order_items_tax_calculation CHECK ((tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2))),
    CONSTRAINT chk_sales_order_items_tax_rate CHECK (((tax_rate_applied >= (0)::numeric) AND (tax_rate_applied <= (100)::numeric))),
    CONSTRAINT chk_sales_order_items_tax_reference CHECK (((tax_rate_id IS NOT NULL) OR ((tax_rate_applied = (0)::numeric) AND (tax_amount = (0)::numeric)))),
    CONSTRAINT chk_sales_order_items_warehouse CHECK (((quantity_fulfilled = (0)::numeric) OR (warehouse_id IS NOT NULL)))
);


--
-- Name: TABLE sales_order_items; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.sales_order_items IS 'Product-level sales order lines containing transaction
prices, discounts, taxes and fulfilment quantities.';


--
-- Name: COLUMN sales_order_items.estimated_unit_cost_gbp; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.sales_order_items.estimated_unit_cost_gbp IS 'Estimated cost at order time. Actual COGS is obtained
from posted inventory movements and accounting records.';


--
-- Name: sales_order_items_sales_order_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.sales_order_items ALTER COLUMN sales_order_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.sales_order_items_sales_order_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_orders; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.sales_orders (
    sales_order_id bigint NOT NULL,
    order_number character varying(40) NOT NULL,
    customer_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    employee_id bigint,
    order_date timestamp with time zone NOT NULL,
    required_delivery_date date,
    completed_at timestamp with time zone,
    cancelled_at timestamp with time zone,
    order_type character varying(20) NOT NULL,
    sales_channel character varying(25) NOT NULL,
    order_status character varying(25) DEFAULT 'DRAFT'::character varying NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    subtotal_amount numeric(18,2) DEFAULT 0 NOT NULL,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    shipping_amount numeric(18,2) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    total_amount numeric(18,2) GENERATED ALWAYS AS ((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount)) STORED,
    total_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    cancellation_reason text,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_sales_orders_amounts CHECK (((subtotal_amount >= (0)::numeric) AND (discount_amount >= (0)::numeric) AND (shipping_amount >= (0)::numeric) AND (tax_amount >= (0)::numeric))),
    CONSTRAINT chk_sales_orders_cancellation_date CHECK (((cancelled_at IS NULL) OR (cancelled_at >= order_date))),
    CONSTRAINT chk_sales_orders_cancellation_reason CHECK ((((order_status)::text <> 'CANCELLED'::text) OR (NULLIF(btrim(cancellation_reason), ''::text) IS NOT NULL))),
    CONSTRAINT chk_sales_orders_cancellation_status CHECK ((((order_status)::text = 'CANCELLED'::text) = (cancelled_at IS NOT NULL))),
    CONSTRAINT chk_sales_orders_channel CHECK (((sales_channel)::text = ANY ((ARRAY['IN_STORE'::character varying, 'ONLINE'::character varying, 'PHONE'::character varying, 'EMAIL'::character varying, 'SALES_REP'::character varying, 'MARKETPLACE'::character varying])::text[]))),
    CONSTRAINT chk_sales_orders_completion_date CHECK (((completed_at IS NULL) OR (completed_at >= order_date))),
    CONSTRAINT chk_sales_orders_completion_status CHECK ((((order_status)::text = 'COMPLETED'::text) = (completed_at IS NOT NULL))),
    CONSTRAINT chk_sales_orders_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_sales_orders_delivery_date CHECK (((required_delivery_date IS NULL) OR (required_delivery_date >= ((order_date AT TIME ZONE 'Europe/London'::text))::date))),
    CONSTRAINT chk_sales_orders_discount CHECK ((discount_amount <= subtotal_amount)),
    CONSTRAINT chk_sales_orders_exchange_rate CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_sales_orders_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_sales_orders_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_sales_orders_status CHECK (((order_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'CONFIRMED'::character varying, 'PROCESSING'::character varying, 'PARTIALLY_FULFILLED'::character varying, 'FULFILLED'::character varying, 'COMPLETED'::character varying, 'CANCELLED'::character varying])::text[]))),
    CONSTRAINT chk_sales_orders_type CHECK (((order_type)::text = ANY ((ARRAY['RETAIL'::character varying, 'WHOLESALE'::character varying])::text[])))
);


--
-- Name: TABLE sales_orders; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.sales_orders IS 'Customer sales order headers containing commercial,
currency, financial and fulfilment information.';


--
-- Name: COLUMN sales_orders.exchange_rate_to_gbp; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.sales_orders.exchange_rate_to_gbp IS 'GBP received per one unit of transaction currency.';


--
-- Name: COLUMN sales_orders.total_amount; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON COLUMN core.sales_orders.total_amount IS 'Order value including discounts, shipping and tax.
Not necessarily recognised accounting revenue.';


--
-- Name: sales_orders_sales_order_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.sales_orders ALTER COLUMN sales_order_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.sales_orders_sales_order_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_credit_note_allocations; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_credit_note_allocations (
    supplier_credit_note_allocation_id bigint CONSTRAINT supplier_credit_note_alloca_supplier_credit_note_alloc_not_null NOT NULL,
    allocation_reference character varying(50) NOT NULL,
    supplier_credit_note_id bigint CONSTRAINT supplier_credit_note_allocatio_supplier_credit_note_id_not_null NOT NULL,
    supplier_invoice_id bigint NOT NULL,
    supplier_id bigint NOT NULL,
    currency_code character(3) NOT NULL,
    allocation_date date NOT NULL,
    allocation_type character varying(15) DEFAULT 'APPLICATION'::character varying NOT NULL,
    allocated_amount numeric(18,2) NOT NULL,
    signed_amount numeric(18,2) GENERATED ALWAYS AS (
CASE
    WHEN ((allocation_type)::text = 'APPLICATION'::text) THEN allocated_amount
    ELSE (- allocated_amount)
END) STORED,
    reversal_of_allocation_id bigint,
    performed_by_employee_id bigint,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_credit_note_allocations_amount CHECK ((allocated_amount > (0)::numeric)),
    CONSTRAINT chk_supplier_credit_note_allocations_reversal CHECK ((((allocation_type)::text = 'REVERSAL'::text) = (reversal_of_allocation_id IS NOT NULL))),
    CONSTRAINT chk_supplier_credit_note_allocations_self_reversal CHECK (((reversal_of_allocation_id IS NULL) OR (reversal_of_allocation_id <> supplier_credit_note_allocation_id))),
    CONSTRAINT chk_supplier_credit_note_allocations_type CHECK (((allocation_type)::text = ANY ((ARRAY['APPLICATION'::character varying, 'REVERSAL'::character varying])::text[])))
);


--
-- Name: supplier_credit_note_allocati_supplier_credit_note_allocati_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_credit_note_allocations ALTER COLUMN supplier_credit_note_allocation_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_credit_note_allocati_supplier_credit_note_allocati_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_credit_note_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_credit_note_items (
    supplier_credit_note_item_id bigint CONSTRAINT supplier_credit_note_items_supplier_credit_note_item_i_not_null NOT NULL,
    supplier_credit_note_id bigint NOT NULL,
    line_number integer NOT NULL,
    product_id bigint,
    line_description text,
    purchase_order_item_id bigint,
    quantity numeric(15,3) NOT NULL,
    unit_cost numeric(18,4) NOT NULL,
    gross_amount numeric(18,2) GENERATED ALWAYS AS (round((quantity * unit_cost), 2)) STORED,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount numeric(18,2) GENERATED ALWAYS AS ((round((quantity * unit_cost), 2) - discount_amount)) STORED,
    tax_rate_id bigint,
    tax_rate_applied numeric(8,4) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    line_total numeric(18,2) GENERATED ALWAYS AS (((round((quantity * unit_cost), 2) - discount_amount) + tax_amount)) STORED,
    supplier_invoice_item_id bigint,
    credit_reason character varying(25) NOT NULL,
    account_id bigint NOT NULL,
    recoverable_tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_credit_note_items_description CHECK (((product_id IS NOT NULL) OR (NULLIF(btrim(line_description), ''::text) IS NOT NULL))),
    CONSTRAINT chk_supplier_credit_note_items_discount CHECK (((discount_amount >= (0)::numeric) AND (discount_amount <= gross_amount))),
    CONSTRAINT chk_supplier_credit_note_items_line CHECK ((line_number > 0)),
    CONSTRAINT chk_supplier_credit_note_items_price CHECK ((unit_cost >= (0)::numeric)),
    CONSTRAINT chk_supplier_credit_note_items_quantity CHECK ((quantity > (0)::numeric)),
    CONSTRAINT chk_supplier_credit_note_items_reason CHECK (((credit_reason)::text = ANY ((ARRAY['RETURN'::character varying, 'PRICE_ADJUSTMENT'::character varying, 'BILLING_ERROR'::character varying, 'DISCOUNT'::character varying, 'OTHER'::character varying])::text[]))),
    CONSTRAINT chk_supplier_credit_note_items_recoverable_tax CHECK (((recoverable_tax_amount >= (0)::numeric) AND (recoverable_tax_amount <= tax_amount))),
    CONSTRAINT chk_supplier_credit_note_items_tax CHECK ((((tax_rate_applied >= (0)::numeric) AND (tax_rate_applied <= (100)::numeric)) AND (tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2)))),
    CONSTRAINT chk_supplier_credit_note_items_tax_reference CHECK (((tax_rate_id IS NOT NULL) OR ((tax_rate_applied = (0)::numeric) AND (tax_amount = (0)::numeric))))
);


--
-- Name: supplier_credit_note_items_supplier_credit_note_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_credit_note_items ALTER COLUMN supplier_credit_note_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_credit_note_items_supplier_credit_note_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_credit_notes; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_credit_notes (
    supplier_credit_note_id bigint NOT NULL,
    credit_note_number character varying(50) NOT NULL,
    supplier_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    supplier_invoice_id bigint,
    credit_note_date date NOT NULL,
    accounting_date date,
    credit_reason text NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    subtotal_amount numeric(18,2) DEFAULT 0 NOT NULL,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    shipping_amount numeric(18,2) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    total_amount numeric(18,2) GENERATED ALWAYS AS ((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount)) STORED,
    total_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_credit_notes_amounts CHECK (((subtotal_amount >= (0)::numeric) AND ((discount_amount >= (0)::numeric) AND (discount_amount <= subtotal_amount)) AND (shipping_amount >= (0)::numeric) AND (tax_amount >= (0)::numeric))),
    CONSTRAINT chk_supplier_credit_notes_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_credit_notes_dates CHECK (((accounting_date IS NULL) OR (accounting_date >= credit_note_date))),
    CONSTRAINT chk_supplier_credit_notes_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_supplier_credit_notes_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_supplier_credit_notes_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_supplier_credit_notes_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_supplier_credit_notes_reason CHECK ((btrim(credit_reason) <> ''::text)),
    CONSTRAINT chk_supplier_credit_notes_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_credit_notes_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: supplier_credit_notes_supplier_credit_note_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_credit_notes ALTER COLUMN supplier_credit_note_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_credit_notes_supplier_credit_note_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_invoice_items; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_invoice_items (
    supplier_invoice_item_id bigint NOT NULL,
    supplier_invoice_id bigint NOT NULL,
    line_number integer NOT NULL,
    product_id bigint,
    line_description text,
    purchase_order_item_id bigint,
    quantity numeric(15,3) NOT NULL,
    unit_cost numeric(18,4) NOT NULL,
    gross_amount numeric(18,2) GENERATED ALWAYS AS (round((quantity * unit_cost), 2)) STORED,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    net_amount numeric(18,2) GENERATED ALWAYS AS ((round((quantity * unit_cost), 2) - discount_amount)) STORED,
    tax_rate_id bigint,
    tax_rate_applied numeric(8,4) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    line_total numeric(18,2) GENERATED ALWAYS AS (((round((quantity * unit_cost), 2) - discount_amount) + tax_amount)) STORED,
    account_id bigint NOT NULL,
    recoverable_tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_invoice_items_description CHECK (((product_id IS NOT NULL) OR (NULLIF(btrim(line_description), ''::text) IS NOT NULL))),
    CONSTRAINT chk_supplier_invoice_items_discount CHECK (((discount_amount >= (0)::numeric) AND (discount_amount <= gross_amount))),
    CONSTRAINT chk_supplier_invoice_items_line CHECK ((line_number > 0)),
    CONSTRAINT chk_supplier_invoice_items_price CHECK ((unit_cost >= (0)::numeric)),
    CONSTRAINT chk_supplier_invoice_items_quantity CHECK ((quantity > (0)::numeric)),
    CONSTRAINT chk_supplier_invoice_items_recoverable_tax CHECK (((recoverable_tax_amount >= (0)::numeric) AND (recoverable_tax_amount <= tax_amount))),
    CONSTRAINT chk_supplier_invoice_items_tax CHECK ((((tax_rate_applied >= (0)::numeric) AND (tax_rate_applied <= (100)::numeric)) AND (tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2)))),
    CONSTRAINT chk_supplier_invoice_items_tax_reference CHECK (((tax_rate_id IS NOT NULL) OR ((tax_rate_applied = (0)::numeric) AND (tax_amount = (0)::numeric))))
);


--
-- Name: supplier_invoice_items_supplier_invoice_item_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_invoice_items ALTER COLUMN supplier_invoice_item_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_invoice_items_supplier_invoice_item_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_invoices; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_invoices (
    supplier_invoice_id bigint NOT NULL,
    invoice_number character varying(50) NOT NULL,
    supplier_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    purchase_order_id bigint,
    invoice_date date NOT NULL,
    due_date date NOT NULL,
    accounting_date date,
    payment_terms_days smallint DEFAULT 30 NOT NULL,
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    subtotal_amount numeric(18,2) DEFAULT 0 NOT NULL,
    discount_amount numeric(18,2) DEFAULT 0 NOT NULL,
    shipping_amount numeric(18,2) DEFAULT 0 NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0 NOT NULL,
    total_amount numeric(18,2) GENERATED ALWAYS AS ((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount)) STORED,
    total_amount_gbp numeric(18,2) GENERATED ALWAYS AS (round(((((subtotal_amount - discount_amount) + shipping_amount) + tax_amount) * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_invoices_amounts CHECK (((subtotal_amount >= (0)::numeric) AND ((discount_amount >= (0)::numeric) AND (discount_amount <= subtotal_amount)) AND (shipping_amount >= (0)::numeric) AND (tax_amount >= (0)::numeric))),
    CONSTRAINT chk_supplier_invoices_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_invoices_dates CHECK (((due_date >= invoice_date) AND ((accounting_date IS NULL) OR (accounting_date >= invoice_date)))),
    CONSTRAINT chk_supplier_invoices_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_supplier_invoices_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_supplier_invoices_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_supplier_invoices_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_supplier_invoices_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_invoices_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[]))),
    CONSTRAINT chk_supplier_invoices_terms CHECK (((payment_terms_days >= 0) AND (payment_terms_days <= 180)))
);


--
-- Name: supplier_invoices_supplier_invoice_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_invoices ALTER COLUMN supplier_invoice_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_invoices_supplier_invoice_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_payment_allocations; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_payment_allocations (
    supplier_payment_allocation_id bigint CONSTRAINT supplier_payment_allocation_supplier_payment_allocatio_not_null NOT NULL,
    allocation_reference character varying(50) NOT NULL,
    supplier_payment_id bigint NOT NULL,
    supplier_invoice_id bigint NOT NULL,
    supplier_id bigint NOT NULL,
    currency_code character(3) NOT NULL,
    allocation_date date NOT NULL,
    allocation_type character varying(15) DEFAULT 'APPLICATION'::character varying NOT NULL,
    allocated_amount numeric(18,2) NOT NULL,
    signed_amount numeric(18,2) GENERATED ALWAYS AS (
CASE
    WHEN ((allocation_type)::text = 'APPLICATION'::text) THEN allocated_amount
    ELSE (- allocated_amount)
END) STORED,
    reversal_of_allocation_id bigint,
    performed_by_employee_id bigint,
    notes text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_payment_allocations_amount CHECK ((allocated_amount > (0)::numeric)),
    CONSTRAINT chk_supplier_payment_allocations_reversal CHECK ((((allocation_type)::text = 'REVERSAL'::text) = (reversal_of_allocation_id IS NOT NULL))),
    CONSTRAINT chk_supplier_payment_allocations_self_reversal CHECK (((reversal_of_allocation_id IS NULL) OR (reversal_of_allocation_id <> supplier_payment_allocation_id))),
    CONSTRAINT chk_supplier_payment_allocations_type CHECK (((allocation_type)::text = ANY ((ARRAY['APPLICATION'::character varying, 'REVERSAL'::character varying])::text[])))
);


--
-- Name: supplier_payment_allocations_supplier_payment_allocation_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_payment_allocations ALTER COLUMN supplier_payment_allocation_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_payment_allocations_supplier_payment_allocation_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_payments; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_payments (
    supplier_payment_id bigint NOT NULL,
    payment_reference character varying(50) NOT NULL,
    supplier_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    payment_date date NOT NULL,
    accounting_date date,
    payment_method_id bigint NOT NULL,
    bank_account_id bigint,
    external_reference character varying(100),
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    amount numeric(18,2) NOT NULL,
    amount_gbp numeric(18,2) GENERATED ALWAYS AS (round((amount * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_payments_amount CHECK ((amount > (0)::numeric)),
    CONSTRAINT chk_supplier_payments_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_payments_dates CHECK (((accounting_date IS NULL) OR (accounting_date >= payment_date))),
    CONSTRAINT chk_supplier_payments_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_supplier_payments_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_supplier_payments_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_supplier_payments_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_supplier_payments_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_payments_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: supplier_payments_supplier_payment_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_payments ALTER COLUMN supplier_payment_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_payments_supplier_payment_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_refunds; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.supplier_refunds (
    supplier_refund_id bigint NOT NULL,
    refund_reference character varying(50) NOT NULL,
    supplier_id bigint NOT NULL,
    branch_id bigint NOT NULL,
    supplier_payment_id bigint,
    supplier_credit_note_id bigint,
    refund_date date NOT NULL,
    accounting_date date,
    refund_reason text NOT NULL,
    payment_method_id bigint NOT NULL,
    bank_account_id bigint,
    external_reference character varying(100),
    currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    exchange_rate_id bigint,
    exchange_rate_to_gbp numeric(18,8) DEFAULT 1 NOT NULL,
    amount numeric(18,2) NOT NULL,
    amount_gbp numeric(18,2) GENERATED ALWAYS AS (round((amount * exchange_rate_to_gbp), 2)) STORED,
    document_status character varying(20) DEFAULT 'DRAFT'::character varying NOT NULL,
    posted_at timestamp with time zone,
    notes text,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_supplier_refunds_amount CHECK ((amount > (0)::numeric)),
    CONSTRAINT chk_supplier_refunds_currency CHECK ((((currency_code = 'GBP'::bpchar) AND (exchange_rate_to_gbp = (1)::numeric) AND (exchange_rate_id IS NULL)) OR ((currency_code <> 'GBP'::bpchar) AND (exchange_rate_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_refunds_dates CHECK (((accounting_date IS NULL) OR (accounting_date >= refund_date))),
    CONSTRAINT chk_supplier_refunds_fx_positive CHECK ((exchange_rate_to_gbp > (0)::numeric)),
    CONSTRAINT chk_supplier_refunds_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_supplier_refunds_posted CHECK ((((document_status)::text = 'POSTED'::text) = (posted_at IS NOT NULL))),
    CONSTRAINT chk_supplier_refunds_posting_date CHECK ((((document_status)::text <> 'POSTED'::text) OR (accounting_date IS NOT NULL))),
    CONSTRAINT chk_supplier_refunds_reason CHECK ((btrim(refund_reason) <> ''::text)),
    CONSTRAINT chk_supplier_refunds_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_supplier_refunds_source_choice CHECK ((num_nonnulls(supplier_payment_id, supplier_credit_note_id) = 1)),
    CONSTRAINT chk_supplier_refunds_status CHECK (((document_status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPROVED'::character varying, 'POSTED'::character varying, 'VOID'::character varying])::text[])))
);


--
-- Name: supplier_refunds_supplier_refund_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.supplier_refunds ALTER COLUMN supplier_refund_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.supplier_refunds_supplier_refund_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: suppliers; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.suppliers (
    supplier_id bigint NOT NULL,
    supplier_code character varying(25) NOT NULL,
    supplier_name character varying(150) NOT NULL,
    supplier_type character varying(30) NOT NULL,
    contact_name character varying(150),
    email character varying(150),
    phone_number character varying(30),
    address_line character varying(200),
    city character varying(100),
    region character varying(100),
    country_code character(2) DEFAULT 'GB'::bpchar NOT NULL,
    tax_registration_number character varying(50),
    onboarding_date date NOT NULL,
    payment_terms_days smallint DEFAULT 30 NOT NULL,
    preferred_currency_code character(3) DEFAULT 'GBP'::bpchar NOT NULL,
    default_lead_time_days smallint,
    supplier_risk_rating character varying(15),
    supplier_status character varying(15) DEFAULT 'ACTIVE'::character varying NOT NULL,
    data_origin character varying(25) NOT NULL,
    source_dataset character varying(100),
    source_record_id character varying(150),
    generation_batch_id character varying(50),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_suppliers_country CHECK ((country_code ~ '^[A-Z]{2}$'::text)),
    CONSTRAINT chk_suppliers_lead_time CHECK (((default_lead_time_days IS NULL) OR (default_lead_time_days >= 0))),
    CONSTRAINT chk_suppliers_origin CHECK (((data_origin)::text = ANY ((ARRAY['PUBLIC_SOURCE'::character varying, 'SYNTHETIC'::character varying, 'SYNTHETIC_EXPANSION'::character varying])::text[]))),
    CONSTRAINT chk_suppliers_payment_terms CHECK (((payment_terms_days >= 0) AND (payment_terms_days <= 180))),
    CONSTRAINT chk_suppliers_risk CHECK (((supplier_risk_rating)::text = ANY ((ARRAY['LOW'::character varying, 'MEDIUM'::character varying, 'HIGH'::character varying, 'VERY_HIGH'::character varying, 'UNRATED'::character varying])::text[]))),
    CONSTRAINT chk_suppliers_source CHECK ((((data_origin)::text = 'SYNTHETIC'::text) OR ((source_dataset IS NOT NULL) AND (source_record_id IS NOT NULL)))),
    CONSTRAINT chk_suppliers_status CHECK (((supplier_status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'INACTIVE'::character varying, 'SUSPENDED'::character varying, 'BLOCKED'::character varying])::text[]))),
    CONSTRAINT chk_suppliers_type CHECK (((supplier_type)::text = ANY ((ARRAY['MANUFACTURER'::character varying, 'DISTRIBUTOR'::character varying, 'WHOLESALER'::character varying, 'SERVICE_PROVIDER'::character varying, 'LOGISTICS_PROVIDER'::character varying, 'UTILITIES_PROVIDER'::character varying])::text[])))
);


--
-- Name: TABLE suppliers; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.suppliers IS 'Supplier master records, procurement classifications,
payment terms, lead times and source provenance.';


--
-- Name: suppliers_supplier_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.suppliers ALTER COLUMN supplier_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.suppliers_supplier_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: tax_rates; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.tax_rates (
    tax_rate_id bigint NOT NULL,
    tax_code character varying(30) NOT NULL,
    tax_name character varying(100) NOT NULL,
    tax_type character varying(30) NOT NULL,
    jurisdiction_code character varying(15) NOT NULL,
    tax_rate numeric(8,4) NOT NULL,
    tax_treatment character varying(25) NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_tax_rates_effective_dates CHECK (((effective_to IS NULL) OR (effective_to >= effective_from))),
    CONSTRAINT chk_tax_rates_percentage CHECK (((tax_rate >= (0)::numeric) AND (tax_rate <= (100)::numeric))),
    CONSTRAINT chk_tax_rates_treatment CHECK (((tax_treatment)::text = ANY ((ARRAY['STANDARD'::character varying, 'REDUCED'::character varying, 'ZERO_RATED'::character varying, 'EXEMPT'::character varying, 'OUT_OF_SCOPE'::character varying])::text[]))),
    CONSTRAINT chk_tax_rates_type CHECK (((tax_type)::text = ANY ((ARRAY['VAT'::character varying, 'GST'::character varying, 'SALES_TAX'::character varying, 'OTHER'::character varying])::text[]))),
    CONSTRAINT chk_tax_rates_zero_treatment CHECK (((((tax_treatment)::text = ANY ((ARRAY['ZERO_RATED'::character varying, 'EXEMPT'::character varying, 'OUT_OF_SCOPE'::character varying])::text[])) AND (tax_rate = (0)::numeric)) OR (((tax_treatment)::text = ANY ((ARRAY['STANDARD'::character varying, 'REDUCED'::character varying])::text[])) AND (tax_rate > (0)::numeric))))
);


--
-- Name: TABLE tax_rates; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.tax_rates IS 'Effective-dated tax rules with non-overlapping validity
periods. Tax percentages are stored as percentage points.';


--
-- Name: tax_rates_tax_rate_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.tax_rates ALTER COLUMN tax_rate_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.tax_rates_tax_rate_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouses; Type: TABLE; Schema: core; Owner: -
--

CREATE TABLE core.warehouses (
    warehouse_id bigint NOT NULL,
    warehouse_code character varying(25) NOT NULL,
    warehouse_name character varying(150) NOT NULL,
    branch_id bigint NOT NULL,
    warehouse_type character varying(30) NOT NULL,
    manager_id bigint,
    address_line character varying(200),
    city character varying(100) NOT NULL,
    region character varying(100),
    postcode character varying(20),
    country_code character(2) DEFAULT 'GB'::bpchar NOT NULL,
    storage_area_sqm numeric(12,2),
    opened_date date NOT NULL,
    closed_date date,
    warehouse_status character varying(15) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT chk_warehouses_closure CHECK ((((warehouse_status)::text = 'CLOSED'::text) = (closed_date IS NOT NULL))),
    CONSTRAINT chk_warehouses_country CHECK ((country_code ~ '^[A-Z]{2}$'::text)),
    CONSTRAINT chk_warehouses_dates CHECK (((closed_date IS NULL) OR (closed_date >= opened_date))),
    CONSTRAINT chk_warehouses_status CHECK (((warehouse_status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'INACTIVE'::character varying, 'CLOSED'::character varying])::text[]))),
    CONSTRAINT chk_warehouses_storage_area CHECK (((storage_area_sqm IS NULL) OR (storage_area_sqm > (0)::numeric))),
    CONSTRAINT chk_warehouses_type CHECK (((warehouse_type)::text = ANY ((ARRAY['CENTRAL'::character varying, 'REGIONAL'::character varying, 'RETAIL_STORAGE'::character varying, 'WHOLESALE_STORAGE'::character varying, 'RETURNS_CENTRE'::character varying])::text[])))
);


--
-- Name: TABLE warehouses; Type: COMMENT; Schema: core; Owner: -
--

COMMENT ON TABLE core.warehouses IS 'Inventory storage locations, warehouse classifications
and branch ownership.';


--
-- Name: warehouses_warehouse_id_seq; Type: SEQUENCE; Schema: core; Owner: -
--

ALTER TABLE core.warehouses ALTER COLUMN warehouse_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME core.warehouses_warehouse_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: accounts accounts_account_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.accounts
    ADD CONSTRAINT accounts_account_code_key UNIQUE (account_code);


--
-- Name: accounts accounts_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.accounts
    ADD CONSTRAINT accounts_pkey PRIMARY KEY (account_id);


--
-- Name: bank_accounts bank_accounts_account_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT bank_accounts_account_code_key UNIQUE (account_code);


--
-- Name: bank_accounts bank_accounts_account_id_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT bank_accounts_account_id_key UNIQUE (account_id);


--
-- Name: bank_accounts bank_accounts_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT bank_accounts_pkey PRIMARY KEY (bank_account_id);


--
-- Name: bank_reconciliation_items bank_reconciliation_items_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliation_items
    ADD CONSTRAINT bank_reconciliation_items_pkey PRIMARY KEY (bank_reconciliation_item_id);


--
-- Name: bank_reconciliations bank_reconciliations_bank_account_id_fiscal_period_id_recon_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT bank_reconciliations_bank_account_id_fiscal_period_id_recon_key UNIQUE (bank_account_id, fiscal_period_id, reconciliation_version);


--
-- Name: bank_reconciliations bank_reconciliations_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT bank_reconciliations_pkey PRIMARY KEY (bank_reconciliation_id);


--
-- Name: bank_reconciliations bank_reconciliations_reconciliation_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT bank_reconciliations_reconciliation_reference_key UNIQUE (reconciliation_reference);


--
-- Name: bank_transactions bank_transactions_bank_account_id_transaction_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT bank_transactions_bank_account_id_transaction_reference_key UNIQUE (bank_account_id, transaction_reference);


--
-- Name: bank_transactions bank_transactions_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT bank_transactions_pkey PRIMARY KEY (bank_transaction_id);


--
-- Name: bank_transfers bank_transfers_incoming_bank_transaction_id_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT bank_transfers_incoming_bank_transaction_id_key UNIQUE (incoming_bank_transaction_id);


--
-- Name: bank_transfers bank_transfers_outgoing_bank_transaction_id_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT bank_transfers_outgoing_bank_transaction_id_key UNIQUE (outgoing_bank_transaction_id);


--
-- Name: bank_transfers bank_transfers_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT bank_transfers_pkey PRIMARY KEY (bank_transfer_id);


--
-- Name: bank_transfers bank_transfers_transfer_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT bank_transfers_transfer_reference_key UNIQUE (transfer_reference);


--
-- Name: budget_versions budget_versions_budget_version_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budget_versions
    ADD CONSTRAINT budget_versions_budget_version_code_key UNIQUE (budget_version_code);


--
-- Name: budget_versions budget_versions_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budget_versions
    ADD CONSTRAINT budget_versions_pkey PRIMARY KEY (budget_version_id);


--
-- Name: budgets budgets_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT budgets_pkey PRIMARY KEY (budget_id);


--
-- Name: fiscal_periods excl_fiscal_periods_dates; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fiscal_periods
    ADD CONSTRAINT excl_fiscal_periods_dates EXCLUDE USING gist (daterange(start_date, end_date, '[]'::text) WITH &&);


--
-- Name: tax_rates excl_tax_rates_effective_period; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.tax_rates
    ADD CONSTRAINT excl_tax_rates_effective_period EXCLUDE USING gist (tax_code WITH =, jurisdiction_code WITH =, daterange(effective_from, effective_to, '[]'::text) WITH &&);


--
-- Name: expense_categories expense_categories_category_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expense_categories
    ADD CONSTRAINT expense_categories_category_code_key UNIQUE (category_code);


--
-- Name: expense_categories expense_categories_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expense_categories
    ADD CONSTRAINT expense_categories_pkey PRIMARY KEY (expense_category_id);


--
-- Name: expenses expenses_expense_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT expenses_expense_reference_key UNIQUE (expense_reference);


--
-- Name: expenses expenses_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT expenses_pkey PRIMARY KEY (expense_id);


--
-- Name: fixed_asset_categories fixed_asset_categories_category_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fixed_asset_categories_category_code_key UNIQUE (category_code);


--
-- Name: fixed_asset_categories fixed_asset_categories_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fixed_asset_categories_pkey PRIMARY KEY (asset_category_id);


--
-- Name: fixed_asset_transactions fixed_asset_transactions_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fixed_asset_transactions_pkey PRIMARY KEY (asset_transaction_id);


--
-- Name: fixed_asset_transactions fixed_asset_transactions_reversal_of_transaction_id_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fixed_asset_transactions_reversal_of_transaction_id_key UNIQUE (reversal_of_transaction_id);


--
-- Name: fixed_asset_transactions fixed_asset_transactions_transaction_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fixed_asset_transactions_transaction_reference_key UNIQUE (transaction_reference);


--
-- Name: fixed_assets fixed_assets_asset_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fixed_assets_asset_code_key UNIQUE (asset_code);


--
-- Name: fixed_assets fixed_assets_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fixed_assets_pkey PRIMARY KEY (asset_id);


--
-- Name: journal_entries journal_entries_journal_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT journal_entries_journal_reference_key UNIQUE (journal_reference);


--
-- Name: journal_entries journal_entries_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT journal_entries_pkey PRIMARY KEY (journal_entry_id);


--
-- Name: journal_entries journal_entries_posting_event_key_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT journal_entries_posting_event_key_key UNIQUE (posting_event_key);


--
-- Name: journal_entries journal_entries_reversal_of_journal_entry_id_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT journal_entries_reversal_of_journal_entry_id_key UNIQUE (reversal_of_journal_entry_id);


--
-- Name: journal_entry_lines journal_entry_lines_journal_entry_id_line_number_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT journal_entry_lines_journal_entry_id_line_number_key UNIQUE (journal_entry_id, line_number);


--
-- Name: journal_entry_lines journal_entry_lines_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT journal_entry_lines_pkey PRIMARY KEY (journal_entry_line_id);


--
-- Name: loan_repayment_schedules loan_repayment_schedules_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_repayment_schedules
    ADD CONSTRAINT loan_repayment_schedules_pkey PRIMARY KEY (schedule_id);


--
-- Name: loan_repayment_schedules loan_repayment_schedules_schedule_id_loan_id_currency_code_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_repayment_schedules
    ADD CONSTRAINT loan_repayment_schedules_schedule_id_loan_id_currency_code_key UNIQUE (schedule_id, loan_id, currency_code);


--
-- Name: loan_transactions loan_transactions_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT loan_transactions_pkey PRIMARY KEY (loan_transaction_id);


--
-- Name: loan_transactions loan_transactions_reversal_of_transaction_id_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT loan_transactions_reversal_of_transaction_id_key UNIQUE (reversal_of_transaction_id);


--
-- Name: loan_transactions loan_transactions_transaction_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT loan_transactions_transaction_reference_key UNIQUE (transaction_reference);


--
-- Name: loans loans_loan_reference_key; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT loans_loan_reference_key UNIQUE (loan_reference);


--
-- Name: loans loans_pkey; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT loans_pkey PRIMARY KEY (loan_id);


--
-- Name: branches pk_branches; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.branches
    ADD CONSTRAINT pk_branches PRIMARY KEY (branch_id);


--
-- Name: currencies pk_currencies; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.currencies
    ADD CONSTRAINT pk_currencies PRIMARY KEY (currency_code);


--
-- Name: customer_credit_note_allocations pk_customer_credit_note_allocations; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT pk_customer_credit_note_allocations PRIMARY KEY (customer_credit_note_allocation_id);


--
-- Name: customer_credit_note_items pk_customer_credit_note_items; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT pk_customer_credit_note_items PRIMARY KEY (customer_credit_note_item_id);


--
-- Name: customer_credit_notes pk_customer_credit_notes; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT pk_customer_credit_notes PRIMARY KEY (customer_credit_note_id);


--
-- Name: customer_invoice_items pk_customer_invoice_items; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT pk_customer_invoice_items PRIMARY KEY (customer_invoice_item_id);


--
-- Name: customer_invoices pk_customer_invoices; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT pk_customer_invoices PRIMARY KEY (customer_invoice_id);


--
-- Name: customer_payment_allocations pk_customer_payment_allocations; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT pk_customer_payment_allocations PRIMARY KEY (customer_payment_allocation_id);


--
-- Name: customer_payments pk_customer_payments; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT pk_customer_payments PRIMARY KEY (customer_payment_id);


--
-- Name: customer_refunds pk_customer_refunds; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT pk_customer_refunds PRIMARY KEY (customer_refund_id);


--
-- Name: customers pk_customers; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customers
    ADD CONSTRAINT pk_customers PRIMARY KEY (customer_id);


--
-- Name: departments pk_departments; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT pk_departments PRIMARY KEY (department_id);


--
-- Name: employees pk_employees; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT pk_employees PRIMARY KEY (employee_id);


--
-- Name: exchange_rates pk_exchange_rates; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.exchange_rates
    ADD CONSTRAINT pk_exchange_rates PRIMARY KEY (exchange_rate_id);


--
-- Name: fiscal_periods pk_fiscal_periods; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fiscal_periods
    ADD CONSTRAINT pk_fiscal_periods PRIMARY KEY (fiscal_period_id);


--
-- Name: inventory_balances pk_inventory_balances; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_balances
    ADD CONSTRAINT pk_inventory_balances PRIMARY KEY (inventory_balance_id);


--
-- Name: inventory_movements pk_inventory_movements; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT pk_inventory_movements PRIMARY KEY (inventory_movement_id);


--
-- Name: payment_methods pk_payment_methods; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.payment_methods
    ADD CONSTRAINT pk_payment_methods PRIMARY KEY (payment_method_id);


--
-- Name: product_categories pk_product_categories; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.product_categories
    ADD CONSTRAINT pk_product_categories PRIMARY KEY (category_id);


--
-- Name: products pk_products; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.products
    ADD CONSTRAINT pk_products PRIMARY KEY (product_id);


--
-- Name: purchase_order_items pk_purchase_order_items; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_order_items
    ADD CONSTRAINT pk_purchase_order_items PRIMARY KEY (purchase_order_item_id);


--
-- Name: purchase_orders pk_purchase_orders; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT pk_purchase_orders PRIMARY KEY (purchase_order_id);


--
-- Name: sales_order_items pk_sales_order_items; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT pk_sales_order_items PRIMARY KEY (sales_order_item_id);


--
-- Name: sales_orders pk_sales_orders; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT pk_sales_orders PRIMARY KEY (sales_order_id);


--
-- Name: supplier_credit_note_allocations pk_supplier_credit_note_allocations; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT pk_supplier_credit_note_allocations PRIMARY KEY (supplier_credit_note_allocation_id);


--
-- Name: supplier_credit_note_items pk_supplier_credit_note_items; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT pk_supplier_credit_note_items PRIMARY KEY (supplier_credit_note_item_id);


--
-- Name: supplier_credit_notes pk_supplier_credit_notes; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT pk_supplier_credit_notes PRIMARY KEY (supplier_credit_note_id);


--
-- Name: supplier_invoice_items pk_supplier_invoice_items; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT pk_supplier_invoice_items PRIMARY KEY (supplier_invoice_item_id);


--
-- Name: supplier_invoices pk_supplier_invoices; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT pk_supplier_invoices PRIMARY KEY (supplier_invoice_id);


--
-- Name: supplier_payment_allocations pk_supplier_payment_allocations; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT pk_supplier_payment_allocations PRIMARY KEY (supplier_payment_allocation_id);


--
-- Name: supplier_payments pk_supplier_payments; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT pk_supplier_payments PRIMARY KEY (supplier_payment_id);


--
-- Name: supplier_refunds pk_supplier_refunds; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT pk_supplier_refunds PRIMARY KEY (supplier_refund_id);


--
-- Name: suppliers pk_suppliers; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.suppliers
    ADD CONSTRAINT pk_suppliers PRIMARY KEY (supplier_id);


--
-- Name: tax_rates pk_tax_rates; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.tax_rates
    ADD CONSTRAINT pk_tax_rates PRIMARY KEY (tax_rate_id);


--
-- Name: warehouses pk_warehouses; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.warehouses
    ADD CONSTRAINT pk_warehouses PRIMARY KEY (warehouse_id);


--
-- Name: branches uq_branches_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.branches
    ADD CONSTRAINT uq_branches_code UNIQUE (branch_code);


--
-- Name: budgets uq_budgets_grain; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT uq_budgets_grain UNIQUE NULLS NOT DISTINCT (budget_version_id, fiscal_period_id, account_id, branch_id, department_id);


--
-- Name: customer_credit_note_allocations uq_customer_credit_note_allocations_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT uq_customer_credit_note_allocations_reference UNIQUE (allocation_reference);


--
-- Name: customer_credit_note_allocations uq_customer_credit_note_allocations_reversal; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT uq_customer_credit_note_allocations_reversal UNIQUE (reversal_of_allocation_id);


--
-- Name: customer_credit_note_items uq_customer_credit_note_items_line; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT uq_customer_credit_note_items_line UNIQUE (customer_credit_note_id, line_number);


--
-- Name: customer_credit_notes uq_customer_credit_notes_number; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT uq_customer_credit_notes_number UNIQUE (credit_note_number);


--
-- Name: customer_invoice_items uq_customer_invoice_items_line; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT uq_customer_invoice_items_line UNIQUE (customer_invoice_id, line_number);


--
-- Name: customer_invoices uq_customer_invoices_number; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT uq_customer_invoices_number UNIQUE (invoice_number);


--
-- Name: customer_payment_allocations uq_customer_payment_allocations_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT uq_customer_payment_allocations_reference UNIQUE (allocation_reference);


--
-- Name: customer_payment_allocations uq_customer_payment_allocations_reversal; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT uq_customer_payment_allocations_reversal UNIQUE (reversal_of_allocation_id);


--
-- Name: customer_payments uq_customer_payments_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT uq_customer_payments_reference UNIQUE (payment_reference);


--
-- Name: customer_refunds uq_customer_refunds_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT uq_customer_refunds_reference UNIQUE (refund_reference);


--
-- Name: customers uq_customers_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customers
    ADD CONSTRAINT uq_customers_code UNIQUE (customer_code);


--
-- Name: departments uq_departments_branch_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT uq_departments_branch_code UNIQUE (branch_id, department_code);


--
-- Name: departments uq_departments_cost_centre; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT uq_departments_cost_centre UNIQUE (cost_centre_code);


--
-- Name: departments uq_departments_id_branch; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT uq_departments_id_branch UNIQUE (department_id, branch_id);


--
-- Name: employees uq_employees_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT uq_employees_code UNIQUE (employee_code);


--
-- Name: employees uq_employees_email; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT uq_employees_email UNIQUE (email);


--
-- Name: exchange_rates uq_exchange_rates; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.exchange_rates
    ADD CONSTRAINT uq_exchange_rates UNIQUE (base_currency_code, quote_currency_code, effective_date, rate_type);


--
-- Name: fiscal_periods uq_fiscal_periods; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fiscal_periods
    ADD CONSTRAINT uq_fiscal_periods UNIQUE (fiscal_year, period_number);


--
-- Name: inventory_balances uq_inventory_balances_product_warehouse; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_balances
    ADD CONSTRAINT uq_inventory_balances_product_warehouse UNIQUE (product_id, warehouse_id);


--
-- Name: inventory_movements uq_inventory_movements_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT uq_inventory_movements_reference UNIQUE (movement_reference);


--
-- Name: inventory_movements uq_inventory_movements_reversal; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT uq_inventory_movements_reversal UNIQUE (reversal_of_movement_id);


--
-- Name: loan_repayment_schedules uq_loan_schedule_installment; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_repayment_schedules
    ADD CONSTRAINT uq_loan_schedule_installment UNIQUE (loan_id, schedule_version, installment_number);


--
-- Name: bank_accounts uq_p6_001; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT uq_p6_001 UNIQUE (bank_account_id, account_id);


--
-- Name: bank_accounts uq_p6_002; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT uq_p6_002 UNIQUE (bank_account_id, currency_code);


--
-- Name: bank_transactions uq_p6_003; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT uq_p6_003 UNIQUE (bank_transaction_id, bank_account_id);


--
-- Name: customer_credit_note_allocations uq_p6_004; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT uq_p6_004 UNIQUE (customer_credit_note_allocation_id, customer_credit_note_id, customer_invoice_id, customer_id, currency_code);


--
-- Name: customer_credit_notes uq_p6_005; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT uq_p6_005 UNIQUE (customer_credit_note_id, customer_id, currency_code);


--
-- Name: customer_invoices uq_p6_006; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT uq_p6_006 UNIQUE (customer_invoice_id, customer_id, currency_code);


--
-- Name: customer_payment_allocations uq_p6_007; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT uq_p6_007 UNIQUE (customer_payment_allocation_id, customer_payment_id, customer_invoice_id, customer_id, currency_code);


--
-- Name: customer_payments uq_p6_008; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT uq_p6_008 UNIQUE (customer_payment_id, customer_id, currency_code);


--
-- Name: fixed_asset_transactions uq_p6_010; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT uq_p6_010 UNIQUE (asset_transaction_id, asset_id);


--
-- Name: loan_transactions uq_p6_012; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT uq_p6_012 UNIQUE (loan_transaction_id, loan_id);


--
-- Name: loans uq_p6_013; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT uq_p6_013 UNIQUE (loan_id, currency_code);


--
-- Name: supplier_credit_note_allocations uq_p6_018; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT uq_p6_018 UNIQUE (supplier_credit_note_allocation_id, supplier_credit_note_id, supplier_invoice_id, supplier_id, currency_code);


--
-- Name: supplier_credit_notes uq_p6_019; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT uq_p6_019 UNIQUE (supplier_credit_note_id, supplier_id, currency_code);


--
-- Name: supplier_invoices uq_p6_020; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT uq_p6_020 UNIQUE (supplier_invoice_id, supplier_id, currency_code);


--
-- Name: supplier_payment_allocations uq_p6_021; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT uq_p6_021 UNIQUE (supplier_payment_allocation_id, supplier_payment_id, supplier_invoice_id, supplier_id, currency_code);


--
-- Name: supplier_payments uq_p6_022; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT uq_p6_022 UNIQUE (supplier_payment_id, supplier_id, currency_code);


--
-- Name: payment_methods uq_payment_methods_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.payment_methods
    ADD CONSTRAINT uq_payment_methods_code UNIQUE (method_code);


--
-- Name: product_categories uq_product_categories_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.product_categories
    ADD CONSTRAINT uq_product_categories_code UNIQUE (category_code);


--
-- Name: products uq_products_sku; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.products
    ADD CONSTRAINT uq_products_sku UNIQUE (sku);


--
-- Name: purchase_order_items uq_purchase_order_items_line; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_order_items
    ADD CONSTRAINT uq_purchase_order_items_line UNIQUE (purchase_order_id, line_number);


--
-- Name: purchase_order_items uq_purchase_order_items_product; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_order_items
    ADD CONSTRAINT uq_purchase_order_items_product UNIQUE (purchase_order_item_id, product_id);


--
-- Name: purchase_orders uq_purchase_orders_number; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT uq_purchase_orders_number UNIQUE (purchase_order_number);


--
-- Name: purchase_orders uq_purchase_orders_supplier; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT uq_purchase_orders_supplier UNIQUE (purchase_order_id, supplier_id);


--
-- Name: sales_order_items uq_sales_order_items_line; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT uq_sales_order_items_line UNIQUE (sales_order_id, line_number);


--
-- Name: sales_order_items uq_sales_order_items_product; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT uq_sales_order_items_product UNIQUE (sales_order_item_id, product_id);


--
-- Name: sales_orders uq_sales_orders_customer; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT uq_sales_orders_customer UNIQUE (sales_order_id, customer_id);


--
-- Name: sales_orders uq_sales_orders_number; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT uq_sales_orders_number UNIQUE (order_number);


--
-- Name: supplier_credit_note_allocations uq_supplier_credit_note_allocations_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT uq_supplier_credit_note_allocations_reference UNIQUE (allocation_reference);


--
-- Name: supplier_credit_note_allocations uq_supplier_credit_note_allocations_reversal; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT uq_supplier_credit_note_allocations_reversal UNIQUE (reversal_of_allocation_id);


--
-- Name: supplier_credit_note_items uq_supplier_credit_note_items_line; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT uq_supplier_credit_note_items_line UNIQUE (supplier_credit_note_id, line_number);


--
-- Name: supplier_credit_notes uq_supplier_credit_notes_number; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT uq_supplier_credit_notes_number UNIQUE (supplier_id, credit_note_number);


--
-- Name: supplier_invoice_items uq_supplier_invoice_items_line; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT uq_supplier_invoice_items_line UNIQUE (supplier_invoice_id, line_number);


--
-- Name: supplier_invoices uq_supplier_invoices_number; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT uq_supplier_invoices_number UNIQUE (supplier_id, invoice_number);


--
-- Name: supplier_payment_allocations uq_supplier_payment_allocations_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT uq_supplier_payment_allocations_reference UNIQUE (allocation_reference);


--
-- Name: supplier_payment_allocations uq_supplier_payment_allocations_reversal; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT uq_supplier_payment_allocations_reversal UNIQUE (reversal_of_allocation_id);


--
-- Name: supplier_payments uq_supplier_payments_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT uq_supplier_payments_reference UNIQUE (payment_reference);


--
-- Name: supplier_refunds uq_supplier_refunds_reference; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT uq_supplier_refunds_reference UNIQUE (refund_reference);


--
-- Name: suppliers uq_suppliers_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.suppliers
    ADD CONSTRAINT uq_suppliers_code UNIQUE (supplier_code);


--
-- Name: tax_rates uq_tax_rates; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.tax_rates
    ADD CONSTRAINT uq_tax_rates UNIQUE (tax_code, jurisdiction_code, effective_from);


--
-- Name: warehouses uq_warehouses_code; Type: CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.warehouses
    ADD CONSTRAINT uq_warehouses_code UNIQUE (warehouse_code);


--
-- Name: idx_p6_001; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_001 ON core.accounts USING btree (parent_account_id);


--
-- Name: idx_p6_003; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_003 ON core.bank_accounts USING btree (branch_id);


--
-- Name: idx_p6_004; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_004 ON core.bank_accounts USING btree (currency_code);


--
-- Name: idx_p6_005; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_005 ON core.bank_reconciliation_items USING btree (bank_reconciliation_id);


--
-- Name: idx_p6_006; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_006 ON core.bank_reconciliation_items USING btree (bank_transaction_id);


--
-- Name: idx_p6_007; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_007 ON core.bank_reconciliation_items USING btree (journal_entry_line_id);


--
-- Name: idx_p6_008; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_008 ON core.bank_reconciliation_items USING btree (matched_by_employee_id);


--
-- Name: idx_p6_010; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_010 ON core.bank_reconciliations USING btree (fiscal_period_id);


--
-- Name: idx_p6_011; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_011 ON core.bank_reconciliations USING btree (prepared_by_employee_id);


--
-- Name: idx_p6_012; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_012 ON core.bank_reconciliations USING btree (reviewed_by_employee_id);


--
-- Name: idx_p6_014; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_014 ON core.bank_transactions USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_015; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_015 ON core.bank_transactions USING btree (currency_code);


--
-- Name: idx_p6_016; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_016 ON core.bank_transactions USING btree (exchange_rate_id);


--
-- Name: idx_p6_017; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_017 ON core.bank_transfers USING btree (approved_by_employee_id);


--
-- Name: idx_p6_018; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_018 ON core.bank_transfers USING btree (fee_currency_code);


--
-- Name: idx_p6_019; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_019 ON core.bank_transfers USING btree (from_bank_account_id);


--
-- Name: idx_p6_020; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_020 ON core.bank_transfers USING btree (from_bank_account_id, from_currency_code);


--
-- Name: idx_p6_021; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_021 ON core.bank_transfers USING btree (from_currency_code);


--
-- Name: idx_p6_023; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_023 ON core.bank_transfers USING btree (incoming_bank_transaction_id, to_bank_account_id);


--
-- Name: idx_p6_025; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_025 ON core.bank_transfers USING btree (outgoing_bank_transaction_id, from_bank_account_id);


--
-- Name: idx_p6_026; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_026 ON core.bank_transfers USING btree (requested_by_employee_id);


--
-- Name: idx_p6_027; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_027 ON core.bank_transfers USING btree (to_bank_account_id);


--
-- Name: idx_p6_028; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_028 ON core.bank_transfers USING btree (to_bank_account_id, to_currency_code);


--
-- Name: idx_p6_029; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_029 ON core.bank_transfers USING btree (to_currency_code);


--
-- Name: idx_p6_030; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_030 ON core.branches USING btree (manager_id);


--
-- Name: idx_p6_031; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_031 ON core.budget_versions USING btree (approved_by_employee_id);


--
-- Name: idx_p6_032; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_032 ON core.budget_versions USING btree (currency_code);


--
-- Name: idx_p6_033; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_033 ON core.budget_versions USING btree (parent_budget_version_id);


--
-- Name: idx_p6_034; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_034 ON core.budget_versions USING btree (prepared_by_employee_id);


--
-- Name: idx_p6_035; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_035 ON core.budgets USING btree (account_id);


--
-- Name: idx_p6_036; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_036 ON core.budgets USING btree (branch_id);


--
-- Name: idx_p6_038; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_038 ON core.budgets USING btree (created_by_employee_id);


--
-- Name: idx_p6_039; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_039 ON core.budgets USING btree (department_id);


--
-- Name: idx_p6_040; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_040 ON core.budgets USING btree (department_id, branch_id);


--
-- Name: idx_p6_041; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_041 ON core.budgets USING btree (fiscal_period_id);


--
-- Name: idx_p6_042; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_042 ON core.customer_credit_note_allocations USING btree (currency_code);


--
-- Name: idx_p6_043; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_043 ON core.customer_credit_note_allocations USING btree (customer_credit_note_id);


--
-- Name: idx_p6_044; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_044 ON core.customer_credit_note_allocations USING btree (customer_credit_note_id, customer_id, currency_code);


--
-- Name: idx_p6_045; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_045 ON core.customer_credit_note_allocations USING btree (customer_id);


--
-- Name: idx_p6_046; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_046 ON core.customer_credit_note_allocations USING btree (customer_invoice_id);


--
-- Name: idx_p6_047; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_047 ON core.customer_credit_note_allocations USING btree (customer_invoice_id, customer_id, currency_code);


--
-- Name: idx_p6_048; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_048 ON core.customer_credit_note_allocations USING btree (performed_by_employee_id);


--
-- Name: idx_p6_050; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_050 ON core.customer_credit_note_allocations USING btree (reversal_of_allocation_id, customer_credit_note_id, customer_invoice_id, customer_id, currency_code);


--
-- Name: idx_p6_052; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_052 ON core.customer_credit_note_items USING btree (customer_invoice_item_id);


--
-- Name: idx_p6_053; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_053 ON core.customer_credit_note_items USING btree (product_id);


--
-- Name: idx_p6_054; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_054 ON core.customer_credit_note_items USING btree (sales_order_item_id);


--
-- Name: idx_p6_055; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_055 ON core.customer_credit_note_items USING btree (sales_order_item_id, product_id);


--
-- Name: idx_p6_056; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_056 ON core.customer_credit_note_items USING btree (tax_rate_id);


--
-- Name: idx_p6_057; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_057 ON core.customer_credit_notes USING btree (branch_id);


--
-- Name: idx_p6_058; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_058 ON core.customer_credit_notes USING btree (currency_code);


--
-- Name: idx_p6_059; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_059 ON core.customer_credit_notes USING btree (customer_id);


--
-- Name: idx_p6_060; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_060 ON core.customer_credit_notes USING btree (customer_invoice_id);


--
-- Name: idx_p6_061; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_061 ON core.customer_credit_notes USING btree (customer_invoice_id, customer_id, currency_code);


--
-- Name: idx_p6_062; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_062 ON core.customer_credit_notes USING btree (exchange_rate_id);


--
-- Name: idx_p6_064; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_064 ON core.customer_invoice_items USING btree (product_id);


--
-- Name: idx_p6_065; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_065 ON core.customer_invoice_items USING btree (sales_order_item_id);


--
-- Name: idx_p6_066; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_066 ON core.customer_invoice_items USING btree (sales_order_item_id, product_id);


--
-- Name: idx_p6_067; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_067 ON core.customer_invoice_items USING btree (tax_rate_id);


--
-- Name: idx_p6_068; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_068 ON core.customer_invoices USING btree (branch_id);


--
-- Name: idx_p6_069; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_069 ON core.customer_invoices USING btree (currency_code);


--
-- Name: idx_p6_070; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_070 ON core.customer_invoices USING btree (customer_id);


--
-- Name: idx_p6_071; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_071 ON core.customer_invoices USING btree (exchange_rate_id);


--
-- Name: idx_p6_072; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_072 ON core.customer_invoices USING btree (sales_order_id);


--
-- Name: idx_p6_073; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_073 ON core.customer_invoices USING btree (sales_order_id, customer_id);


--
-- Name: idx_p6_074; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_074 ON core.customer_payment_allocations USING btree (currency_code);


--
-- Name: idx_p6_075; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_075 ON core.customer_payment_allocations USING btree (customer_id);


--
-- Name: idx_p6_076; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_076 ON core.customer_payment_allocations USING btree (customer_invoice_id);


--
-- Name: idx_p6_077; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_077 ON core.customer_payment_allocations USING btree (customer_invoice_id, customer_id, currency_code);


--
-- Name: idx_p6_078; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_078 ON core.customer_payment_allocations USING btree (customer_payment_id);


--
-- Name: idx_p6_079; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_079 ON core.customer_payment_allocations USING btree (customer_payment_id, customer_id, currency_code);


--
-- Name: idx_p6_080; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_080 ON core.customer_payment_allocations USING btree (performed_by_employee_id);


--
-- Name: idx_p6_082; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_082 ON core.customer_payment_allocations USING btree (reversal_of_allocation_id, customer_payment_id, customer_invoice_id, customer_id, currency_code);


--
-- Name: idx_p6_083; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_083 ON core.customer_payments USING btree (bank_account_id);


--
-- Name: idx_p6_084; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_084 ON core.customer_payments USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_085; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_085 ON core.customer_payments USING btree (branch_id);


--
-- Name: idx_p6_086; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_086 ON core.customer_payments USING btree (currency_code);


--
-- Name: idx_p6_087; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_087 ON core.customer_payments USING btree (customer_id);


--
-- Name: idx_p6_088; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_088 ON core.customer_payments USING btree (exchange_rate_id);


--
-- Name: idx_p6_089; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_089 ON core.customer_payments USING btree (payment_method_id);


--
-- Name: idx_p6_090; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_090 ON core.customer_refunds USING btree (bank_account_id);


--
-- Name: idx_p6_091; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_091 ON core.customer_refunds USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_092; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_092 ON core.customer_refunds USING btree (branch_id);


--
-- Name: idx_p6_093; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_093 ON core.customer_refunds USING btree (currency_code);


--
-- Name: idx_p6_094; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_094 ON core.customer_refunds USING btree (customer_credit_note_id);


--
-- Name: idx_p6_095; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_095 ON core.customer_refunds USING btree (customer_credit_note_id, customer_id, currency_code);


--
-- Name: idx_p6_096; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_096 ON core.customer_refunds USING btree (customer_id);


--
-- Name: idx_p6_097; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_097 ON core.customer_refunds USING btree (customer_payment_id);


--
-- Name: idx_p6_098; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_098 ON core.customer_refunds USING btree (customer_payment_id, customer_id, currency_code);


--
-- Name: idx_p6_099; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_099 ON core.customer_refunds USING btree (exchange_rate_id);


--
-- Name: idx_p6_100; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_100 ON core.customer_refunds USING btree (payment_method_id);


--
-- Name: idx_p6_101; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_101 ON core.customers USING btree (account_manager_id);


--
-- Name: idx_p6_102; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_102 ON core.customers USING btree (credit_limit_currency_code);


--
-- Name: idx_p6_103; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_103 ON core.customers USING btree (home_branch_id);


--
-- Name: idx_p6_104; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_104 ON core.customers USING btree (preferred_currency_code);


--
-- Name: idx_p6_106; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_106 ON core.departments USING btree (manager_id);


--
-- Name: idx_p6_107; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_107 ON core.departments USING btree (parent_department_id);


--
-- Name: idx_p6_108; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_108 ON core.employees USING btree (branch_id);


--
-- Name: idx_p6_109; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_109 ON core.employees USING btree (department_id);


--
-- Name: idx_p6_110; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_110 ON core.employees USING btree (department_id, branch_id);


--
-- Name: idx_p6_111; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_111 ON core.employees USING btree (manager_id);


--
-- Name: idx_p6_112; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_112 ON core.employees USING btree (salary_currency_code);


--
-- Name: idx_p6_114; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_114 ON core.exchange_rates USING btree (quote_currency_code);


--
-- Name: idx_p6_115; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_115 ON core.expense_categories USING btree (default_account_id);


--
-- Name: idx_p6_116; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_116 ON core.expense_categories USING btree (parent_category_id);


--
-- Name: idx_p6_117; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_117 ON core.expenses USING btree (account_id);


--
-- Name: idx_p6_118; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_118 ON core.expenses USING btree (approved_by_employee_id);


--
-- Name: idx_p6_119; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_119 ON core.expenses USING btree (bank_account_id);


--
-- Name: idx_p6_120; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_120 ON core.expenses USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_121; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_121 ON core.expenses USING btree (branch_id);


--
-- Name: idx_p6_122; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_122 ON core.expenses USING btree (currency_code);


--
-- Name: idx_p6_123; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_123 ON core.expenses USING btree (department_id);


--
-- Name: idx_p6_124; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_124 ON core.expenses USING btree (department_id, branch_id);


--
-- Name: idx_p6_125; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_125 ON core.expenses USING btree (employee_id);


--
-- Name: idx_p6_126; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_126 ON core.expenses USING btree (exchange_rate_id);


--
-- Name: idx_p6_127; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_127 ON core.expenses USING btree (expense_category_id);


--
-- Name: idx_p6_128; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_128 ON core.expenses USING btree (payment_method_id);


--
-- Name: idx_p6_129; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_129 ON core.expenses USING btree (supplier_id);


--
-- Name: idx_p6_130; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_130 ON core.expenses USING btree (tax_rate_id);


--
-- Name: idx_p6_131; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_131 ON core.fiscal_periods USING btree (closed_by_employee_id);


--
-- Name: idx_p6_132; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_132 ON core.fixed_asset_categories USING btree (accumulated_depreciation_account_id);


--
-- Name: idx_p6_133; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_133 ON core.fixed_asset_categories USING btree (accumulated_impairment_account_id);


--
-- Name: idx_p6_134; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_134 ON core.fixed_asset_categories USING btree (asset_account_id);


--
-- Name: idx_p6_135; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_135 ON core.fixed_asset_categories USING btree (depreciation_expense_account_id);


--
-- Name: idx_p6_136; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_136 ON core.fixed_asset_categories USING btree (disposal_gain_account_id);


--
-- Name: idx_p6_137; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_137 ON core.fixed_asset_categories USING btree (disposal_loss_account_id);


--
-- Name: idx_p6_138; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_138 ON core.fixed_asset_categories USING btree (impairment_expense_account_id);


--
-- Name: idx_p6_139; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_139 ON core.fixed_asset_categories USING btree (parent_category_id);


--
-- Name: idx_p6_140; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_140 ON core.fixed_asset_transactions USING btree (approved_by_employee_id);


--
-- Name: idx_p6_141; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_141 ON core.fixed_asset_transactions USING btree (asset_id);


--
-- Name: idx_p6_142; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_142 ON core.fixed_asset_transactions USING btree (branch_id);


--
-- Name: idx_p6_143; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_143 ON core.fixed_asset_transactions USING btree (currency_code);


--
-- Name: idx_p6_144; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_144 ON core.fixed_asset_transactions USING btree (department_id);


--
-- Name: idx_p6_145; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_145 ON core.fixed_asset_transactions USING btree (department_id, branch_id);


--
-- Name: idx_p6_146; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_146 ON core.fixed_asset_transactions USING btree (exchange_rate_id);


--
-- Name: idx_p6_147; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_147 ON core.fixed_asset_transactions USING btree (fiscal_period_id);


--
-- Name: idx_p6_148; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_148 ON core.fixed_asset_transactions USING btree (from_branch_id);


--
-- Name: idx_p6_149; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_149 ON core.fixed_asset_transactions USING btree (journal_entry_id);


--
-- Name: idx_p6_151; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_151 ON core.fixed_asset_transactions USING btree (reversal_of_transaction_id, asset_id);


--
-- Name: idx_p6_152; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_152 ON core.fixed_asset_transactions USING btree (supplier_invoice_item_id);


--
-- Name: idx_p6_153; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_153 ON core.fixed_asset_transactions USING btree (to_branch_id);


--
-- Name: idx_p6_154; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_154 ON core.fixed_assets USING btree (asset_category_id);


--
-- Name: idx_p6_155; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_155 ON core.fixed_assets USING btree (branch_id);


--
-- Name: idx_p6_156; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_156 ON core.fixed_assets USING btree (currency_code);


--
-- Name: idx_p6_157; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_157 ON core.fixed_assets USING btree (department_id);


--
-- Name: idx_p6_158; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_158 ON core.fixed_assets USING btree (department_id, branch_id);


--
-- Name: idx_p6_159; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_159 ON core.fixed_assets USING btree (exchange_rate_id);


--
-- Name: idx_p6_160; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_160 ON core.fixed_assets USING btree (parent_asset_id);


--
-- Name: idx_p6_161; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_161 ON core.fixed_assets USING btree (purchase_order_item_id);


--
-- Name: idx_p6_162; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_162 ON core.fixed_assets USING btree (responsible_employee_id);


--
-- Name: idx_p6_163; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_163 ON core.fixed_assets USING btree (supplier_id);


--
-- Name: idx_p6_164; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_164 ON core.fixed_assets USING btree (supplier_invoice_item_id);


--
-- Name: idx_p6_165; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_165 ON core.fixed_assets USING btree (warehouse_id);


--
-- Name: idx_p6_167; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_167 ON core.inventory_balances USING btree (warehouse_id);


--
-- Name: idx_p6_168; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_168 ON core.inventory_movements USING btree (performed_by_employee_id);


--
-- Name: idx_p6_169; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_169 ON core.inventory_movements USING btree (product_id);


--
-- Name: idx_p6_170; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_170 ON core.inventory_movements USING btree (purchase_order_item_id);


--
-- Name: idx_p6_171; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_171 ON core.inventory_movements USING btree (purchase_order_item_id, product_id);


--
-- Name: idx_p6_172; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_172 ON core.inventory_movements USING btree (related_warehouse_id);


--
-- Name: idx_p6_174; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_174 ON core.inventory_movements USING btree (sales_order_item_id);


--
-- Name: idx_p6_175; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_175 ON core.inventory_movements USING btree (sales_order_item_id, product_id);


--
-- Name: idx_p6_176; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_176 ON core.inventory_movements USING btree (warehouse_id);


--
-- Name: idx_p6_177; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_177 ON core.journal_entries USING btree (approved_by_employee_id);


--
-- Name: idx_p6_178; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_178 ON core.journal_entries USING btree (fiscal_period_id);


--
-- Name: idx_p6_179; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_179 ON core.journal_entries USING btree (functional_currency_code);


--
-- Name: idx_p6_180; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_180 ON core.journal_entries USING btree (prepared_by_employee_id);


--
-- Name: idx_p6_182; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_182 ON core.journal_entry_lines USING btree (account_id);


--
-- Name: idx_p6_183; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_183 ON core.journal_entry_lines USING btree (bank_account_id);


--
-- Name: idx_p6_184; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_184 ON core.journal_entry_lines USING btree (bank_account_id, account_id);


--
-- Name: idx_p6_185; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_185 ON core.journal_entry_lines USING btree (branch_id);


--
-- Name: idx_p6_186; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_186 ON core.journal_entry_lines USING btree (currency_code);


--
-- Name: idx_p6_187; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_187 ON core.journal_entry_lines USING btree (customer_id);


--
-- Name: idx_p6_188; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_188 ON core.journal_entry_lines USING btree (department_id);


--
-- Name: idx_p6_189; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_189 ON core.journal_entry_lines USING btree (department_id, branch_id);


--
-- Name: idx_p6_190; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_190 ON core.journal_entry_lines USING btree (exchange_rate_id);


--
-- Name: idx_p6_192; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_192 ON core.journal_entry_lines USING btree (product_id);


--
-- Name: idx_p6_193; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_193 ON core.journal_entry_lines USING btree (supplier_id);


--
-- Name: idx_p6_194; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_194 ON core.journal_entry_lines USING btree (warehouse_id);


--
-- Name: idx_p6_195; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_195 ON core.loan_repayment_schedules USING btree (currency_code);


--
-- Name: idx_p6_197; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_197 ON core.loan_repayment_schedules USING btree (loan_id, currency_code);


--
-- Name: idx_p6_198; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_198 ON core.loan_transactions USING btree (approved_by_employee_id);


--
-- Name: idx_p6_199; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_199 ON core.loan_transactions USING btree (bank_account_id);


--
-- Name: idx_p6_200; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_200 ON core.loan_transactions USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_201; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_201 ON core.loan_transactions USING btree (bank_transaction_id);


--
-- Name: idx_p6_202; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_202 ON core.loan_transactions USING btree (bank_transaction_id, bank_account_id);


--
-- Name: idx_p6_203; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_203 ON core.loan_transactions USING btree (currency_code);


--
-- Name: idx_p6_204; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_204 ON core.loan_transactions USING btree (exchange_rate_id);


--
-- Name: idx_p6_205; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_205 ON core.loan_transactions USING btree (fiscal_period_id);


--
-- Name: idx_p6_206; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_206 ON core.loan_transactions USING btree (journal_entry_id);


--
-- Name: idx_p6_207; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_207 ON core.loan_transactions USING btree (loan_id);


--
-- Name: idx_p6_208; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_208 ON core.loan_transactions USING btree (loan_id, currency_code);


--
-- Name: idx_p6_210; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_210 ON core.loan_transactions USING btree (reversal_of_transaction_id, loan_id);


--
-- Name: idx_p6_211; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_211 ON core.loan_transactions USING btree (schedule_id);


--
-- Name: idx_p6_212; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_212 ON core.loan_transactions USING btree (schedule_id, loan_id, currency_code);


--
-- Name: idx_p6_213; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_213 ON core.loans USING btree (bank_account_id);


--
-- Name: idx_p6_214; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_214 ON core.loans USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_215; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_215 ON core.loans USING btree (branch_id);


--
-- Name: idx_p6_216; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_216 ON core.loans USING btree (currency_code);


--
-- Name: idx_p6_217; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_217 ON core.loans USING btree (interest_expense_account_id);


--
-- Name: idx_p6_218; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_218 ON core.loans USING btree (interest_payable_account_id);


--
-- Name: idx_p6_219; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_219 ON core.loans USING btree (loan_liability_account_id);


--
-- Name: idx_p6_220; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_220 ON core.product_categories USING btree (default_tax_rate_id);


--
-- Name: idx_p6_221; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_221 ON core.product_categories USING btree (parent_category_id);


--
-- Name: idx_p6_222; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_222 ON core.products USING btree (category_id);


--
-- Name: idx_p6_223; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_223 ON core.products USING btree (default_supplier_id);


--
-- Name: idx_p6_224; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_224 ON core.products USING btree (default_tax_rate_id);


--
-- Name: idx_p6_225; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_225 ON core.products USING btree (price_currency_code);


--
-- Name: idx_p6_226; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_226 ON core.purchase_order_items USING btree (product_id);


--
-- Name: idx_p6_228; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_228 ON core.purchase_order_items USING btree (tax_rate_id);


--
-- Name: idx_p6_229; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_229 ON core.purchase_orders USING btree (approved_by_employee_id);


--
-- Name: idx_p6_230; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_230 ON core.purchase_orders USING btree (branch_id);


--
-- Name: idx_p6_231; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_231 ON core.purchase_orders USING btree (currency_code);


--
-- Name: idx_p6_232; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_232 ON core.purchase_orders USING btree (exchange_rate_id);


--
-- Name: idx_p6_233; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_233 ON core.purchase_orders USING btree (ordered_by_employee_id);


--
-- Name: idx_p6_234; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_234 ON core.purchase_orders USING btree (supplier_id);


--
-- Name: idx_p6_235; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_235 ON core.purchase_orders USING btree (warehouse_id);


--
-- Name: idx_p6_236; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_236 ON core.sales_order_items USING btree (product_id);


--
-- Name: idx_p6_238; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_238 ON core.sales_order_items USING btree (tax_rate_id);


--
-- Name: idx_p6_239; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_239 ON core.sales_order_items USING btree (warehouse_id);


--
-- Name: idx_p6_240; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_240 ON core.sales_orders USING btree (branch_id);


--
-- Name: idx_p6_241; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_241 ON core.sales_orders USING btree (currency_code);


--
-- Name: idx_p6_242; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_242 ON core.sales_orders USING btree (customer_id);


--
-- Name: idx_p6_243; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_243 ON core.sales_orders USING btree (employee_id);


--
-- Name: idx_p6_244; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_244 ON core.sales_orders USING btree (exchange_rate_id);


--
-- Name: idx_p6_245; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_245 ON core.supplier_credit_note_allocations USING btree (currency_code);


--
-- Name: idx_p6_246; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_246 ON core.supplier_credit_note_allocations USING btree (performed_by_employee_id);


--
-- Name: idx_p6_248; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_248 ON core.supplier_credit_note_allocations USING btree (reversal_of_allocation_id, supplier_credit_note_id, supplier_invoice_id, supplier_id, currency_code);


--
-- Name: idx_p6_249; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_249 ON core.supplier_credit_note_allocations USING btree (supplier_credit_note_id);


--
-- Name: idx_p6_250; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_250 ON core.supplier_credit_note_allocations USING btree (supplier_credit_note_id, supplier_id, currency_code);


--
-- Name: idx_p6_251; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_251 ON core.supplier_credit_note_allocations USING btree (supplier_id);


--
-- Name: idx_p6_252; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_252 ON core.supplier_credit_note_allocations USING btree (supplier_invoice_id);


--
-- Name: idx_p6_253; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_253 ON core.supplier_credit_note_allocations USING btree (supplier_invoice_id, supplier_id, currency_code);


--
-- Name: idx_p6_254; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_254 ON core.supplier_credit_note_items USING btree (account_id);


--
-- Name: idx_p6_255; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_255 ON core.supplier_credit_note_items USING btree (product_id);


--
-- Name: idx_p6_256; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_256 ON core.supplier_credit_note_items USING btree (purchase_order_item_id);


--
-- Name: idx_p6_257; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_257 ON core.supplier_credit_note_items USING btree (purchase_order_item_id, product_id);


--
-- Name: idx_p6_259; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_259 ON core.supplier_credit_note_items USING btree (supplier_invoice_item_id);


--
-- Name: idx_p6_260; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_260 ON core.supplier_credit_note_items USING btree (tax_rate_id);


--
-- Name: idx_p6_261; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_261 ON core.supplier_credit_notes USING btree (branch_id);


--
-- Name: idx_p6_262; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_262 ON core.supplier_credit_notes USING btree (currency_code);


--
-- Name: idx_p6_263; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_263 ON core.supplier_credit_notes USING btree (exchange_rate_id);


--
-- Name: idx_p6_265; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_265 ON core.supplier_credit_notes USING btree (supplier_invoice_id);


--
-- Name: idx_p6_266; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_266 ON core.supplier_credit_notes USING btree (supplier_invoice_id, supplier_id, currency_code);


--
-- Name: idx_p6_267; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_267 ON core.supplier_invoice_items USING btree (account_id);


--
-- Name: idx_p6_268; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_268 ON core.supplier_invoice_items USING btree (product_id);


--
-- Name: idx_p6_269; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_269 ON core.supplier_invoice_items USING btree (purchase_order_item_id);


--
-- Name: idx_p6_270; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_270 ON core.supplier_invoice_items USING btree (purchase_order_item_id, product_id);


--
-- Name: idx_p6_272; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_272 ON core.supplier_invoice_items USING btree (tax_rate_id);


--
-- Name: idx_p6_273; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_273 ON core.supplier_invoices USING btree (branch_id);


--
-- Name: idx_p6_274; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_274 ON core.supplier_invoices USING btree (currency_code);


--
-- Name: idx_p6_275; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_275 ON core.supplier_invoices USING btree (exchange_rate_id);


--
-- Name: idx_p6_276; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_276 ON core.supplier_invoices USING btree (purchase_order_id);


--
-- Name: idx_p6_277; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_277 ON core.supplier_invoices USING btree (purchase_order_id, supplier_id);


--
-- Name: idx_p6_279; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_279 ON core.supplier_payment_allocations USING btree (currency_code);


--
-- Name: idx_p6_280; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_280 ON core.supplier_payment_allocations USING btree (performed_by_employee_id);


--
-- Name: idx_p6_282; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_282 ON core.supplier_payment_allocations USING btree (reversal_of_allocation_id, supplier_payment_id, supplier_invoice_id, supplier_id, currency_code);


--
-- Name: idx_p6_283; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_283 ON core.supplier_payment_allocations USING btree (supplier_id);


--
-- Name: idx_p6_284; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_284 ON core.supplier_payment_allocations USING btree (supplier_invoice_id);


--
-- Name: idx_p6_285; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_285 ON core.supplier_payment_allocations USING btree (supplier_invoice_id, supplier_id, currency_code);


--
-- Name: idx_p6_286; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_286 ON core.supplier_payment_allocations USING btree (supplier_payment_id);


--
-- Name: idx_p6_287; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_287 ON core.supplier_payment_allocations USING btree (supplier_payment_id, supplier_id, currency_code);


--
-- Name: idx_p6_288; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_288 ON core.supplier_payments USING btree (bank_account_id);


--
-- Name: idx_p6_289; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_289 ON core.supplier_payments USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_290; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_290 ON core.supplier_payments USING btree (branch_id);


--
-- Name: idx_p6_291; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_291 ON core.supplier_payments USING btree (currency_code);


--
-- Name: idx_p6_292; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_292 ON core.supplier_payments USING btree (exchange_rate_id);


--
-- Name: idx_p6_293; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_293 ON core.supplier_payments USING btree (payment_method_id);


--
-- Name: idx_p6_294; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_294 ON core.supplier_payments USING btree (supplier_id);


--
-- Name: idx_p6_295; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_295 ON core.supplier_refunds USING btree (bank_account_id);


--
-- Name: idx_p6_296; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_296 ON core.supplier_refunds USING btree (bank_account_id, currency_code);


--
-- Name: idx_p6_297; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_297 ON core.supplier_refunds USING btree (branch_id);


--
-- Name: idx_p6_298; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_298 ON core.supplier_refunds USING btree (currency_code);


--
-- Name: idx_p6_299; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_299 ON core.supplier_refunds USING btree (exchange_rate_id);


--
-- Name: idx_p6_300; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_300 ON core.supplier_refunds USING btree (payment_method_id);


--
-- Name: idx_p6_301; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_301 ON core.supplier_refunds USING btree (supplier_credit_note_id);


--
-- Name: idx_p6_302; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_302 ON core.supplier_refunds USING btree (supplier_credit_note_id, supplier_id, currency_code);


--
-- Name: idx_p6_303; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_303 ON core.supplier_refunds USING btree (supplier_id);


--
-- Name: idx_p6_304; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_304 ON core.supplier_refunds USING btree (supplier_payment_id);


--
-- Name: idx_p6_305; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_305 ON core.supplier_refunds USING btree (supplier_payment_id, supplier_id, currency_code);


--
-- Name: idx_p6_306; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_306 ON core.suppliers USING btree (preferred_currency_code);


--
-- Name: idx_p6_307; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_307 ON core.warehouses USING btree (branch_id);


--
-- Name: idx_p6_308; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_308 ON core.warehouses USING btree (manager_id);


--
-- Name: idx_p6_bank_transactions_report; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_bank_transactions_report ON core.bank_transactions USING btree (bank_account_id, transaction_date);


--
-- Name: idx_p6_customer_invoices_report; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_customer_invoices_report ON core.customer_invoices USING btree (due_date) WHERE ((document_status)::text = 'POSTED'::text);


--
-- Name: idx_p6_inventory_movements_report; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_inventory_movements_report ON core.inventory_movements USING btree (product_id, warehouse_id, movement_date);


--
-- Name: idx_p6_journal_entries_report; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_journal_entries_report ON core.journal_entries USING btree (posting_date) WHERE ((journal_status)::text = 'POSTED'::text);


--
-- Name: idx_p6_supplier_invoices_report; Type: INDEX; Schema: core; Owner: -
--

CREATE INDEX idx_p6_supplier_invoices_report ON core.supplier_invoices USING btree (due_date) WHERE ((document_status)::text = 'POSTED'::text);


--
-- Name: uq_budget_versions_baseline; Type: INDEX; Schema: core; Owner: -
--

CREATE UNIQUE INDEX uq_budget_versions_baseline ON core.budget_versions USING btree (fiscal_year) WHERE (is_baseline AND ((budget_status)::text = 'APPROVED'::text));


--
-- Name: customer_credit_note_allocations trg_arap_allocation_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR DELETE OR UPDATE ON core.customer_credit_note_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_customer_credit_note_allocations_guard();


--
-- Name: customer_payment_allocations trg_arap_allocation_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR DELETE OR UPDATE ON core.customer_payment_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_customer_payment_allocations_guard();


--
-- Name: supplier_credit_note_allocations trg_arap_allocation_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR DELETE OR UPDATE ON core.supplier_credit_note_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_credit_note_allocations_guard();


--
-- Name: supplier_payment_allocations trg_arap_allocation_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_allocation_guard AFTER INSERT OR DELETE OR UPDATE ON core.supplier_payment_allocations FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_payment_allocations_guard();


--
-- Name: customer_credit_notes trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.customer_credit_notes FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: customer_invoices trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.customer_invoices FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: customer_payments trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.customer_payments FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: customer_refunds trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.customer_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: supplier_credit_notes trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.supplier_credit_notes FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: supplier_invoices trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.supplier_invoices FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: supplier_payments trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.supplier_payments FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: supplier_refunds trg_arap_immutable; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_immutable AFTER DELETE OR UPDATE ON core.supplier_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_arap_immutable();


--
-- Name: customer_credit_note_items trg_arap_line_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR DELETE OR UPDATE ON core.customer_credit_note_items FOR EACH ROW EXECUTE FUNCTION core.fn_customer_credit_note_line_guard();


--
-- Name: customer_invoice_items trg_arap_line_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR DELETE OR UPDATE ON core.customer_invoice_items FOR EACH ROW EXECUTE FUNCTION core.fn_customer_invoice_line_guard();


--
-- Name: supplier_credit_note_items trg_arap_line_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR DELETE OR UPDATE ON core.supplier_credit_note_items FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_credit_note_line_guard();


--
-- Name: supplier_invoice_items trg_arap_line_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_line_guard AFTER INSERT OR DELETE OR UPDATE ON core.supplier_invoice_items FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_invoice_line_guard();


--
-- Name: customer_refunds trg_arap_refund_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_refund_guard AFTER INSERT OR UPDATE ON core.customer_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_customer_refund_guard();


--
-- Name: supplier_refunds trg_arap_refund_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_arap_refund_guard AFTER INSERT OR UPDATE ON core.supplier_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_supplier_refund_guard();


--
-- Name: fixed_asset_transactions trg_asset_post_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_asset_post_guard BEFORE INSERT OR DELETE OR UPDATE ON core.fixed_asset_transactions FOR EACH ROW EXECUTE FUNCTION core.fn_asset_post_guard();


--
-- Name: bank_reconciliation_items trg_bank_match_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_bank_match_guard BEFORE INSERT OR DELETE OR UPDATE ON core.bank_reconciliation_items FOR EACH ROW EXECUTE FUNCTION core.fn_bank_match_guard();


--
-- Name: bank_reconciliations trg_bank_reconciliation_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_bank_reconciliation_guard BEFORE INSERT OR DELETE OR UPDATE ON core.bank_reconciliations FOR EACH ROW EXECUTE FUNCTION core.fn_bank_reconciliation_guard();


--
-- Name: bank_transactions trg_bank_transaction_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_bank_transaction_guard BEFORE INSERT OR DELETE OR UPDATE ON core.bank_transactions FOR EACH ROW EXECUTE FUNCTION core.fn_bank_transaction_guard();


--
-- Name: bank_transfers trg_bank_transfer_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_bank_transfer_guard BEFORE INSERT OR DELETE OR UPDATE ON core.bank_transfers FOR EACH ROW EXECUTE FUNCTION core.fn_bank_transfer_guard();


--
-- Name: journal_entries trg_guard_journal; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_guard_journal AFTER INSERT OR DELETE OR UPDATE ON core.journal_entries FOR EACH ROW EXECUTE FUNCTION core.fn_guard_journal();


--
-- Name: journal_entry_lines trg_guard_journal_line; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_guard_journal_line BEFORE INSERT OR DELETE OR UPDATE ON core.journal_entry_lines FOR EACH ROW EXECUTE FUNCTION core.fn_guard_journal_line();


--
-- Name: accounts trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF account_id, parent_account_id ON core.accounts FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('account_id', 'parent_account_id');


--
-- Name: budget_versions trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF budget_version_id, parent_budget_version_id ON core.budget_versions FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('budget_version_id', 'parent_budget_version_id');


--
-- Name: departments trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF department_id, parent_department_id ON core.departments FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('department_id', 'parent_department_id');


--
-- Name: employees trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF employee_id, manager_id ON core.employees FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('employee_id', 'manager_id');


--
-- Name: expense_categories trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF expense_category_id, parent_category_id ON core.expense_categories FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('expense_category_id', 'parent_category_id');


--
-- Name: fixed_asset_categories trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF asset_category_id, parent_category_id ON core.fixed_asset_categories FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('asset_category_id', 'parent_category_id');


--
-- Name: fixed_assets trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF asset_id, parent_asset_id ON core.fixed_assets FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('asset_id', 'parent_asset_id');


--
-- Name: product_categories trg_hierarchy_cycle; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF category_id, parent_category_id ON core.product_categories FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('category_id', 'parent_category_id');


--
-- Name: inventory_balances trg_inv_guard_balance; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_inv_guard_balance BEFORE DELETE OR UPDATE ON core.inventory_balances FOR EACH ROW EXECUTE FUNCTION core.fn_inv_guard_balance();


--
-- Name: purchase_order_items trg_inv_guard_order_line_quantities; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_inv_guard_order_line_quantities BEFORE UPDATE ON core.purchase_order_items FOR EACH ROW EXECUTE FUNCTION core.fn_inv_guard_order_line_quantities();


--
-- Name: sales_order_items trg_inv_guard_order_line_quantities; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_inv_guard_order_line_quantities BEFORE UPDATE ON core.sales_order_items FOR EACH ROW EXECUTE FUNCTION core.fn_inv_guard_order_line_quantities();


--
-- Name: inventory_movements trg_inv_immutable_movement; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_inv_immutable_movement BEFORE DELETE OR UPDATE ON core.inventory_movements FOR EACH ROW EXECUTE FUNCTION core.fn_inv_immutable_movement();


--
-- Name: inventory_movements trg_inv_prepare_movement; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_inv_prepare_movement BEFORE INSERT ON core.inventory_movements FOR EACH ROW WHEN (((((new.movement_type)::text = ANY ((ARRAY['OPENING_BALANCE'::character varying, 'PURCHASE_RECEIPT'::character varying, 'CUSTOMER_RETURN'::character varying, 'TRANSFER_IN'::character varying, 'ADJUSTMENT_IN'::character varying])::text[])) AND (new.quantity_change > (0)::numeric)) OR (((new.movement_type)::text = ANY ((ARRAY['SALES_ISSUE'::character varying, 'SUPPLIER_RETURN'::character varying, 'TRANSFER_OUT'::character varying, 'ADJUSTMENT_OUT'::character varying, 'WRITE_OFF'::character varying])::text[])) AND (new.quantity_change < (0)::numeric)) OR (((new.movement_type)::text = 'REVERSAL'::text) AND (new.reversal_of_movement_id IS NOT NULL) AND (new.quantity_change <> (0)::numeric)))) EXECUTE FUNCTION core.fn_inv_prepare_movement();


--
-- Name: inventory_movements trg_inv_transfer_pair; Type: TRIGGER; Schema: core; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_inv_transfer_pair AFTER INSERT ON core.inventory_movements DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (((new.movement_type)::text = ANY ((ARRAY['TRANSFER_IN'::character varying, 'TRANSFER_OUT'::character varying])::text[]))) EXECUTE FUNCTION core.fn_inv_check_transfer_pair();


--
-- Name: loan_transactions trg_loan_post_guard; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_loan_post_guard BEFORE INSERT OR DELETE OR UPDATE ON core.loan_transactions FOR EACH ROW EXECUTE FUNCTION core.fn_loan_post_guard();


--
-- Name: accounts trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.accounts FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: bank_accounts trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.bank_accounts FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: branches trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.branches FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: budget_versions trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.budget_versions FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: budgets trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.budgets FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customer_credit_note_items trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customer_credit_note_items FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customer_credit_notes trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customer_credit_notes FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customer_invoice_items trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customer_invoice_items FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customer_invoices trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customer_invoices FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customer_payments trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customer_payments FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customer_refunds trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customer_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: customers trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.customers FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: departments trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.departments FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: employees trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.employees FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: expense_categories trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.expense_categories FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: expenses trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.expenses FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: fixed_asset_categories trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.fixed_asset_categories FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: fixed_assets trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.fixed_assets FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: inventory_balances trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.inventory_balances FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: journal_entries trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.journal_entries FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: loans trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.loans FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: product_categories trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.product_categories FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: products trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.products FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: purchase_order_items trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.purchase_order_items FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: purchase_orders trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.purchase_orders FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: sales_order_items trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.sales_order_items FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: sales_orders trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.sales_orders FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: supplier_credit_note_items trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.supplier_credit_note_items FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: supplier_credit_notes trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.supplier_credit_notes FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: supplier_invoice_items trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.supplier_invoice_items FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: supplier_invoices trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.supplier_invoices FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: supplier_payments trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.supplier_payments FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: supplier_refunds trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.supplier_refunds FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: suppliers trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.suppliers FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: warehouses trg_touch_updated_at; Type: TRIGGER; Schema: core; Owner: -
--

CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.warehouses FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at();


--
-- Name: exchange_rates fk_p6_001_exchange_rates; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.exchange_rates
    ADD CONSTRAINT fk_p6_001_exchange_rates FOREIGN KEY (base_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: exchange_rates fk_p6_002_exchange_rates; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.exchange_rates
    ADD CONSTRAINT fk_p6_002_exchange_rates FOREIGN KEY (quote_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fiscal_periods fk_p6_003_fiscal_periods; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fiscal_periods
    ADD CONSTRAINT fk_p6_003_fiscal_periods FOREIGN KEY (closed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: branches fk_p6_004_branches; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.branches
    ADD CONSTRAINT fk_p6_004_branches FOREIGN KEY (manager_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: departments fk_p6_005_departments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT fk_p6_005_departments FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: departments fk_p6_006_departments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT fk_p6_006_departments FOREIGN KEY (parent_department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: departments fk_p6_007_departments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.departments
    ADD CONSTRAINT fk_p6_007_departments FOREIGN KEY (manager_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: employees fk_p6_008_employees; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT fk_p6_008_employees FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: employees fk_p6_009_employees; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT fk_p6_009_employees FOREIGN KEY (department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: employees fk_p6_010_employees; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT fk_p6_010_employees FOREIGN KEY (manager_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: employees fk_p6_011_employees; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT fk_p6_011_employees FOREIGN KEY (salary_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customers fk_p6_012_customers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customers
    ADD CONSTRAINT fk_p6_012_customers FOREIGN KEY (home_branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customers fk_p6_013_customers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customers
    ADD CONSTRAINT fk_p6_013_customers FOREIGN KEY (account_manager_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customers fk_p6_014_customers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customers
    ADD CONSTRAINT fk_p6_014_customers FOREIGN KEY (credit_limit_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customers fk_p6_015_customers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customers
    ADD CONSTRAINT fk_p6_015_customers FOREIGN KEY (preferred_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: suppliers fk_p6_016_suppliers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.suppliers
    ADD CONSTRAINT fk_p6_016_suppliers FOREIGN KEY (preferred_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: product_categories fk_p6_017_product_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.product_categories
    ADD CONSTRAINT fk_p6_017_product_categories FOREIGN KEY (parent_category_id) REFERENCES core.product_categories(category_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: product_categories fk_p6_018_product_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.product_categories
    ADD CONSTRAINT fk_p6_018_product_categories FOREIGN KEY (default_tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: products fk_p6_019_products; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.products
    ADD CONSTRAINT fk_p6_019_products FOREIGN KEY (category_id) REFERENCES core.product_categories(category_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: products fk_p6_020_products; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.products
    ADD CONSTRAINT fk_p6_020_products FOREIGN KEY (price_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: products fk_p6_021_products; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.products
    ADD CONSTRAINT fk_p6_021_products FOREIGN KEY (default_tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: products fk_p6_022_products; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.products
    ADD CONSTRAINT fk_p6_022_products FOREIGN KEY (default_supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: warehouses fk_p6_023_warehouses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.warehouses
    ADD CONSTRAINT fk_p6_023_warehouses FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: warehouses fk_p6_024_warehouses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.warehouses
    ADD CONSTRAINT fk_p6_024_warehouses FOREIGN KEY (manager_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_orders fk_p6_025_sales_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT fk_p6_025_sales_orders FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_orders fk_p6_026_sales_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT fk_p6_026_sales_orders FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_orders fk_p6_027_sales_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT fk_p6_027_sales_orders FOREIGN KEY (employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_orders fk_p6_028_sales_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT fk_p6_028_sales_orders FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_orders fk_p6_029_sales_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_orders
    ADD CONSTRAINT fk_p6_029_sales_orders FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_order_items fk_p6_030_sales_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT fk_p6_030_sales_order_items FOREIGN KEY (sales_order_id) REFERENCES core.sales_orders(sales_order_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_order_items fk_p6_031_sales_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT fk_p6_031_sales_order_items FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_order_items fk_p6_032_sales_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT fk_p6_032_sales_order_items FOREIGN KEY (warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: sales_order_items fk_p6_033_sales_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.sales_order_items
    ADD CONSTRAINT fk_p6_033_sales_order_items FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_034_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_034_purchase_orders FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_035_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_035_purchase_orders FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_036_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_036_purchase_orders FOREIGN KEY (warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_037_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_037_purchase_orders FOREIGN KEY (ordered_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_038_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_038_purchase_orders FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_039_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_039_purchase_orders FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_orders fk_p6_040_purchase_orders; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_orders
    ADD CONSTRAINT fk_p6_040_purchase_orders FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_order_items fk_p6_041_purchase_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_order_items
    ADD CONSTRAINT fk_p6_041_purchase_order_items FOREIGN KEY (purchase_order_id) REFERENCES core.purchase_orders(purchase_order_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_order_items fk_p6_042_purchase_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_order_items
    ADD CONSTRAINT fk_p6_042_purchase_order_items FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: purchase_order_items fk_p6_043_purchase_order_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.purchase_order_items
    ADD CONSTRAINT fk_p6_043_purchase_order_items FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_balances fk_p6_044_inventory_balances; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_balances
    ADD CONSTRAINT fk_p6_044_inventory_balances FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_balances fk_p6_045_inventory_balances; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_balances
    ADD CONSTRAINT fk_p6_045_inventory_balances FOREIGN KEY (warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_046_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_046_inventory_movements FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_047_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_047_inventory_movements FOREIGN KEY (warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_048_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_048_inventory_movements FOREIGN KEY (purchase_order_item_id) REFERENCES core.purchase_order_items(purchase_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_049_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_049_inventory_movements FOREIGN KEY (sales_order_item_id) REFERENCES core.sales_order_items(sales_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_050_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_050_inventory_movements FOREIGN KEY (related_warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_051_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_051_inventory_movements FOREIGN KEY (reversal_of_movement_id) REFERENCES core.inventory_movements(inventory_movement_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_052_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_052_inventory_movements FOREIGN KEY (performed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoices fk_p6_053_customer_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT fk_p6_053_customer_invoices FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoices fk_p6_054_customer_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT fk_p6_054_customer_invoices FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoices fk_p6_055_customer_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT fk_p6_055_customer_invoices FOREIGN KEY (sales_order_id) REFERENCES core.sales_orders(sales_order_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoices fk_p6_056_customer_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT fk_p6_056_customer_invoices FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoices fk_p6_057_customer_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT fk_p6_057_customer_invoices FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoice_items fk_p6_058_customer_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT fk_p6_058_customer_invoice_items FOREIGN KEY (customer_invoice_id) REFERENCES core.customer_invoices(customer_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoice_items fk_p6_059_customer_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT fk_p6_059_customer_invoice_items FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoice_items fk_p6_060_customer_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT fk_p6_060_customer_invoice_items FOREIGN KEY (sales_order_item_id) REFERENCES core.sales_order_items(sales_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoice_items fk_p6_061_customer_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT fk_p6_061_customer_invoice_items FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_062_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_062_customer_payments FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_063_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_063_customer_payments FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_064_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_064_customer_payments FOREIGN KEY (payment_method_id) REFERENCES core.payment_methods(payment_method_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_065_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_065_customer_payments FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_066_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_066_customer_payments FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_067_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_067_customer_payments FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_068_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_068_customer_payment_allocations FOREIGN KEY (customer_payment_id) REFERENCES core.customer_payments(customer_payment_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_069_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_069_customer_payment_allocations FOREIGN KEY (customer_invoice_id) REFERENCES core.customer_invoices(customer_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_070_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_070_customer_payment_allocations FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_071_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_071_customer_payment_allocations FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_072_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_072_customer_payment_allocations FOREIGN KEY (reversal_of_allocation_id) REFERENCES core.customer_payment_allocations(customer_payment_allocation_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_073_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_073_customer_payment_allocations FOREIGN KEY (performed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_notes fk_p6_074_customer_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT fk_p6_074_customer_credit_notes FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_notes fk_p6_075_customer_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT fk_p6_075_customer_credit_notes FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_notes fk_p6_076_customer_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT fk_p6_076_customer_credit_notes FOREIGN KEY (customer_invoice_id) REFERENCES core.customer_invoices(customer_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_notes fk_p6_077_customer_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT fk_p6_077_customer_credit_notes FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_notes fk_p6_078_customer_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT fk_p6_078_customer_credit_notes FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_items fk_p6_079_customer_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT fk_p6_079_customer_credit_note_items FOREIGN KEY (customer_credit_note_id) REFERENCES core.customer_credit_notes(customer_credit_note_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_items fk_p6_080_customer_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT fk_p6_080_customer_credit_note_items FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_items fk_p6_081_customer_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT fk_p6_081_customer_credit_note_items FOREIGN KEY (sales_order_item_id) REFERENCES core.sales_order_items(sales_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_items fk_p6_082_customer_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT fk_p6_082_customer_credit_note_items FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_items fk_p6_083_customer_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT fk_p6_083_customer_credit_note_items FOREIGN KEY (customer_invoice_item_id) REFERENCES core.customer_invoice_items(customer_invoice_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_084_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_084_customer_credit_note_allocations FOREIGN KEY (customer_credit_note_id) REFERENCES core.customer_credit_notes(customer_credit_note_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_085_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_085_customer_credit_note_allocations FOREIGN KEY (customer_invoice_id) REFERENCES core.customer_invoices(customer_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_086_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_086_customer_credit_note_allocations FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_087_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_087_customer_credit_note_allocations FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_088_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_088_customer_credit_note_allocations FOREIGN KEY (reversal_of_allocation_id) REFERENCES core.customer_credit_note_allocations(customer_credit_note_allocation_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_089_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_089_customer_credit_note_allocations FOREIGN KEY (performed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_090_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_090_customer_refunds FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_091_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_091_customer_refunds FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_092_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_092_customer_refunds FOREIGN KEY (customer_payment_id) REFERENCES core.customer_payments(customer_payment_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_093_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_093_customer_refunds FOREIGN KEY (customer_credit_note_id) REFERENCES core.customer_credit_notes(customer_credit_note_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_094_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_094_customer_refunds FOREIGN KEY (payment_method_id) REFERENCES core.payment_methods(payment_method_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_095_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_095_customer_refunds FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_096_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_096_customer_refunds FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_097_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_097_customer_refunds FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoices fk_p6_098_supplier_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT fk_p6_098_supplier_invoices FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoices fk_p6_099_supplier_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT fk_p6_099_supplier_invoices FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoices fk_p6_100_supplier_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT fk_p6_100_supplier_invoices FOREIGN KEY (purchase_order_id) REFERENCES core.purchase_orders(purchase_order_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoices fk_p6_101_supplier_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT fk_p6_101_supplier_invoices FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoices fk_p6_102_supplier_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT fk_p6_102_supplier_invoices FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoice_items fk_p6_103_supplier_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT fk_p6_103_supplier_invoice_items FOREIGN KEY (supplier_invoice_id) REFERENCES core.supplier_invoices(supplier_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoice_items fk_p6_104_supplier_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT fk_p6_104_supplier_invoice_items FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoice_items fk_p6_105_supplier_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT fk_p6_105_supplier_invoice_items FOREIGN KEY (purchase_order_item_id) REFERENCES core.purchase_order_items(purchase_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoice_items fk_p6_106_supplier_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT fk_p6_106_supplier_invoice_items FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoice_items fk_p6_107_supplier_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT fk_p6_107_supplier_invoice_items FOREIGN KEY (account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_108_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_108_supplier_payments FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_109_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_109_supplier_payments FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_110_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_110_supplier_payments FOREIGN KEY (payment_method_id) REFERENCES core.payment_methods(payment_method_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_111_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_111_supplier_payments FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_112_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_112_supplier_payments FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_113_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_113_supplier_payments FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_114_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_114_supplier_payment_allocations FOREIGN KEY (supplier_payment_id) REFERENCES core.supplier_payments(supplier_payment_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_115_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_115_supplier_payment_allocations FOREIGN KEY (supplier_invoice_id) REFERENCES core.supplier_invoices(supplier_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_116_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_116_supplier_payment_allocations FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_117_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_117_supplier_payment_allocations FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_118_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_118_supplier_payment_allocations FOREIGN KEY (reversal_of_allocation_id) REFERENCES core.supplier_payment_allocations(supplier_payment_allocation_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_119_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_119_supplier_payment_allocations FOREIGN KEY (performed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_notes fk_p6_120_supplier_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT fk_p6_120_supplier_credit_notes FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_notes fk_p6_121_supplier_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT fk_p6_121_supplier_credit_notes FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_notes fk_p6_122_supplier_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT fk_p6_122_supplier_credit_notes FOREIGN KEY (supplier_invoice_id) REFERENCES core.supplier_invoices(supplier_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_notes fk_p6_123_supplier_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT fk_p6_123_supplier_credit_notes FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_notes fk_p6_124_supplier_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT fk_p6_124_supplier_credit_notes FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_125_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_125_supplier_credit_note_items FOREIGN KEY (supplier_credit_note_id) REFERENCES core.supplier_credit_notes(supplier_credit_note_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_126_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_126_supplier_credit_note_items FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_127_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_127_supplier_credit_note_items FOREIGN KEY (purchase_order_item_id) REFERENCES core.purchase_order_items(purchase_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_128_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_128_supplier_credit_note_items FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_129_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_129_supplier_credit_note_items FOREIGN KEY (supplier_invoice_item_id) REFERENCES core.supplier_invoice_items(supplier_invoice_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_130_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_130_supplier_credit_note_items FOREIGN KEY (account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_131_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_131_supplier_credit_note_allocations FOREIGN KEY (supplier_credit_note_id) REFERENCES core.supplier_credit_notes(supplier_credit_note_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_132_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_132_supplier_credit_note_allocations FOREIGN KEY (supplier_invoice_id) REFERENCES core.supplier_invoices(supplier_invoice_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_133_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_133_supplier_credit_note_allocations FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_134_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_134_supplier_credit_note_allocations FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_135_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_135_supplier_credit_note_allocations FOREIGN KEY (reversal_of_allocation_id) REFERENCES core.supplier_credit_note_allocations(supplier_credit_note_allocation_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_136_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_136_supplier_credit_note_allocations FOREIGN KEY (performed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_137_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_137_supplier_refunds FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_138_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_138_supplier_refunds FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_139_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_139_supplier_refunds FOREIGN KEY (supplier_payment_id) REFERENCES core.supplier_payments(supplier_payment_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_140_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_140_supplier_refunds FOREIGN KEY (supplier_credit_note_id) REFERENCES core.supplier_credit_notes(supplier_credit_note_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_141_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_141_supplier_refunds FOREIGN KEY (payment_method_id) REFERENCES core.payment_methods(payment_method_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_142_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_142_supplier_refunds FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_143_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_143_supplier_refunds FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_144_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_144_supplier_refunds FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expense_categories fk_p6_145_expense_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expense_categories
    ADD CONSTRAINT fk_p6_145_expense_categories FOREIGN KEY (parent_category_id) REFERENCES core.expense_categories(expense_category_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expense_categories fk_p6_146_expense_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expense_categories
    ADD CONSTRAINT fk_p6_146_expense_categories FOREIGN KEY (default_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_147_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_147_expenses FOREIGN KEY (expense_category_id) REFERENCES core.expense_categories(expense_category_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_148_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_148_expenses FOREIGN KEY (account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_149_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_149_expenses FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_150_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_150_expenses FOREIGN KEY (department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_151_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_151_expenses FOREIGN KEY (employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_152_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_152_expenses FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_153_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_153_expenses FOREIGN KEY (payment_method_id) REFERENCES core.payment_methods(payment_method_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_154_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_154_expenses FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_155_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_155_expenses FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_156_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_156_expenses FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_157_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_157_expenses FOREIGN KEY (tax_rate_id) REFERENCES core.tax_rates(tax_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_158_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_158_expenses FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_accounts fk_p6_159_bank_accounts; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT fk_p6_159_bank_accounts FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_accounts fk_p6_160_bank_accounts; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT fk_p6_160_bank_accounts FOREIGN KEY (account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_accounts fk_p6_161_bank_accounts; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_accounts
    ADD CONSTRAINT fk_p6_161_bank_accounts FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transactions fk_p6_162_bank_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT fk_p6_162_bank_transactions FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transactions fk_p6_163_bank_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT fk_p6_163_bank_transactions FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transactions fk_p6_164_bank_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT fk_p6_164_bank_transactions FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_165_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_165_bank_transfers FOREIGN KEY (from_bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_166_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_166_bank_transfers FOREIGN KEY (to_bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_167_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_167_bank_transfers FOREIGN KEY (from_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_168_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_168_bank_transfers FOREIGN KEY (to_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_169_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_169_bank_transfers FOREIGN KEY (fee_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_170_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_170_bank_transfers FOREIGN KEY (outgoing_bank_transaction_id) REFERENCES core.bank_transactions(bank_transaction_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_171_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_171_bank_transfers FOREIGN KEY (incoming_bank_transaction_id) REFERENCES core.bank_transactions(bank_transaction_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_172_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_172_bank_transfers FOREIGN KEY (requested_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_173_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_173_bank_transfers FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliations fk_p6_174_bank_reconciliations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT fk_p6_174_bank_reconciliations FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliations fk_p6_175_bank_reconciliations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT fk_p6_175_bank_reconciliations FOREIGN KEY (fiscal_period_id) REFERENCES core.fiscal_periods(fiscal_period_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliations fk_p6_176_bank_reconciliations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT fk_p6_176_bank_reconciliations FOREIGN KEY (prepared_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliations fk_p6_177_bank_reconciliations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliations
    ADD CONSTRAINT fk_p6_177_bank_reconciliations FOREIGN KEY (reviewed_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliation_items fk_p6_178_bank_reconciliation_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliation_items
    ADD CONSTRAINT fk_p6_178_bank_reconciliation_items FOREIGN KEY (bank_reconciliation_id) REFERENCES core.bank_reconciliations(bank_reconciliation_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliation_items fk_p6_179_bank_reconciliation_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliation_items
    ADD CONSTRAINT fk_p6_179_bank_reconciliation_items FOREIGN KEY (bank_transaction_id) REFERENCES core.bank_transactions(bank_transaction_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliation_items fk_p6_180_bank_reconciliation_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliation_items
    ADD CONSTRAINT fk_p6_180_bank_reconciliation_items FOREIGN KEY (journal_entry_line_id) REFERENCES core.journal_entry_lines(journal_entry_line_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_reconciliation_items fk_p6_181_bank_reconciliation_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_reconciliation_items
    ADD CONSTRAINT fk_p6_181_bank_reconciliation_items FOREIGN KEY (matched_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: accounts fk_p6_182_accounts; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.accounts
    ADD CONSTRAINT fk_p6_182_accounts FOREIGN KEY (parent_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entries fk_p6_183_journal_entries; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT fk_p6_183_journal_entries FOREIGN KEY (fiscal_period_id) REFERENCES core.fiscal_periods(fiscal_period_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entries fk_p6_184_journal_entries; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT fk_p6_184_journal_entries FOREIGN KEY (functional_currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entries fk_p6_185_journal_entries; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT fk_p6_185_journal_entries FOREIGN KEY (reversal_of_journal_entry_id) REFERENCES core.journal_entries(journal_entry_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entries fk_p6_186_journal_entries; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT fk_p6_186_journal_entries FOREIGN KEY (prepared_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entries fk_p6_187_journal_entries; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entries
    ADD CONSTRAINT fk_p6_187_journal_entries FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_188_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_188_journal_entry_lines FOREIGN KEY (journal_entry_id) REFERENCES core.journal_entries(journal_entry_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_189_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_189_journal_entry_lines FOREIGN KEY (account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_190_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_190_journal_entry_lines FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_191_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_191_journal_entry_lines FOREIGN KEY (department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_192_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_192_journal_entry_lines FOREIGN KEY (customer_id) REFERENCES core.customers(customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_193_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_193_journal_entry_lines FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_194_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_194_journal_entry_lines FOREIGN KEY (product_id) REFERENCES core.products(product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_195_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_195_journal_entry_lines FOREIGN KEY (warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_196_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_196_journal_entry_lines FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_197_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_197_journal_entry_lines FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_198_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_198_journal_entry_lines FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budget_versions fk_p6_199_budget_versions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budget_versions
    ADD CONSTRAINT fk_p6_199_budget_versions FOREIGN KEY (parent_budget_version_id) REFERENCES core.budget_versions(budget_version_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budget_versions fk_p6_200_budget_versions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budget_versions
    ADD CONSTRAINT fk_p6_200_budget_versions FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budget_versions fk_p6_201_budget_versions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budget_versions
    ADD CONSTRAINT fk_p6_201_budget_versions FOREIGN KEY (prepared_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budget_versions fk_p6_202_budget_versions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budget_versions
    ADD CONSTRAINT fk_p6_202_budget_versions FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_203_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_203_budgets FOREIGN KEY (budget_version_id) REFERENCES core.budget_versions(budget_version_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_204_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_204_budgets FOREIGN KEY (fiscal_period_id) REFERENCES core.fiscal_periods(fiscal_period_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_205_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_205_budgets FOREIGN KEY (account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_206_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_206_budgets FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_207_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_207_budgets FOREIGN KEY (department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_208_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_208_budgets FOREIGN KEY (created_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_209_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_209_fixed_asset_categories FOREIGN KEY (parent_category_id) REFERENCES core.fixed_asset_categories(asset_category_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_210_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_210_fixed_asset_categories FOREIGN KEY (asset_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_211_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_211_fixed_asset_categories FOREIGN KEY (accumulated_depreciation_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_212_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_212_fixed_asset_categories FOREIGN KEY (depreciation_expense_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_213_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_213_fixed_asset_categories FOREIGN KEY (impairment_expense_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_214_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_214_fixed_asset_categories FOREIGN KEY (accumulated_impairment_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_215_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_215_fixed_asset_categories FOREIGN KEY (disposal_gain_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_categories fk_p6_216_fixed_asset_categories; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_categories
    ADD CONSTRAINT fk_p6_216_fixed_asset_categories FOREIGN KEY (disposal_loss_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_217_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_217_fixed_assets FOREIGN KEY (asset_category_id) REFERENCES core.fixed_asset_categories(asset_category_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_218_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_218_fixed_assets FOREIGN KEY (parent_asset_id) REFERENCES core.fixed_assets(asset_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_219_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_219_fixed_assets FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_220_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_220_fixed_assets FOREIGN KEY (department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_221_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_221_fixed_assets FOREIGN KEY (warehouse_id) REFERENCES core.warehouses(warehouse_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_222_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_222_fixed_assets FOREIGN KEY (supplier_id) REFERENCES core.suppliers(supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_223_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_223_fixed_assets FOREIGN KEY (purchase_order_item_id) REFERENCES core.purchase_order_items(purchase_order_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_224_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_224_fixed_assets FOREIGN KEY (supplier_invoice_item_id) REFERENCES core.supplier_invoice_items(supplier_invoice_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_225_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_225_fixed_assets FOREIGN KEY (responsible_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_226_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_226_fixed_assets FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_227_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_227_fixed_assets FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_228_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_228_fixed_asset_transactions FOREIGN KEY (asset_id) REFERENCES core.fixed_assets(asset_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_229_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_229_fixed_asset_transactions FOREIGN KEY (fiscal_period_id) REFERENCES core.fiscal_periods(fiscal_period_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_230_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_230_fixed_asset_transactions FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_231_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_231_fixed_asset_transactions FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_232_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_232_fixed_asset_transactions FOREIGN KEY (department_id) REFERENCES core.departments(department_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_233_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_233_fixed_asset_transactions FOREIGN KEY (from_branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_234_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_234_fixed_asset_transactions FOREIGN KEY (to_branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_235_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_235_fixed_asset_transactions FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_236_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_236_fixed_asset_transactions FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_237_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_237_fixed_asset_transactions FOREIGN KEY (supplier_invoice_item_id) REFERENCES core.supplier_invoice_items(supplier_invoice_item_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_238_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_238_fixed_asset_transactions FOREIGN KEY (journal_entry_id) REFERENCES core.journal_entries(journal_entry_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_239_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_239_fixed_asset_transactions FOREIGN KEY (reversal_of_transaction_id) REFERENCES core.fixed_asset_transactions(asset_transaction_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_240_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_240_loans FOREIGN KEY (branch_id) REFERENCES core.branches(branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_241_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_241_loans FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_242_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_242_loans FOREIGN KEY (loan_liability_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_243_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_243_loans FOREIGN KEY (interest_expense_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_244_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_244_loans FOREIGN KEY (interest_payable_account_id) REFERENCES core.accounts(account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_245_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_245_loans FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_repayment_schedules fk_p6_246_loan_repayment_schedules; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_repayment_schedules
    ADD CONSTRAINT fk_p6_246_loan_repayment_schedules FOREIGN KEY (loan_id) REFERENCES core.loans(loan_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_repayment_schedules fk_p6_247_loan_repayment_schedules; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_repayment_schedules
    ADD CONSTRAINT fk_p6_247_loan_repayment_schedules FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_248_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_248_loan_transactions FOREIGN KEY (loan_id) REFERENCES core.loans(loan_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_249_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_249_loan_transactions FOREIGN KEY (schedule_id) REFERENCES core.loan_repayment_schedules(schedule_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_250_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_250_loan_transactions FOREIGN KEY (fiscal_period_id) REFERENCES core.fiscal_periods(fiscal_period_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_251_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_251_loan_transactions FOREIGN KEY (approved_by_employee_id) REFERENCES core.employees(employee_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_252_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_252_loan_transactions FOREIGN KEY (bank_account_id) REFERENCES core.bank_accounts(bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_253_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_253_loan_transactions FOREIGN KEY (bank_transaction_id) REFERENCES core.bank_transactions(bank_transaction_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_254_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_254_loan_transactions FOREIGN KEY (currency_code) REFERENCES core.currencies(currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_255_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_255_loan_transactions FOREIGN KEY (exchange_rate_id) REFERENCES core.exchange_rates(exchange_rate_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_256_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_256_loan_transactions FOREIGN KEY (journal_entry_id) REFERENCES core.journal_entries(journal_entry_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_257_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_257_loan_transactions FOREIGN KEY (reversal_of_transaction_id) REFERENCES core.loan_transactions(loan_transaction_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: employees fk_p6_258_employees; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.employees
    ADD CONSTRAINT fk_p6_258_employees FOREIGN KEY (department_id, branch_id) REFERENCES core.departments(department_id, branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_259_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_259_expenses FOREIGN KEY (department_id, branch_id) REFERENCES core.departments(department_id, branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_260_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_260_journal_entry_lines FOREIGN KEY (department_id, branch_id) REFERENCES core.departments(department_id, branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: budgets fk_p6_261_budgets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.budgets
    ADD CONSTRAINT fk_p6_261_budgets FOREIGN KEY (department_id, branch_id) REFERENCES core.departments(department_id, branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_assets fk_p6_262_fixed_assets; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_assets
    ADD CONSTRAINT fk_p6_262_fixed_assets FOREIGN KEY (department_id, branch_id) REFERENCES core.departments(department_id, branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_263_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_263_fixed_asset_transactions FOREIGN KEY (department_id, branch_id) REFERENCES core.departments(department_id, branch_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_264_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_264_inventory_movements FOREIGN KEY (sales_order_item_id, product_id) REFERENCES core.sales_order_items(sales_order_item_id, product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: inventory_movements fk_p6_265_inventory_movements; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.inventory_movements
    ADD CONSTRAINT fk_p6_265_inventory_movements FOREIGN KEY (purchase_order_item_id, product_id) REFERENCES core.purchase_order_items(purchase_order_item_id, product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoices fk_p6_266_customer_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoices
    ADD CONSTRAINT fk_p6_266_customer_invoices FOREIGN KEY (sales_order_id, customer_id) REFERENCES core.sales_orders(sales_order_id, customer_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_notes fk_p6_267_customer_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_notes
    ADD CONSTRAINT fk_p6_267_customer_credit_notes FOREIGN KEY (customer_invoice_id, customer_id, currency_code) REFERENCES core.customer_invoices(customer_invoice_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_268_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_268_customer_payment_allocations FOREIGN KEY (customer_invoice_id, customer_id, currency_code) REFERENCES core.customer_invoices(customer_invoice_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_269_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_269_customer_credit_note_allocations FOREIGN KEY (customer_invoice_id, customer_id, currency_code) REFERENCES core.customer_invoices(customer_invoice_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_270_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_270_customer_payment_allocations FOREIGN KEY (customer_payment_id, customer_id, currency_code) REFERENCES core.customer_payments(customer_payment_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_271_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_271_customer_refunds FOREIGN KEY (customer_payment_id, customer_id, currency_code) REFERENCES core.customer_payments(customer_payment_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payment_allocations fk_p6_272_customer_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payment_allocations
    ADD CONSTRAINT fk_p6_272_customer_payment_allocations FOREIGN KEY (reversal_of_allocation_id, customer_payment_id, customer_invoice_id, customer_id, currency_code) REFERENCES core.customer_payment_allocations(customer_payment_allocation_id, customer_payment_id, customer_invoice_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_273_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_273_customer_credit_note_allocations FOREIGN KEY (customer_credit_note_id, customer_id, currency_code) REFERENCES core.customer_credit_notes(customer_credit_note_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_274_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_274_customer_refunds FOREIGN KEY (customer_credit_note_id, customer_id, currency_code) REFERENCES core.customer_credit_notes(customer_credit_note_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_allocations fk_p6_275_customer_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_allocations
    ADD CONSTRAINT fk_p6_275_customer_credit_note_allocations FOREIGN KEY (reversal_of_allocation_id, customer_credit_note_id, customer_invoice_id, customer_id, currency_code) REFERENCES core.customer_credit_note_allocations(customer_credit_note_allocation_id, customer_credit_note_id, customer_invoice_id, customer_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_invoice_items fk_p6_276_customer_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_invoice_items
    ADD CONSTRAINT fk_p6_276_customer_invoice_items FOREIGN KEY (sales_order_item_id, product_id) REFERENCES core.sales_order_items(sales_order_item_id, product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_credit_note_items fk_p6_277_customer_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_credit_note_items
    ADD CONSTRAINT fk_p6_277_customer_credit_note_items FOREIGN KEY (sales_order_item_id, product_id) REFERENCES core.sales_order_items(sales_order_item_id, product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoices fk_p6_278_supplier_invoices; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoices
    ADD CONSTRAINT fk_p6_278_supplier_invoices FOREIGN KEY (purchase_order_id, supplier_id) REFERENCES core.purchase_orders(purchase_order_id, supplier_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_notes fk_p6_279_supplier_credit_notes; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_notes
    ADD CONSTRAINT fk_p6_279_supplier_credit_notes FOREIGN KEY (supplier_invoice_id, supplier_id, currency_code) REFERENCES core.supplier_invoices(supplier_invoice_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_280_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_280_supplier_payment_allocations FOREIGN KEY (supplier_invoice_id, supplier_id, currency_code) REFERENCES core.supplier_invoices(supplier_invoice_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_281_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_281_supplier_credit_note_allocations FOREIGN KEY (supplier_invoice_id, supplier_id, currency_code) REFERENCES core.supplier_invoices(supplier_invoice_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_282_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_282_supplier_payment_allocations FOREIGN KEY (supplier_payment_id, supplier_id, currency_code) REFERENCES core.supplier_payments(supplier_payment_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_283_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_283_supplier_refunds FOREIGN KEY (supplier_payment_id, supplier_id, currency_code) REFERENCES core.supplier_payments(supplier_payment_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payment_allocations fk_p6_284_supplier_payment_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payment_allocations
    ADD CONSTRAINT fk_p6_284_supplier_payment_allocations FOREIGN KEY (reversal_of_allocation_id, supplier_payment_id, supplier_invoice_id, supplier_id, currency_code) REFERENCES core.supplier_payment_allocations(supplier_payment_allocation_id, supplier_payment_id, supplier_invoice_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_285_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_285_supplier_credit_note_allocations FOREIGN KEY (supplier_credit_note_id, supplier_id, currency_code) REFERENCES core.supplier_credit_notes(supplier_credit_note_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_286_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_286_supplier_refunds FOREIGN KEY (supplier_credit_note_id, supplier_id, currency_code) REFERENCES core.supplier_credit_notes(supplier_credit_note_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_allocations fk_p6_287_supplier_credit_note_allocations; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_allocations
    ADD CONSTRAINT fk_p6_287_supplier_credit_note_allocations FOREIGN KEY (reversal_of_allocation_id, supplier_credit_note_id, supplier_invoice_id, supplier_id, currency_code) REFERENCES core.supplier_credit_note_allocations(supplier_credit_note_allocation_id, supplier_credit_note_id, supplier_invoice_id, supplier_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_invoice_items fk_p6_288_supplier_invoice_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_invoice_items
    ADD CONSTRAINT fk_p6_288_supplier_invoice_items FOREIGN KEY (purchase_order_item_id, product_id) REFERENCES core.purchase_order_items(purchase_order_item_id, product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_credit_note_items fk_p6_289_supplier_credit_note_items; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_credit_note_items
    ADD CONSTRAINT fk_p6_289_supplier_credit_note_items FOREIGN KEY (purchase_order_item_id, product_id) REFERENCES core.purchase_order_items(purchase_order_item_id, product_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transactions fk_p6_290_bank_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transactions
    ADD CONSTRAINT fk_p6_290_bank_transactions FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_payments fk_p6_291_customer_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_payments
    ADD CONSTRAINT fk_p6_291_customer_payments FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_payments fk_p6_292_supplier_payments; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_payments
    ADD CONSTRAINT fk_p6_292_supplier_payments FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: customer_refunds fk_p6_293_customer_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.customer_refunds
    ADD CONSTRAINT fk_p6_293_customer_refunds FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: supplier_refunds fk_p6_294_supplier_refunds; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.supplier_refunds
    ADD CONSTRAINT fk_p6_294_supplier_refunds FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: expenses fk_p6_295_expenses; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.expenses
    ADD CONSTRAINT fk_p6_295_expenses FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loans fk_p6_296_loans; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loans
    ADD CONSTRAINT fk_p6_296_loans FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_297_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_297_loan_transactions FOREIGN KEY (bank_account_id, currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_298_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_298_bank_transfers FOREIGN KEY (from_bank_account_id, from_currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_299_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_299_bank_transfers FOREIGN KEY (outgoing_bank_transaction_id, from_bank_account_id) REFERENCES core.bank_transactions(bank_transaction_id, bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_300_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_300_bank_transfers FOREIGN KEY (to_bank_account_id, to_currency_code) REFERENCES core.bank_accounts(bank_account_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: bank_transfers fk_p6_301_bank_transfers; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.bank_transfers
    ADD CONSTRAINT fk_p6_301_bank_transfers FOREIGN KEY (incoming_bank_transaction_id, to_bank_account_id) REFERENCES core.bank_transactions(bank_transaction_id, bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: journal_entry_lines fk_p6_302_journal_entry_lines; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.journal_entry_lines
    ADD CONSTRAINT fk_p6_302_journal_entry_lines FOREIGN KEY (bank_account_id, account_id) REFERENCES core.bank_accounts(bank_account_id, account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_repayment_schedules fk_p6_303_loan_repayment_schedules; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_repayment_schedules
    ADD CONSTRAINT fk_p6_303_loan_repayment_schedules FOREIGN KEY (loan_id, currency_code) REFERENCES core.loans(loan_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_304_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_304_loan_transactions FOREIGN KEY (loan_id, currency_code) REFERENCES core.loans(loan_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_305_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_305_loan_transactions FOREIGN KEY (schedule_id, loan_id, currency_code) REFERENCES core.loan_repayment_schedules(schedule_id, loan_id, currency_code) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_306_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_306_loan_transactions FOREIGN KEY (bank_transaction_id, bank_account_id) REFERENCES core.bank_transactions(bank_transaction_id, bank_account_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: loan_transactions fk_p6_307_loan_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.loan_transactions
    ADD CONSTRAINT fk_p6_307_loan_transactions FOREIGN KEY (reversal_of_transaction_id, loan_id) REFERENCES core.loan_transactions(loan_transaction_id, loan_id) ON DELETE RESTRICT DEFERRABLE;


--
-- Name: fixed_asset_transactions fk_p6_308_fixed_asset_transactions; Type: FK CONSTRAINT; Schema: core; Owner: -
--

ALTER TABLE ONLY core.fixed_asset_transactions
    ADD CONSTRAINT fk_p6_308_fixed_asset_transactions FOREIGN KEY (reversal_of_transaction_id, asset_id) REFERENCES core.fixed_asset_transactions(asset_transaction_id, asset_id) ON DELETE RESTRICT DEFERRABLE;


--
-- PostgreSQL database dump complete
--

\unrestrict Ixh3RISZymIPoKi3uATHvhH7q9LzUZYViaWgftCBOtDYsj4gmQl99a354nckeVE

