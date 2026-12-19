"""Stage 137: independent, read-only reconciliation of the loaded learning DB.

Checks live PostgreSQL financial aggregates, not only loader row counts.
Compares against immutable Stage 133 evidence and approved Stage 130/132b
results. Does not reload, change statuses, or approve budget versions.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path

TARGET='finance_analytics_learning'
ZERO=D(0)
PNL=('net_revenue','cost_of_sales','gross_profit','operating_expenses','ebitda',
     'depreciation','ebit','interest_expense','net_fx_gain','profit_before_tax')
OPEX={'6100','6200','6300','6400','6500','6600'}
BUDGET_CODES={'4100','4200','4400','5100','5300','6800','7200'}|OPEX
CREDIT_SIGN={'4100','4200','5300'}
FLOWS=('operating_cash_flow','investing_cash_flow','financing_cash_flow','internal_transfers',
       'realised_bank_fx_effect','unrealised_bank_fx_effect','exchange_effect_on_cash')


def require(ok,msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def load(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def rows(p):
    with p.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f,strict=True))


def ident(n):
    require(bool(re.fullmatch(r'[a-z_][a-z0-9_]*',n)),'Unsafe identifier')
    return '"'+n+'"'


def keyval(v):
    return None if v in (None,'',r'\N') else int(v)


def statement(bal,types):
    bytype=Counter()
    for code,value in bal.items():
        bytype[types[code]]+=value
    rev=-sum((bal[k] for k in ('4100','4200','4400')),ZERO)
    cost=bal['5100']+bal['5300']
    gross=rev-cost
    opex=sum((bal[k] for k in OPEX),ZERO)
    ebitda=gross-opex
    dep=bal['6800'];ebit=ebitda-dep;interest=bal['7200'];fx=-bal['7300']-bal['7400']
    pbt=ebit-interest+fx
    assets=bytype['ASSET']; liabilities=-bytype['LIABILITY']; equity=-bytype['EQUITY']+pbt
    return dict(net_revenue=rev,cost_of_sales=cost,gross_profit=gross,
                operating_expenses=opex,ebitda=ebitda,depreciation=dep,ebit=ebit,
                interest_expense=interest,net_fx_gain=fx,profit_before_tax=pbt,
                assets=assets,liabilities=liabilities,equity=equity,
                balance_sheet_difference=assets-liabilities-equity,
                unclassified_profit_difference=pbt+bytype['REVENUE']+bytype['EXPENSE'])


def make_sql(tables):
    # Every query below runs in one consistent, read-only snapshot.
    count_sql=' UNION ALL '.join(f"SELECT '{n}' AS name,count(*) AS n FROM core.{ident(n)}" for n in sorted(tables))
    documents=[side+'_'+kind for side in ('customer','supplier') for kind in ('invoices','payments','credit_notes','refunds')]
    doc_bad=' UNION ALL '.join(f"SELECT count(*) n FROM core.{ident(n)} WHERE document_status IS DISTINCT FROM 'POSTED' OR posted_at IS NULL" for n in documents)
    return f"""BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout=0;
