-- Part 7E: posted subledger controls; PostgreSQL 15+
BEGIN;
CREATE OR REPLACE FUNCTION core.fn_asset_loan_period(p bigint,d date) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM core.fiscal_periods WHERE fiscal_period_id=p AND period_status='OPEN' AND d BETWEEN start_date AND end_date FOR SHARE) THEN RAISE EXCEPTION USING ERRCODE='P7501',MESSAGE='Posting requires an open fiscal period'; END IF;
END $$;
CREATE OR REPLACE FUNCTION core.fn_asset_post_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE OR REPLACE FUNCTION core.fn_loan_post_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
DROP TRIGGER IF EXISTS trg_asset_post_guard ON core.fixed_asset_transactions;
CREATE TRIGGER trg_asset_post_guard BEFORE INSERT OR UPDATE OR DELETE ON core.fixed_asset_transactions FOR EACH ROW EXECUTE FUNCTION core.fn_asset_post_guard();
DROP TRIGGER IF EXISTS trg_loan_post_guard ON core.loan_transactions;
CREATE TRIGGER trg_loan_post_guard BEFORE INSERT OR UPDATE OR DELETE ON core.loan_transactions FOR EACH ROW EXECUTE FUNCTION core.fn_loan_post_guard();
CREATE OR REPLACE VIEW analytics.vw_asset_carrying_balances AS SELECT a.asset_id,coalesce(sum(t.gross_cost_change_gbp),0) AS gross_cost_gbp,coalesce(sum(t.accumulated_depreciation_change_gbp),0) AS accumulated_depreciation_gbp,coalesce(sum(t.accumulated_impairment_change_gbp),0) AS accumulated_impairment_gbp,coalesce(sum(t.carrying_value_change_gbp),0) AS carrying_value_gbp FROM core.fixed_assets a LEFT JOIN core.fixed_asset_transactions t ON t.asset_id=a.asset_id AND t.transaction_status='POSTED' GROUP BY a.asset_id;
CREATE OR REPLACE VIEW analytics.vw_loan_outstanding_balances AS SELECT a.loan_id,a.currency_code,coalesce(sum(t.principal_change),0) AS outstanding_principal,coalesce(sum(t.interest_payable_change),0) AS interest_payable FROM core.loans a LEFT JOIN core.loan_transactions t ON t.loan_id=a.loan_id AND t.transaction_status='POSTED' GROUP BY a.loan_id,a.currency_code;
COMMIT;