SET LOCAL lock_timeout='10s';
WITH
gl AS (
 SELECT j.fiscal_period_id,a.account_code,l.branch_id,l.department_id,
 l.debit_amount_gbp dr,l.credit_amount_gbp cr,l.bank_account_id,
 j.posting_event_key
 FROM core.journal_entry_lines l JOIN core.journal_entries j USING(journal_entry_id)
 JOIN core.accounts a USING(account_id)
),
month_account AS (
 SELECT fiscal_period_id,account_code,sum(dr) debit,sum(cr) credit,
 sum(dr-cr) net,
 sum(CASE WHEN posting_event_key LIKE 'FX_REVALUE:%' OR posting_event_key LIKE 'FX_REVERSE:%' THEN dr-cr ELSE 0 END) valuation
 FROM gl GROUP BY 1,2
),
actual_grain AS (
 SELECT fiscal_period_id,account_code,branch_id,
 CASE WHEN account_code IN ('6100','6200','6300','6400','6500','6600') THEN department_id ELSE NULL END department_id,
 sum(CASE WHEN account_code IN ('4100','4200','5300') THEN cr-dr ELSE dr-cr END) actual
 FROM gl WHERE account_code IN ({','.join("'"+c+"'" for c in sorted(BUDGET_CODES))})
 GROUP BY 1,2,3,4
),
physical AS (
 SELECT r.fiscal_period_id,t.transaction_type,
 sum(round(t.amount*t.exchange_rate_to_gbp,2)) spot,
 sum(l.debit_amount_gbp-l.credit_amount_gbp) carrying
 FROM core.bank_transactions t JOIN core.bank_reconciliation_items i USING(bank_transaction_id)
 JOIN core.bank_reconciliations r USING(bank_reconciliation_id)
 JOIN core.journal_entry_lines l USING(journal_entry_line_id)
 GROUP BY 1,2
),
bank_start AS (
 SELECT coalesce(sum(l.debit_amount_gbp-l.credit_amount_gbp),0) amount
 FROM core.journal_entry_lines l JOIN core.journal_entries j USING(journal_entry_id)
 WHERE l.bank_account_id IS NOT NULL AND j.posting_event_key LIKE 'OPENING:%'
),
native_replay AS (
 SELECT t.bank_transaction_id,t.bank_account_id,t.statement_balance,
 b.opening_balance+sum(t.amount) OVER(PARTITION BY t.bank_account_id ORDER BY t.transaction_date,t.bank_transaction_id ROWS UNBOUNDED PRECEDING) expected
 FROM core.bank_transactions t JOIN core.bank_accounts b USING(bank_account_id)
),
native_closing AS (
 SELECT b.bank_account_id,b.currency_code,b.opening_balance,
 b.opening_balance+coalesce(sum(t.amount),0) closing,
 least(b.opening_balance,coalesce((SELECT min(n.expected) FROM native_replay n WHERE n.bank_account_id=b.bank_account_id),b.opening_balance)) minimum
 FROM core.bank_accounts b LEFT JOIN core.bank_transactions t USING(bank_account_id)
 GROUP BY b.bank_account_id,b.currency_code,b.opening_balance
),
rec_sums AS (
 SELECT bank_reconciliation_id,sum(bank_amount) bank_amount,sum(ledger_amount) ledger_amount
 FROM core.bank_reconciliation_items GROUP BY 1
),
rec_headers AS (
 SELECT r.*,lag(statement_closing_balance) OVER(PARTITION BY bank_account_id ORDER BY statement_start_date) previous_close
 FROM core.bank_reconciliations r
),
journal_errors AS (
 SELECT j.journal_entry_id FROM core.journal_entries j LEFT JOIN core.journal_entry_lines l USING(journal_entry_id)
 GROUP BY 1 HAVING count(l.journal_entry_line_id)<2 OR coalesce(sum(l.debit_amount_gbp-l.credit_amount_gbp),0)<>0
),
counts AS ({count_sql})
SELECT json_build_object(
 'database',current_database(),
 'row_counts',(SELECT json_object_agg(name,n) FROM counts),
 'accounts',(SELECT json_agg(json_build_object('code',account_code,'type',account_type)) FROM core.accounts),
 'periods',(SELECT json_agg(row_to_json(p) ORDER BY start_date) FROM (SELECT fiscal_period_id,fiscal_year,period_number,start_date,end_date FROM core.fiscal_periods) p),
 'monthly_accounts',(SELECT json_agg(row_to_json(m)) FROM month_account m),
 'physical_flows',(SELECT json_agg(row_to_json(f)) FROM physical f),
 'opening_cash',(SELECT amount FROM bank_start),
 'bank_accounts',(SELECT json_agg(json_build_object('bank_account_id',b.bank_account_id,'code',a.account_code)) FROM core.bank_accounts b JOIN core.accounts a USING(account_id)),
 'native_banks',(SELECT json_agg(row_to_json(n)) FROM native_closing n),
 'budgets',(SELECT json_agg(json_build_object('budget_id',b.budget_id,'version',b.budget_version_id,'period',b.fiscal_period_id,'code',a.account_code,'branch',b.branch_id,'department',b.department_id,'amount',b.budget_amount_gbp,'method',b.planning_method)) FROM core.budgets b JOIN core.accounts a USING(account_id)),
 'grain_actuals',(SELECT json_agg(row_to_json(g)) FROM actual_grain g),
 'inventory_value',(SELECT sum(inventory_value_gbp) FROM core.inventory_balances),
 'inventory_units',(SELECT sum(quantity_on_hand) FROM core.inventory_balances),
 'asset_cost',(SELECT sum(gross_cost_change_gbp) FROM core.fixed_asset_transactions),
 'asset_depreciation',(SELECT sum(accumulated_depreciation_change_gbp) FROM core.fixed_asset_transactions),
 'loan_principal',(SELECT sum(principal_change) FROM core.loan_transactions),
 'loan_interest',(SELECT sum(interest_expense_amount) FROM core.loan_transactions),
 'violations',json_build_object(
 'unbalanced_journals',(SELECT count(*) FROM journal_errors),
 'incorrect_journal_posting',(SELECT count(*) FROM core.journal_entries j JOIN core.fiscal_periods p USING(fiscal_period_id) WHERE j.journal_status IS DISTINCT FROM 'POSTED' OR j.posting_date IS DISTINCT FROM j.entry_date OR j.posted_at IS NULL OR j.approved_by_employee_id IS NULL OR j.approved_by_employee_id=j.prepared_by_employee_id OR j.entry_date NOT BETWEEN p.start_date AND p.end_date),
 'unposted_commercial_documents',(SELECT sum(n) FROM ({doc_bad}) q),
 'unposted_expenses',(SELECT count(*) FROM core.expenses WHERE expense_status IS DISTINCT FROM 'POSTED' OR posted_at IS NULL),
 'unposted_asset_transactions',(SELECT count(*) FROM core.fixed_asset_transactions WHERE transaction_status IS DISTINCT FROM 'POSTED' OR posted_at IS NULL),
 'unposted_loan_transactions',(SELECT count(*) FROM core.loan_transactions WHERE transaction_status IS DISTINCT FROM 'POSTED' OR posted_at IS NULL),
 'native_statement_replay',(SELECT count(*) FROM native_replay WHERE expected IS DISTINCT FROM statement_balance),
 'bank_match_coverage',(SELECT count(*) FROM (SELECT t.bank_transaction_id FROM core.bank_transactions t LEFT JOIN core.bank_reconciliation_items i USING(bank_transaction_id) GROUP BY 1 HAVING count(i.bank_reconciliation_item_id)<>1) q),
 'bank_match_values',(SELECT count(*) FROM core.bank_reconciliation_items i LEFT JOIN core.bank_transactions t USING(bank_transaction_id) LEFT JOIN core.journal_entry_lines l USING(journal_entry_line_id) LEFT JOIN core.journal_entries j USING(journal_entry_id) JOIN core.bank_reconciliations r USING(bank_reconciliation_id)
 WHERE t.bank_transaction_id IS NULL OR l.journal_entry_line_id IS NULL OR i.matching_status IS DISTINCT FROM 'MATCHED' OR i.item_type IS DISTINCT FROM 'MATCHED_TRANSACTION' OR i.matching_method IS DISTINCT FROM 'SOURCE_EXACT' OR i.bank_amount IS DISTINCT FROM t.amount OR i.ledger_amount IS DISTINCT FROM (l.debit_amount-l.credit_amount) OR i.bank_amount IS DISTINCT FROM i.ledger_amount OR l.bank_account_id IS DISTINCT FROM t.bank_account_id OR r.bank_account_id IS DISTINCT FROM t.bank_account_id OR j.fiscal_period_id IS DISTINCT FROM r.fiscal_period_id OR j.entry_date IS DISTINCT FROM t.transaction_date OR l.currency_code IS DISTINCT FROM t.currency_code OR l.exchange_rate_to_gbp IS DISTINCT FROM t.exchange_rate_to_gbp),
 'bank_month_controls',(SELECT count(*) FROM rec_headers r JOIN core.bank_accounts b USING(bank_account_id) JOIN core.fiscal_periods p USING(fiscal_period_id) LEFT JOIN rec_sums s USING(bank_reconciliation_id)
 WHERE r.reconciliation_status IS DISTINCT FROM 'CLOSED' OR r.reconciliation_difference IS DISTINCT FROM 0 OR r.reviewed_at IS NULL OR r.closed_at IS NULL OR r.reviewed_by_employee_id IS NULL OR r.reviewed_by_employee_id=r.prepared_by_employee_id OR r.statement_start_date IS DISTINCT FROM p.start_date OR r.statement_end_date IS DISTINCT FROM p.end_date OR r.statement_opening_balance IS DISTINCT FROM coalesce(r.previous_close,b.opening_balance) OR r.statement_closing_balance-r.statement_opening_balance IS DISTINCT FROM coalesce(s.bank_amount,0) OR r.ledger_closing_balance IS DISTINCT FROM r.statement_closing_balance OR r.ledger_closing_balance-r.statement_opening_balance IS DISTINCT FROM coalesce(s.ledger_amount,0)),
 'negative_inventory',(SELECT count(*) FROM core.inventory_balances WHERE quantity_on_hand<0 OR quantity_reserved<0 OR quantity_reserved>quantity_on_hand OR inventory_value_gbp<0),
 'inventory_quantities',(SELECT count(*) FROM core.inventory_balances b LEFT JOIN (SELECT product_id,warehouse_id,sum(quantity_change) q FROM core.inventory_movements GROUP BY 1,2) m USING(product_id,warehouse_id) WHERE b.quantity_on_hand IS DISTINCT FROM coalesce(m.q,0)),
 'non_draft_budgets',(SELECT count(*) FROM core.budget_versions WHERE budget_status IS DISTINCT FROM 'DRAFT'),
 'budget_wrong_year',(SELECT count(*) FROM core.budgets b JOIN core.budget_versions v USING(budget_version_id) JOIN core.fiscal_periods p USING(fiscal_period_id) WHERE v.fiscal_year IS DISTINCT FROM p.fiscal_year)
 ));
ROLLBACK;
"""


def reconcile(actual, m, evidence, financial, bank, review, paths):
    differences=[]
    checks=Counter()
    def compare(label,got,want,category):
        checks[category]+=1
        if got!=want:
            differences.append(dict(check=label,actual=str(got),expected=str(want)))
    def num(label,got,want,category):
        compare(label,D(got),D(want),category)
    compare('database',actual['database'],TARGET,'coverage')
    compare('table_row_counts',actual['row_counts'],{t['table']:t['rows'] for t in m['tables']},'coverage')
    for k,v in actual['violations'].items():
        num(k,v,0,'sql_controls')
    types={r['code']:r['type'] for r in actual['accounts']}
    compare('account count',len(types),69,'coverage')
    periods=actual['periods']
    compare('fiscal months',len(periods),60,'coverage')
    bymonth=defaultdict(Counter); valuation=defaultdict(Counter); debit=Counter();credit=Counter()
    for r in actual['monthly_accounts']:
        pid=int(r['fiscal_period_id']);code=r['account_code']
        bymonth[pid][code]+=D(r['net'])
        valuation[pid][code]+=D(r['valuation'])
        debit[code]+=D(r['debit']);credit[code]+=D(r['credit'])
    bankcodes={int(r['bank_account_id']):r['code'] for r in actual['bank_accounts']}
    flows=defaultdict(Counter)
    txcat={k:'operating_cash_flow' for k in ('CUSTOMER_PAYMENT','SUPPLIER_PAYMENT','CUSTOMER_REFUND','SUPPLIER_REFUND','EXPENSE')}
    txcat['ASSET_ACQUISITION']='investing_cash_flow'
    txcat.update({k:'financing_cash_flow' for k in ('LOAN_DRAWDOWN','LOAN_PRINCIPAL_REPAYMENT','LOAN_INTEREST_PAYMENT')})
    txcat.update({k:'internal_transfers' for k in ('TRANSFER_IN','TRANSFER_OUT')})
    for r in actual['physical_flows']:
        pid=int(r['fiscal_period_id']); cat=txcat.get(r['transaction_type'])
        require(cat is not None,'Unknown bank transaction type '+r['transaction_type'])
        flows[pid][cat]+=D(r['spot'])
        flows[pid]['realised_bank_fx_effect']+=D(r['carrying'])-D(r['spot'])
    monthly_expected={int(r['fiscal_period_id']):r for r in evidence['monthly']}
    compare('monthly evidence coverage',set(monthly_expected),{int(p['fiscal_period_id']) for p in periods},'coverage')
    num('opening cash',actual['opening_cash'],financial['cash_flow_statement_gbp']['opening_cash'],'financial_totals')
    prior=D(actual['opening_cash']); cumul=Counter(); accumulated_fx=ZERO; monthly=[]; balances={}
    for pp in periods:
        pid=int(pp['fiscal_period_id']); mov=bymonth[pid];cumul.update(mov);balances[pid]=cumul.copy()
        pf=statement(mov,types);bs=statement(cumul,types)
        unrealised=-valuation[pid]['7300']-valuation[pid]['7400'];accumulated_fx+=unrealised
        unreal_bank=sum((valuation[pid][k] for k in bankcodes.values()),ZERO)
        cash=sum((cumul[k] for k in bankcodes.values()),ZERO)
        flow=flows[pid];exchange=flow['realised_bank_fx_effect']+unreal_bank
        row=dict(fiscal_period_id=pid,period_start=pp['start_date'],period_end=pp['end_date'],
                 **{k:pf[k] for k in PNL},realised_fx_gain=pf['net_fx_gain']-unrealised,
                 unrealised_fx_gain=unrealised,closing_unrealised_fx=accumulated_fx,
                 closing_assets=bs['assets'],closing_liabilities=bs['liabilities'],closing_equity=bs['equity'],
                 opening_cash=prior,closing_cash=cash,unrealised_bank_fx_effect=unreal_bank,
                 exchange_effect_on_cash=exchange,balance_sheet_difference=bs['balance_sheet_difference'],
                 cash_flow_difference=prior+sum((flow[k] for k in FLOWS[:4]),ZERO)+exchange-cash,
                 closing_trial_balance_debit=sum((max(v,ZERO) for v in cumul.values()),ZERO),
                 closing_trial_balance_credit=sum((max(-v,ZERO) for v in cumul.values()),ZERO))
        row.update({k:flow[k] for k in FLOWS[:5]})
        num(f'{pid}: unclassified profit',pf['unclassified_profit_difference'],0,'monthly_controls')
        num(f'{pid}: trial balance',sum(cumul.values(),ZERO),0,'monthly_controls')
        e=monthly_expected[pid]
        for k,v in row.items():
            if k not in ('fiscal_period_id','period_start','period_end'):
                num(f'{pid}:{k}',v,e[k],'monthly_financials')
            else:
                compare(f'{pid}:{k}',str(v),e[k],'monthly_financials')
        monthly.append(row);prior=cash
    annual_expected={int(r['fiscal_year']):r for r in evidence['annual']}
    years=defaultdict(list)
    for pp,row in zip(periods,monthly):
        years[int(pp['fiscal_year'])].append(row)
    compare('annual evidence coverage',set(annual_expected),set(years),'coverage')
    for year,rs in years.items():
        compare(f'{year}: months',len(rs),12,'annual_financials')
        first,last=rs[0],rs[-1]
        annual={k:sum((r[k] for r in rs),ZERO) for k in PNL+FLOWS+('realised_fx_gain','unrealised_fx_gain')}
        annual.update(opening_cash=first['opening_cash'],closing_cash=last['closing_cash'],
                      closing_assets=last['closing_assets'],closing_liabilities=last['closing_liabilities'],
                      closing_equity=last['closing_equity'],closing_trial_balance_debit=last['closing_trial_balance_debit'],
                      closing_trial_balance_credit=last['closing_trial_balance_credit'],
                      balance_sheet_difference=last['balance_sheet_difference'],
                      cash_flow_difference=sum((r['cash_flow_difference'] for r in rs),ZERO))
        for k,v in annual.items():
            num(f'{year}:{k}',v,annual_expected[year][k],'annual_financials')
    final=statement(cumul,types)
    final.update(opening_cash=D(actual['opening_cash']),closing_cash=monthly[-1]['closing_cash'],
                 terminal_bank_valuation=sum((r['unrealised_bank_fx_effect'] for r in monthly),ZERO),
                 cash_bridge_difference=sum((r['cash_flow_difference'] for r in monthly),ZERO),
                 closing_trial_balance_debit=monthly[-1]['closing_trial_balance_debit'],
                 closing_trial_balance_credit=monthly[-1]['closing_trial_balance_credit'])
    final['gross_margin_pct']=final['gross_profit']*100/final['net_revenue']
    final['ebitda_margin_pct']=final['ebitda']*100/final['net_revenue']
    for k,v in financial['financial_statements_gbp'].items():
        if k.endswith('_pct'):
            compare(k,abs(final[k]-D(v))<=D('1e-21'),True,'financial_totals')
        else:
            num(k,final[k],v,'financial_totals')
    cash={k:sum((r[k] for r in monthly),ZERO) for k in FLOWS if k!='unrealised_bank_fx_effect'}
    cash.update(opening_cash=final['opening_cash'],closing_cash=final['closing_cash'],
                terminal_bank_fx_effect=final['terminal_bank_valuation'],
                cash_flow_difference=final['cash_bridge_difference'],
                net_cash_flows=sum((r[k] for r in monthly for k in FLOWS[:4]),ZERO))
    for k,v in financial['cash_flow_statement_gbp'].items():
        num(k,cash[k],v,'cash_flow')
    num('debit turnover',sum(debit.values(),ZERO),financial['total_debit_turnover_gbp'],'trial_balance')
    num('credit turnover',sum(credit.values(),ZERO),financial['total_credit_turnover_gbp'],'trial_balance')
    compare('trial balance account coverage',set(types),{r['account_code'] for r in evidence['trial']},'trial_balance')
    for r in evidence['trial']:
        code=r['account_code']
        num(code+':debits',debit[code],r['debit_turnover_gbp'],'trial_balance')
        num(code+':credits',credit[code],r['credit_turnover_gbp'],'trial_balance')
        num(code+':closing',cumul[code],D(r['closing_debit_gbp'])-D(r['closing_credit_gbp']),'trial_balance')
    for r in evidence['controls']:
        pid=int(r['fiscal_period_id']);code=r['account_code']
        num(f'{pid}:{code}:control',balances[pid][code],r['expected_gbp'],'monthly_party_and_bank_controls')
    compare('native bank coverage',set(bank['bank_accounts']),{str(r['bank_account_id']) for r in actual['native_banks']},'bank_controls')
    for r in actual['native_banks']:
        bid=str(r['bank_account_id']);e=bank['bank_accounts'][bid]
        for k,ek in [('opening_balance','opening_native'),('closing','closing_native'),('minimum','minimum_native')]:
            num(f'bank {bid}:{k}',r[k],e[ek],'bank_controls')
        num(f'bank {bid}:GL closing',cumul[bankcodes[int(bid)]],e['closing_gbp'],'bank_controls')
    num('inventory value',actual['inventory_value'],review['operational_metrics']['closing_inventory_gbp'],'inventory')
    num('inventory GL',actual['inventory_value'],cumul['1300'],'inventory')
    for metric,table,column in [('inventory_units','inventory_balances','quantity_on_hand'),
                                ('asset_cost','fixed_asset_transactions','gross_cost_change_gbp'),
                                ('asset_depreciation','fixed_asset_transactions','accumulated_depreciation_change_gbp'),
                                ('loan_principal','loan_transactions','principal_change'),
                                ('loan_interest','loan_transactions','interest_expense_amount')]:
        num(metric,actual[metric],sum((D(r[column]) for r in rows(paths[table])),ZERO),'capital_inventory')
    gr={}
    for r in actual['grain_actuals']:
        k=(int(r['fiscal_period_id']),r['account_code'],keyval(r['branch_id']),keyval(r['department_id']))
        require(k not in gr,'Duplicate actual grain')
        gr[k]=D(r['actual'])
    budgets={int(r['budget_id']):r for r in actual['budgets']}
    compare('budget row coverage',len(budgets),len(evidence['budget']),'budget')
    compare('budget ID coverage',set(budgets),{int(r['budget_id']) for r in evidence['budget']},'budget')
    used=set()
    for r in evidence['budget']:
        bid=int(r['budget_id']);b=budgets[bid];k=(int(r['fiscal_period_id']),r['account_code'],keyval(r['branch_id']),keyval(r['department_id']))
        used.add(k)
        compare(f'budget {bid}:grain',(int(b['version']),int(b['period']),b['code'],keyval(b['branch']),keyval(b['department'])),
                (int(r['budget_version_id']),*k),'budget')
        compare(f'budget {bid}:method',b['method'],r['planning_method'],'budget')
        num(f'budget {bid}:approved amount',b['amount'],r['recalibrated_budget_amount_gbp'],'budget')
        num(f'budget {bid}:actual',gr.get(k,ZERO),r['actual_amount_gbp'],'budget')
        if r['planning_method']=='ACTUAL_TO_DATE':
            num(f'budget {bid}:cutoff actual',b['amount'],gr.get(k,ZERO),'budget_actual_to_date')
    compare('unmapped actual budget grains',set(gr)-used,set(),'budget')
    return dict(check_counts=dict(checks),differences=differences,financial_statements_gbp=final,cash_flow_statement_gbp=cash,
                capital_and_inventory={k:actual[k] for k in ('asset_cost','asset_depreciation','loan_principal','loan_interest','inventory_units','inventory_value')},
                sql_violations=actual['violations'],monthly_periods=len(monthly),annual_years=len(years),
                monthly_party_and_bank_control_rows=len(evidence['controls']),budget_rows_checked=len(evidence['budget']),
                trial_balance_accounts=len(evidence['trial']))


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--profile',choices=['learning'],default='learning')
    ap.add_argument('--host',default='localhost');ap.add_argument('--port',default='5432')
    ap.add_argument('--user',default='postgres');ap.add_argument('--psql',default='psql')
    args=ap.parse_args();root=Path(__file__).resolve().parents[2];reports=root/'reports'
    gp=reports/'phase09l9a_learning_final_canonical_dataset.json'
    vp=reports/'phase09l9b_learning_schema_compatibility.json'
    lp=reports/'phase09l9d_learning_database_load.json'
    bp=reports/'phase09l8c_learning_business_approval.json'
    fp=reports/'phase09l7l_learning_final_fx_financial_validation.json'
    rp=reports/'phase09l8e_learning_corrected_business_readiness_review.json'
    bankp=reports/'phase09l7h_learning_fx_bank_reconciliation.json'
    sp=root/'data/data_dictionary/schema_contract.json'
    g,v,l,approval,f,review,bank,schema=map(load,(gp,vp,lp,bp,fp,rp,bankp,sp))
    w=(root/g['plan_path']).resolve();mp=(root/g['canonical_manifest_path']).resolve();m=load(mp)
    hashes={p:sha(p) for p in (gp,vp,lp,bp,fp,rp,bankp,sp,mp,w/'manifest.json')}
    require(w.is_relative_to((root/'data/calibration/learning').resolve()) and mp.is_relative_to(w) and g==load(w/'manifest.json'),'Canonical path or gate drift')
    require(all(r['validation_pass'] and r['profile']=='learning' for r in (g,v,l,approval,f,review,bank,m)), 'Prior gate failed')
    require(l['database']==TARGET and l['database_loaded'] and l['transaction_committed'] and l['unresolved_catalog_differences']==0 and l['budget_status']=='DRAFT','Stage 136 not complete')
    require(hashes[mp]==g['canonical_manifest_sha256']==v['canonical_manifest_sha256']==l['canonical_manifest_sha256'] and hashes[vp]==l['structural_validation_sha256'] and hashes[bp]==g['business_approval_sha256']==l['business_approval_sha256']==m['business_approval_sha256'] and hashes[sp]==m['schema_sha256']==l['schema_sha256'],'Manifest, approval or schema mismatch')
    require(hashes[fp]==m['financial_validation_sha256']==approval['final_fx_financial_validation_sha256'] and hashes[rp]==approval['business_review_sha256'] and hashes[bankp]==f['bank_reconciliation_sha256'] and approval['business_approval_complete'],'Financial evidence mismatch')
    require(len(m['tables'])==m['table_count']==l['table_count']==53 and m['total_rows']==l['loaded_rows']==1979306,'Unexpected load totals')
    tables={t['table']:t for t in m['tables']}
    require(len(tables)==53 and {n:t['rows'] for n,t in tables.items()}==l['core_row_counts'] and set(l['source_value_comparison_tables'])==set(tables),'Load evidence table coverage')
    paths={}
    for n,t in tables.items():
        p=(w/t['path']).resolve()
        require(p.is_relative_to(w) and p.stat().st_size==t['bytes'] and sha(p)==t['sha256'],'Canonical CSV drift '+n)
        paths[n]=p;hashes[p]=t['sha256']
    aux={}
    for e in m['auxiliary_evidence']:
        p=(w/e['path']).resolve()
        require(p.is_relative_to(w) and sha(p)==e['sha256'],'Evidence drift '+e['path'])
        hashes[p]=e['sha256'];aux[p.name]=p
    evidence={k:rows(aux[name]) for k,name in dict(monthly='final_financials_workspace_monthly_financial_statements.csv',
            annual='final_financials_workspace_annual_financial_statements.csv',
            trial='monthly_gl_workspace_trial_balance.csv',
            controls='final_financials_workspace_monthly_fx_control_validation.csv',
            budget='budget_workspace_budget_grain_variance.csv').items()}
    require(len(evidence['monthly'])==60 and len(evidence['annual'])==5 and len(evidence['trial'])==69 and len(evidence['controls'])==1080 and len(evidence['budget'])==22320,'Evidence row coverage mismatch')
    out=reports/'phase09l9e_learning_database_reconciliation.json'
    require(not out.exists(),'Reconciliation report already exists; review it before any repeat')
    env=os.environ.copy();env['PGCLIENTENCODING']='UTF8';env.pop('PGPASSWORD',None)
    cmd=[args.psql,'-X','-w','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',args.host,'-p',args.port,'-U',args.user,'-d',TARGET]
    def query(sql):
        proc=subprocess.run(cmd+['-c',sql],env=env,stdout=subprocess.PIPE,encoding='utf-8')
        require(proc.returncode==0,'PostgreSQL reconciliation query failed; no database writes requested')
        return json.loads(proc.stdout,parse_float=D)
    def module(filename):
        spec=importlib.util.spec_from_file_location(filename,root/'scripts/data_generation'/filename)
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
    catalog=module('81_validate_fx_live_schema.py');loader=module('136_load_final_learning_database.py')
    errors,counts=catalog.compare(dict(schema,database=TARGET),query(catalog.SQL))
    residual=[e for e in errors if not loader.classify_equivalent_catalog_difference(e)]
    require(not residual,'Live catalog drift '+json.dumps(residual[:10]))
    print('Stage 137: approved evidence and live schema verified.',flush=True)
    print('Reading financial data in a consistent read-only PostgreSQL transaction...',flush=True)
    actual=query(make_sql(tables))
    print('Reconciling trial balance, 60 monthly and five annual statements, bank controls, inventory, capital and all budget grains...',flush=True)
    details=reconcile(actual,m,evidence,f,bank,review,paths)
    require(all(sha(p)==h for p,h in hashes.items()),'Input evidence drift during reconciliation')
    differences=details.pop('differences')
    result=dict(validation_pass=not differences,profile='learning',database=TARGET,
                canonical_manifest_sha256=hashes[mp],load_report_sha256=hashes[lp],
                structural_validation_sha256=hashes[vp],business_approval_sha256=hashes[bp],
                financial_validation_sha256=hashes[fp],schema_sha256=hashes[sp],
                table_count=len(tables),total_rows=sum(actual['row_counts'].values()),core_row_counts=actual['row_counts'],
                catalog_checks=counts,unresolved_catalog_differences=0,difference_count=len(differences),differences=differences,
                database_loaded=True,budget_status='DRAFT',reconciliation_complete=not differences,
                certified=False,learning_generation_ready=False,load_ready=False,
                scope='Read-only financial aggregate and control reconciliation against hashed approved evidence. Stage 136 already performed exact typed source comparisons. Monthly party controls checked in aggregate by GL control account, not a second document-level FX carrying replay. No budget approval or database mutations.',
                **details)
    with out.open('x',encoding='utf-8') as file:
        json.dump(result,file,indent=2,default=str);file.write('\n')
    console=dict(result);console['differences']=differences[:20];console.pop('core_row_counts')
    print(json.dumps(console,indent=2,default=str));print('Report:',out)
    require(not differences,'Financial differences detected; review reconciliation report')


if __name__=='__main__':
    try:
        main()
    except (RuntimeError,OSError,ValueError,KeyError,ArithmeticError,csv.Error) as e:
        raise SystemExit('BLOCKED: '+str(e))
