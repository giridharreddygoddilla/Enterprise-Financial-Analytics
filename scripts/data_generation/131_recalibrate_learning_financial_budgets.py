"""Phase 09L8A: regenerate draft learning budget amounts from final FX GL.

Preserve all existing budget version IDs, grains, account coverage and the
original Stage 28 time-aware planning policy. Validate the old budget against
its original ledger before rebuilding it with the final monthly FX ledger.
Actual-to-date sections use only the permitted information cutoff; future
budget periods use prior-year amounts or seed plans and the permitted YTD
average. FX is outside the original budget account scope and shown separately.
No approval, posting, database, canonical or source changes.
"""
import argparse
import csv
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULL=r'\N'
NULLS=(None,'',NULL)
CODES='4100 4200 4400 5100 5300 6100 6200 6300 6400 6500 6600 6800 7200'.split()
OPEX=set(CODES[5:11])
CREDIT_SIGN={'4100','4200','5300'}
SEASONAL={'4100','4200','4400','5100','5300'}
SEEDS=dict(zip(CODES,map(D,('3000','3000','20','3500','80','320','270','290','320','300','300','2400','180'))))
METRICS=('net_revenue','cost_of_sales','gross_profit','operating_expenses','ebitda',
         'depreciation','ebit','interest_expense','profit_before_fx')

def module(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def require(ok,message):
    if not ok:
        raise ValueError(message)


def q(v):
    return D(v).quantize(D('.01'),rounding=ROUND_HALF_UP)


def index(rows,key):
    keyfun=key if callable(key) else lambda r:r[key]
    result={keyfun(r):r for r in rows}
    require(len(result)==len(rows),'Duplicate key')
    return result


def signed(r,suffix=''):
    return D(r['debit_amount'+suffix])-D(r['credit_amount'+suffix])


def null(v):return None if v in NULLS else v


def yes(v):return str(v).lower() in ('true','1')


def budget_actuals(age,header_path,line_path,account_ids,periods,branch_ids,dept_branch):
    """Aggregate budget-account natural-sign actuals at the approved grain."""
    headers={}
    for h in age.rows(header_path):
        jid=h['journal_entry_id'];pid=h['fiscal_period_id'];p=periods[pid];day=h['entry_date']
        require(jid not in headers and p['start_date']<=day<=p['end_date'] and h['journal_status']=='DRAFT',
            'Unexpected budget actual journal header '+jid)
        headers[jid]=(int(p['fiscal_year']),int(p['period_number']))
    actual=Counter();count=0;selected=0;fx_income=Counter()
    for x in age.rows(line_path):
        count+=1;code=account_ids[x['account_id']];year,month=headers[x['journal_entry_id']]
        if code not in CODES and code not in ('7300','7400'):continue
        dr=D(x['debit_amount_gbp']);cr=D(x['credit_amount_gbp']);value=dr-cr
        require(dr>=0 and cr>=0 and dr==q(dr) and cr==q(cr),'Invalid actual GBP value')
        if code in ('7300','7400'):
            fx_income[year,month]-=value;continue
        bid=x['branch_id'];did=null(x.get('department_id')) if code in OPEX else None
        require(bid in branch_ids and (did is None or dept_branch.get(did)==bid),'Invalid budget actual branch/department')
        actual[year,month,code,bid,did]+= -value if code in CREDIT_SIGN else value
        selected+=1
    return actual,fx_income,dict(journal_count=len(headers),journal_line_count=count,budget_account_lines=selected)


def amount_for(actual,year,month,code,bid,did,first_year,scale,weights,counts,version_number):
    """Original deterministic planning rule; no later-than-cutoff current-year input."""
    prior=sum((actual[year-1,n,code,bid,did] for n in range(1,13)),ZERO)
    cut={1:0,2:6,3:9}[version_number]
    annual=SEEDS[code]*scale/D(counts[code]) if year==first_year else prior*D('1.08' if code in ('4100','4200') else '1.03')
    value=annual*weights[month-1]/sum(weights,ZERO) if code in SEASONAL else annual/12
    method='SEED_PLAN' if year==first_year else 'PRIOR_YEAR'
    if cut:
        if month<=cut:
            value=actual[year,month,code,bid,did];method='ACTUAL_TO_DATE'
        else:
            ytd=sum((actual[year,n,code,bid,did] for n in range(1,cut+1)),ZERO)
            value=(value+ytd/D(cut))/2;method='BLENDED_RUN_RATE'
    return q(value),method


def pnls(a):
    """Management budget sign convention; exclude nonbudgeted FX explicitly."""
    revenue=a['4100']+a['4200']-a['4400']
    cost=a['5100']-a['5300'];gp=revenue-cost;opex=sum((a[k] for k in OPEX),ZERO)
    ebitda=gp-opex;dep=a['6800'];ebit=ebitda-dep;interest=a['7200']
    return dict(net_revenue=revenue,cost_of_sales=cost,gross_profit=gp,operating_expenses=opex,
        ebitda=ebitda,depreciation=dep,ebit=ebit,interest_expense=interest,profit_before_fx=ebit-interest)


def variance_row(meta,budget,actual,fx):
    bp=pnls(budget);ap=pnls(actual)
    out=dict(meta)
    costmetrics={'cost_of_sales','operating_expenses','depreciation','interest_expense'}
    for metric in METRICS:
        out['budget_'+metric+'_gbp']=bp[metric]
        out['actual_'+metric+'_gbp']=ap[metric]
        out['favourable_'+metric+'_variance_gbp']=(bp[metric]-ap[metric] if metric in costmetrics else ap[metric]-bp[metric])
    out.update(actual_net_fx_gain_gbp=fx,actual_profit_before_tax_gbp=ap['profit_before_fx']+fx)
    return out


def write_csv(path,rows):
    require(bool(rows),'Empty budget evidence '+str(path))
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')
    audit=module(scripts/'127_validate_learning_fx_financial_statements.py','stage127')
    planner=module(scripts/'128_plan_learning_monthly_fx_revaluation.py','stage128')

    reports=root/'reports'
    names=('phase09l6z_learning_ageing_financial_integration.json','phase09l7a_learning_fx_pricing_plan.json',
        'phase09l7b_learning_fx_subledger_cashflow_plan.json','phase09l7c_learning_fx_commercial_subledger_integration.json',
        'phase09l7d_learning_fx_bank_integration.json','phase09l7e_learning_fx_inventory_procurement.json',
        'phase09l7f_learning_fx_gains_losses.json','phase09l7g_learning_fx_general_ledger.json')
    bp,pp,sp,cp,kp,ip,vp,gp=(reports/n for n in names)
    hashes={f:age.sha(f) for f in (bp,pp,sp,cp,kp,ip,vp,gp)}
    b,p,s,c,bank,i,v,gl=(age.load(f) for f in (bp,pp,sp,cp,kp,ip,vp,gp))
    require(all(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256'] and not r['database_loaded']
        for r in (b,p,s,c,bank,i,v,gl))
        and all(r['baseline_unchanged'] for r in (p,s,c,bank,i,v,gl))
        and bank['bank_cash_replay_pass'] and bank['opening_funding_reconciled'] and bank['bank_funding_final']
        and v['bank_carrying_values_complete'] and v['terminal_valuation_complete']
        and gl['general_ledger_reconstruction_complete'] and gl['balanced_draft_journals_pass']
        and gl['bank_functional_carrying_reconciliation_pass'] and gl['subledger_control_pass']
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]==c['pricing_plan_sha256']
        and c['subledger_plan_sha256']==hashes[sp]==bank['subledger_plan_sha256']==v['subledger_plan_sha256']
        and bank['commercial_integration_sha256']==hashes[cp]==i['commercial_integration_sha256']==v['commercial_integration_sha256']==gl['commercial_integration_sha256']
        and i['bank_integration_sha256']==hashes[kp]==v['bank_integration_sha256']==gl['bank_integration_sha256']
        and v['inventory_procurement_sha256']==hashes[ip]==gl['inventory_procurement_sha256']
        and gl['fx_valuation_sha256']==hashes[vp] and gl['valuation_workspace']==v['plan_path']
        and gl['commercial_workspace']==v['commercial_workspace']==i['commercial_workspace']==bank['commercial_workspace']==c['plan_path']
        and gl['bank_workspace']==v['bank_workspace']==i['bank_workspace']==bank['plan_path']
        and gl['inventory_workspace']==v['inventory_workspace']==i['plan_path']
        and bank['subledger_plan_path']==c['subledger_plan_path']==s['plan_path']
        and c['pricing_plan_path']==p['plan_path']==s['pricing_plan_path'],'FX dependency chain failed')
    cal=(root/'data/calibration/learning').resolve();w=(root/b['workspace']).resolve()
    require(w.parent==cal and w.name.startswith('ageing_financial_learning_'),'Unsafe baseline path')
    def gate(r,prefix,count):
        path=(root/r['plan_path']).resolve()
        require(path.parent==cal and path.name.startswith(prefix) and r==age.load(path/'manifest.json')
            and len(r['sha256'])==count,'Incorrect candidate manifest')
        hashes[path/'manifest.json']=age.sha(path/'manifest.json')
        for name,h in r['sha256'].items():
            f=(path/name).resolve()
            require(f.parent==path and age.sha(f)==h,'Candidate checksum mismatch '+name)
            hashes[f]=h
        return path
    rp=reports/'phase09l7h_learning_fx_bank_reconciliation.json'
    r=age.load(rp);hashes[rp]=age.sha(rp)
    require(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and r['configuration_sha256']==b['configuration_sha256']
        and r['general_ledger_sha256']==hashes[gp] and r['fx_valuation_sha256']==hashes[vp]
        and r['bank_integration_sha256']==hashes[kp] and r['commercial_integration_sha256']==hashes[cp]
        and r['gl_workspace']==gl['plan_path'] and r['valuation_workspace']==v['plan_path']
        and r['commercial_workspace']==c['plan_path'] and r['bank_workspace']==bank['plan_path']
        and r['baseline_unchanged'] and r['native_monthly_reconciliation_pass']
        and r['functional_trial_balance_unchanged'] and r['native_bank_lines_complete']
        and r['spot_cash_arithmetic_pass'] and r['bank_reconciliation_candidate_complete']
        and not r['database_loaded'] and not r['interim_revaluation_complete'],
        'Stage 126 dependency chain failed')
    rd=gate(r,'fx_learning_reconciliation_',3)
    fp=reports/'phase09l7i_learning_fx_financial_statements.json'
    fs=age.load(fp);hashes[fp]=age.sha(fp)
    require(fs['validation_pass'] and fs['profile']=='learning' and fs['workspace']==b['workspace']
        and fs['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and fs['configuration_sha256']==b['configuration_sha256']
        and fs['commercial_integration_sha256']==hashes[cp] and fs['bank_integration_sha256']==hashes[kp]
        and fs['fx_valuation_sha256']==hashes[vp] and fs['general_ledger_sha256']==hashes[gp]
        and fs['bank_reconciliation_sha256']==hashes[rp]
        and fs['commercial_workspace']==c['plan_path'] and fs['bank_workspace']==bank['plan_path']
        and fs['valuation_workspace']==v['plan_path'] and fs['gl_workspace']==gl['plan_path']
        and fs['reconciliation_workspace']==r['plan_path']
        and fs['financial_statement_validation_pass'] and fs['terminal_party_control_pass']
        and fs['monthly_spot_cash_bridge_pass'] and fs['baseline_unchanged']
        and fs['fx_financial_statements_validated'] and not fs['interim_revaluation_complete']
        and not fs['database_loaded'],'Stage 127 dependency chain failed')
    fd=gate(fs,'fx_learning_statements_',4)
    jp=reports/'phase09l7j_learning_monthly_fx_revaluation_plan.json'
    j=age.load(jp);hashes[jp]=age.sha(jp)
    require(j['validation_pass'] and j['profile']=='learning' and j['workspace']==b['workspace']
        and j['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and j['configuration_sha256']==b['configuration_sha256']
        and j['commercial_integration_sha256']==hashes[cp] and j['bank_integration_sha256']==hashes[kp]
        and j['fx_valuation_sha256']==hashes[vp] and j['general_ledger_sha256']==hashes[gp]
        and j['bank_reconciliation_sha256']==hashes[rp] and j['financial_statements_sha256']==hashes[fp]
        and j['commercial_workspace']==c['plan_path'] and j['bank_workspace']==bank['plan_path']
        and j['valuation_workspace']==v['plan_path'] and j['gl_workspace']==gl['plan_path']
        and j['reconciliation_workspace']==r['plan_path'] and j['statements_workspace']==fs['plan_path']
        and j['monthly_historical_control_pass'] and j['monthly_bank_control_pass']
        and j['terminal_position_reproduction_pass'] and j['monthly_remeasured_balance_sheet_pass']
        and j['monthly_remeasured_cash_flow_bridge_pass'] and j['terminal_financial_totals_preserved']
        and j['interim_revaluation_plan_complete'] and not j['interim_revaluation_complete']
        and j['baseline_unchanged'] and not j['database_loaded'],'Stage 128 dependency chain failed')
    jd=gate(j,'fx_learning_monthly_revaluation_',4)
    lp_report=reports/'phase09l7k_learning_monthly_fx_journal_integration.json'
    lg=age.load(lp_report);hashes[lp_report]=age.sha(lp_report)
    require(lg['validation_pass'] and lg['profile']=='learning' and lg['workspace']==b['workspace']
        and lg['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and lg['configuration_sha256']==b['configuration_sha256']
        and lg['commercial_integration_sha256']==hashes[cp] and lg['bank_integration_sha256']==hashes[kp]
        and lg['fx_valuation_sha256']==hashes[vp] and lg['general_ledger_sha256']==hashes[gp]
        and lg['bank_reconciliation_sha256']==hashes[rp] and lg['financial_statements_sha256']==hashes[fp]
        and lg['monthly_revaluation_plan_sha256']==hashes[jp]
        and lg['commercial_workspace']==c['plan_path'] and lg['bank_workspace']==bank['plan_path']
        and lg['valuation_workspace']==v['plan_path'] and lg['gl_workspace']==gl['plan_path']
        and lg['reconciliation_workspace']==r['plan_path'] and lg['statements_workspace']==fs['plan_path']
        and lg['monthly_revaluation_workspace']==j['plan_path']
        and lg['original_header_bytes_preserved'] and lg['original_line_bytes_preserved']
        and lg['all_new_journals_balanced'] and lg['reversal_pair_reconciliation_pass']
        and lg['native_bank_matches_unchanged'] and lg['monthly_integrated_control_pass']
        and lg['monthly_integrated_balance_sheet_pass'] and lg['monthly_integrated_cash_flow_pass']
        and lg['terminal_financial_totals_preserved'] and lg['interim_revaluation_journals_integrated']
        and lg['baseline_unchanged'] and not lg['database_loaded'] and not lg['interim_revaluation_complete'],
        'Stage 129 dependency chain failed')
    ld=gate(lg,'fx_learning_monthly_gl_',5)
    finalp=reports/'phase09l7l_learning_final_fx_financial_validation.json'
    final=age.load(finalp);hashes[finalp]=age.sha(finalp)
    require(final['validation_pass'] and final['profile']=='learning' and final['workspace']==b['workspace']
        and final['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and final['configuration_sha256']==b['configuration_sha256']
        and final['commercial_integration_sha256']==hashes[cp] and final['bank_integration_sha256']==hashes[kp]
        and final['fx_valuation_sha256']==hashes[vp] and final['general_ledger_sha256']==hashes[gp]
        and final['bank_reconciliation_sha256']==hashes[rp] and final['financial_statements_sha256']==hashes[fp]
        and final['monthly_revaluation_plan_sha256']==hashes[jp] and final['monthly_fx_journal_integration_sha256']==hashes[lp_report]
        and final['monthly_revaluation_workspace']==j['plan_path'] and final['monthly_gl_workspace']==lg['plan_path']
        and final['commercial_workspace']==c['plan_path'] and final['bank_workspace']==bank['plan_path']
        and final['valuation_workspace']==v['plan_path'] and final['gl_workspace']==gl['plan_path']
        and final['reconciliation_workspace']==r['plan_path'] and final['statements_workspace']==fs['plan_path']
        and final['trial_balance_pass'] and final['native_bank_reconciliation_pass'] and final['monthly_party_control_pass']
        and final['monthly_financial_statements_pass'] and final['annual_financial_statements_pass']
        and final['monthly_direct_cash_flow_pass'] and final['full_period_financial_totals_preserved']
        and final['fx_financial_statements_validated'] and final['interim_revaluation_complete']
        and final['fx_integration_complete'] and final['baseline_unchanged'] and not final['database_loaded'],
        'Stage 130 dependency chain failed')
    finald=gate(final,'fx_learning_final_financials_',5)
    gate(p,'fx_learning_pricing_',8);gate(s,'fx_learning_subledger_',4)
    cd=gate(c,'fx_learning_commercial_',22);bd=gate(bank,'fx_learning_bank_',3)
    gate(i,'fx_learning_inventory_',5);vd=gate(v,'fx_learning_valuation_',6);gd=gate(gl,'fx_learning_gl_',3)
    base=w/'data/generated/learning';mp=base/'canonical_dataset_manifest.json';cfgp=w/'config/learning.json'
    hashes.update({mp:age.sha(mp),cfgp:age.sha(cfgp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
        all(r['configuration_sha256']==hashes[cfgp] for r in (b,p,c,bank,i,v,gl)),'Baseline manifest/configuration changed')
    m,cfg=age.load(mp),age.load(cfgp)
    require(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and
        m['table_count']==len(m['tables'])==53 and m['total_rows']==b['total_rows'],'Baseline manifest coverage')
    paths={};counts={}
    for t in m['tables']:
        f=(w/t['path']).resolve()
        require(f.is_relative_to(base) and t['table'] not in paths and age.sha(f)==t['sha256'],'Baseline CSV changed '+t['table'])
        paths[t['table']]=f;counts[t['table']]=t['rows'];hashes[f]=t['sha256']
    require(sum(counts.values())==m['total_rows'],'Baseline row total mismatch')
    for folder,digest in m['upstream_manifest_sha256'].items():
        f=(base/folder/'manifest.json').resolve()
        require(f.is_relative_to(base) and age.sha(f)==digest,'Upstream manifest changed')
        hashes[f]=digest
    schema_path=w/'data/data_dictionary/schema_contract.json'
    require(age.sha(schema_path)==m['schema_sha256'],'Baseline schema contract changed')
    hashes[schema_path]=m['schema_sha256']
    schema={t['table_name']:t for t in age.load(schema_path)['tables']}
    require(set(schema)==set(paths),'Schema table coverage mismatch')
    def old_table(n):
        data=list(age.rows(paths[n]))
        require(len(data)==counts[n],'Baseline row count mismatch '+n)
        return data
    def candidate(path,report,n):
        data=list(age.rows(path/(n+'.csv')))
        require(len(data)==report['row_counts'][n],'Candidate row count mismatch '+n)
        return data
    original_accounts=index(old_table('accounts'),'account_id')
    accounts=index(candidate(cd,c,'accounts'),'account_id')
    code_by_id={k:x['account_code'] for k,x in accounts.items()}
    old_code_by_id={k:x['account_code'] for k,x in original_accounts.items()}
    ac=index(list(accounts.values()),'account_code')
    require(set(CODES)<=set(ac) and all(yes(ac[x]['is_active']) and yes(ac[x]['is_postable']) for x in CODES)
        and all(code_by_id[k]==v_ for k,v_ in old_code_by_id.items()),'Budget account coverage differs')
    branches=index(old_table('branches'),'branch_id')
    departments=index(old_table('departments'),'department_id')
    dept_branch={k:x['branch_id'] for k,x in departments.items()}
    employees=index(old_table('employees'),'employee_id')
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    pi=index(periods,'fiscal_period_id')
    years=sorted({int(x['fiscal_year']) for x in periods})
    month_period={(int(p['fiscal_year']),int(p['period_number'])):p for p in periods}
    require(len(periods)==len(month_period)==60 and len(years)==5 and
        all(set(n for y,n in month_period if y==year)==set(range(1,13)) for year in years)
        and all(int(x['start_date'][:4])==int(x['fiscal_year']) and int(x['start_date'][5:7])==int(x['period_number']) for x in periods)
        and periods[0]['start_date']==cfg['start_date'] and periods[-1]['end_date']==cfg['end_date'],'Monthly fiscal period coverage differs')
    grains=set()
    for bid in branches:
        deps=[k for k,br in dept_branch.items() if br==bid]
        require(bool(deps),'Missing branch departments')
        for code in CODES:
            grains.update((code,bid,did) for did in (deps+[None] if code in OPEX else [None]))
    grain_counts=Counter(k[0] for k in grains)
    scale=D(cfg['targets']['sales_orders'])/D(1000)
    weights=[D(str(x)) for x in cfg['assumptions']['monthly_seasonality_weights']]
    require(scale>0 and len(weights)==12 and all(x>0 for x in weights),'Invalid budget scale or seasonality weights')
    versions=old_table('budget_versions');versionmap=index(versions,'budget_version_id')
    vkey=index(versions,lambda x:(int(x['fiscal_year']),int(x['version_number'])))
    require(len(versions)==len(years)*3==15 and set(vkey)=={(year,n) for year in years for n in (1,2,3)},'Budget version coverage differs')
    info={}
    for year in years:
        for n,kind in enumerate(('ORIGINAL','REVISED','FORECAST'),1):
            x=vkey[year,n];vid=x['budget_version_id'];cut={1:0,2:6,3:9}[n]
            cutoff=f'{year-1}-12-31' if n==1 else f'{year}-06-30' if n==2 else f'{year}-09-30'
            require(x['budget_status']=='DRAFT' and x['budget_type']==('FORECAST' if n==3 else 'BUDGET')
                and x['scenario_type']=='BASE' and x['currency_code']=='GBP' and yes(x['is_baseline'])==(n==1)
                and x['budget_version_code']==f'{year}-{kind}' and
                null(x.get('parent_budget_version_id'))==(None if n==1 else vkey[year,n-1]['budget_version_id'])
                and null(x.get('forecast_as_of_date'))==(cutoff if n==3 else None)
                and cutoff in x['description'] and x['prepared_by_employee_id'] in employees,'Draft budget version metadata differs '+vid)
            info[vid]=(year,n,kind,cut,cutoff)
    print('Reproducing original GBP budget actuals...',flush=True)
    old_actual,_,oldstats=budget_actuals(age,paths['journal_entries'],paths['journal_entry_lines'],old_code_by_id,pi,set(branches),dept_branch)
    require(oldstats['journal_count']==counts['journal_entries'] and oldstats['journal_line_count']==counts['journal_entry_lines'],
        'GBP actual source row count differs')
    print('Aggregating the validated final FX ledger at budget grain...',flush=True)
    actual,actual_fx,stats=budget_actuals(age,ld/'journal_entries.csv',ld/'journal_entry_lines.csv',code_by_id,pi,set(branches),dept_branch)
    require(stats['journal_count']==final['journal_count'] and stats['journal_line_count']==final['journal_line_count'],
        'Final budget actual source row count differs')
    require(all((k[2],k[3],k[4]) in grains for k in set(old_actual)|set(actual)),'Budget actual grain not mapped')
    # Reconcile budget-account P&L to the complete independent monthly financial result.
    bymonth_actual=defaultdict(Counter)
    for (year,month,code,bid,did),value in actual.items():bymonth_actual[year,month][code]+=value
    statements=index(candidate(finald,final,'monthly_financial_statements'),'fiscal_period_id')
    require(set(statements)==set(pi),'Validated financial month coverage differs')
    for (year,month),pp in month_period.items():
        statement=statements[pp['fiscal_period_id']];pnl=pnls(bymonth_actual[year,month]);fx_=actual_fx[year,month]
        require(all(pnl[k]==D(statement[k]) for k in METRICS if k!='profit_before_fx')
            and fx_==D(statement['net_fx_gain']) and pnl['profit_before_fx']+fx_==D(statement['profit_before_tax']),
            'Budget-grain actuals do not reproduce monthly P&L '+pp['fiscal_period_id'])
    rows=old_table('budgets');index(rows,'budget_id')
    expected_grains={(vid,pp['fiscal_period_id'],code,bid,did) for vid,(year,n,kind,cut,cutoff) in info.items()
        for pp in periods if int(pp['fiscal_year'])==year for code,bid,did in grains}
    require(len(rows)==len(expected_grains),'Baseline budget grain count differs')
    candidate_rows=[];variance=[];seen=set();methods=Counter();changed=Counter();actual_to_date=0;future=0
    aggregate_budget=defaultdict(Counter);aggregate_actual=defaultdict(Counter);aggregate_old=defaultdict(Counter)
    by_version=defaultdict(Counter);changed_actual_grains=sum(old_actual[k]!=actual[k] for k in set(old_actual)|set(actual))
    first_year=years[0]
    print('Rebuilding and independently checking all',len(rows),'time-aware budget rows...',flush=True)
    for row in rows:
        vid=row['budget_version_id'];pid=row['fiscal_period_id'];year,n,kind,cut,cutoff=info[vid];pp=pi[pid];month=int(pp['period_number'])
        code=old_code_by_id[row['account_id']];bid=row['branch_id'];did=null(row.get('department_id'))
        grain=(vid,pid,code,bid,did)
        require(grain not in seen and grain in expected_grains and year==int(pp['fiscal_year']) and
            row['created_by_employee_id'] in employees and cutoff in row['assumption_notes'],'Baseline budget grain or cutoff differs')
        seen.add(grain)
        prior,oldmethod=amount_for(old_actual,year,month,code,bid,did,first_year,scale,weights,grain_counts,n)
        require(D(row['budget_amount_gbp'])==prior and row['planning_method']==oldmethod,
            'Original budget cannot be reproduced from its GBP GL: '+row['budget_id'])
        amount,method=amount_for(actual,year,month,code,bid,did,first_year,scale,weights,grain_counts,n)
        require(method==oldmethod,'Planning method changed unexpectedly')
        value=actual[year,month,code,bid,did]
        if method=='ACTUAL_TO_DATE':
            require(n in (2,3) and month<=cut and amount==value,'Actual-to-date contains later or incorrect actual')
            actual_to_date+=1
        else:
            require((n==1 or month>cut) and method in ('SEED_PLAN','PRIOR_YEAR','BLENDED_RUN_RATE'),'Invalid future plan method')
            # Test cutoff invariance directly: replacing every current-year later period with arbitrary
            # values cannot change this budget. Earlier years and allowed actual-to-date values are untouched.
            masked=Counter()
            for yy in (year-1,year):
                for mm in range(1,13):
                    k=(yy,mm,code,bid,did)
                    masked[k]=actual[k] if yy<year or mm<=cut else D('987654321.99')
            again,againmethod=amount_for(masked,year,month,code,bid,did,first_year,scale,weights,grain_counts,n)
            require(again==amount and againmethod==method,'Future actual leakage detected '+row['budget_id'])
            future+=1
        new=row.copy();new['budget_amount_gbp']=str(amount)
        require(all(new[k]==row[k] for k in row if k!='budget_amount_gbp'),'Budget dimensions changed')
        candidate_rows.append(new);methods[method]+=1
        change=amount-prior
        if change:changed[kind]+=1
        fav=value-amount if code in CREDIT_SIGN else amount-value
        variance.append(dict(budget_id=row['budget_id'],budget_version_id=vid,budget_version_code=versionmap[vid]['budget_version_code'],
            fiscal_year=year,fiscal_period_id=pid,period_number=month,information_cutoff=cutoff,planning_method=method,
            account_code=code,branch_id=bid,department_id=did if did is not None else NULL,
            previous_budget_amount_gbp=prior,recalibrated_budget_amount_gbp=amount,
            budget_change_gbp=change,actual_amount_gbp=value,favourable_variance_gbp=fav,
            actual_to_date='true' if method=='ACTUAL_TO_DATE' else 'false'))
        aggregate_budget[vid,pid][code]+=amount;aggregate_actual[vid,pid][code]+=value;aggregate_old[vid,pid][code]+=prior
        by_version[vid]['rows']+=1
        by_version[vid]['changed_rows']+=bool(change)
        by_version[vid]['actual_to_date_rows']+=method=='ACTUAL_TO_DATE'
        by_version[vid]['forecast_plan_rows']+=method!='ACTUAL_TO_DATE'
    require(seen==expected_grains and actual_to_date+future==len(rows),'Budget grain/time rule coverage incomplete')
    monthly=[];annual=[];summaries=[]
    for vid,(year,n,kind,cut,cutoff) in sorted(info.items(),key=lambda x:(x[1][0],x[1][1])):
        ab=Counter();aa=Counter();ao=Counter();afx=ZERO
        for month in range(1,13):
            pp=month_period[year,month];pid=pp['fiscal_period_id'];bvals=aggregate_budget[vid,pid];avals=aggregate_actual[vid,pid]
            require(all(avals[k]==bymonth_actual[year,month][k] for k in CODES),'Monthly budget-grain actual duplication/missing row')
            if month<=cut:require(all(bvals[k]==avals[k] for k in CODES),'Actual-to-date period variance nonzero')
            fx_=actual_fx[year,month];ab.update(bvals);aa.update(avals);ao.update(aggregate_old[vid,pid]);afx+=fx_
            monthly.append(variance_row(dict(budget_version_id=vid,budget_version_code=versionmap[vid]['budget_version_code'],
                fiscal_year=year,period_number=month,fiscal_period_id=pid,period_start=pp['start_date'],period_end=pp['end_date'],
                information_cutoff=cutoff,period_basis='ACTUAL_TO_DATE' if month<=cut else 'PLAN'),bvals,avals,fx_))
        result=variance_row(dict(budget_version_id=vid,budget_version_code=versionmap[vid]['budget_version_code'],
            fiscal_year=year,version_kind=kind,information_cutoff=cutoff,actual_to_date_months=cut,planned_months=12-cut),ab,aa,afx)
        annual.append(result)
        summaries.append(dict(budget_version_id=vid,budget_version_code=versionmap[vid]['budget_version_code'],
            fiscal_year=year,version_kind=kind,information_cutoff=cutoff,
            **dict(by_version[vid]),old_budget_net_revenue_gbp=pnls(ao)['net_revenue'],
            new_budget_net_revenue_gbp=result['budget_net_revenue_gbp'],
            old_budget_profit_before_fx_gbp=pnls(ao)['profit_before_fx'],
            new_budget_profit_before_fx_gbp=result['budget_profit_before_fx_gbp'],
            actual_net_revenue_gbp=result['actual_net_revenue_gbp'],
            actual_profit_before_fx_gbp=result['actual_profit_before_fx_gbp'],
            actual_profit_before_tax_gbp=result['actual_profit_before_tax_gbp']))
    require(len(monthly)==len(versions)*12 and len(annual)==len(versions),'Budget variance coverage incomplete')
    # Actual full-period financials are duplicated across versions by design; reconcile only originals once per fiscal year.
    originals=[x for x in annual if x['version_kind']=='ORIGINAL']
    certificate=final['financial_statements_gbp']
    require(sum((x['actual_net_revenue_gbp'] for x in originals),ZERO)==D(certificate['net_revenue']) and
        sum((x['actual_profit_before_tax_gbp'] for x in originals),ZERO)==D(certificate['profit_before_tax'])
        and sum((x['actual_net_fx_gain_gbp'] for x in originals),ZERO)==D(certificate['net_fx_gain']),
        'Budget actual financial totals differ')
    # Preserve the exact version and budget grain CSV columns and DRAFT status.
    for tbl,data in (('budget_versions',versions),('budgets',candidate_rows)):
        cols={x['name']:x for x in schema[tbl]['columns']}
        fields=list(data[0])
        require(len(fields)==len(set(fields)) and all(k in cols and cols[k]['insertable'] for k in fields)
            and all(x['name'] in fields or x['nullable'] or x['default_expression'] or x['identity'] or not x['insertable']
                for x in cols.values()),'Budget schema fields incomplete '+tbl)
    out=Path(tempfile.mkdtemp(prefix='learning_budget_recalibration_',dir=cal))
    outputs={'budget_versions.csv':versions,'budgets.csv':candidate_rows,'budget_grain_variance.csv':variance,
        'monthly_budget_actual_variance.csv':monthly,'annual_budget_actual_variance.csv':annual}
    for name,data in outputs.items():
        write_csv(out/name,data);check=list(age.rows(out/name))
        require(len(check)==len(data) and all(all(x[k]==str(val) for k,val in y.items()) for x,y in zip(check,data)),
            'Budget CSV readback differs '+name)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        fx_valuation_sha256=hashes[vp],general_ledger_sha256=hashes[gp],bank_reconciliation_sha256=hashes[rp],
        financial_statements_sha256=hashes[fp],monthly_revaluation_plan_sha256=hashes[jp],monthly_fx_journal_integration_sha256=hashes[lp_report],
        final_fx_financial_validation_sha256=hashes[finalp],monthly_gl_workspace=lg['plan_path'],
        final_financials_workspace=final['plan_path'],commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],
        reconciliation_workspace=r['plan_path'],plan_path=str(out.relative_to(root)),table_count=2,evidence_file_count=3,
        row_counts={Path(n).stem:len(x) for n,x in outputs.items()},budget_version_count=len(versions),
        budget_row_count=len(candidate_rows),budget_accounts=len(CODES),budget_grains_per_period=len(grains),
        years_checked=len(years),months_checked=len(periods),budget_version_months_checked=len(monthly),
        original_budget_actual_source=oldstats,final_budget_actual_source=stats,changed_actual_grains=changed_actual_grains,
        changed_budget_rows=sum(changed.values()),changed_budget_rows_by_version_kind=dict(changed),
        planning_method_counts=dict(methods),actual_to_date_rows_checked=actual_to_date,
        future_plan_rows_cutoff_invariance_checked=future,all_original_budget_rows_reproduced=True,
        budget_version_ids_preserved=True,budget_grain_and_ids_preserved=True,actual_to_date_pass=True,
        no_future_actual_leakage_pass=True,monthly_budget_actual_financial_reconciliation_pass=True,
        annual_budget_actual_financial_reconciliation_pass=True,
        actual_profit_before_tax_gbp=D(certificate['profit_before_tax']),actual_net_fx_gain_gbp=D(certificate['net_fx_gain']),
        actual_net_revenue_gbp=D(certificate['net_revenue']),budget_version_summary=summaries,
        budget_policy='Original Stage 28 policy retained: first-year scaled seeds, 8% prior-year gross revenue growth, 3% other prior-year amounts, seasonal commercial accounts and flat other accounts; revised June and forecast September cutoffs; future values blend plan with permitted YTD average.',
        budget_sign='Positive revenue, costs, returns and favourable purchase variance; negative account amounts allowed. Favourable expense variance is budget minus actual; revenue and favourable purchase variance use actual minus budget.',
        fx_budget_policy='Original 13 P&L budget account scope preserved; FX gains/losses are not budgeted and are shown separately to bridge planned profit before FX to actual PBT. No invented FX forecast.',
        budget_recalibration_complete=True,budget_status='DRAFT',budget_approved=False,fx_integration_complete=True,
        interim_revaluation_complete=True,monetary_advance_policy=final['monetary_advance_policy'],
        cash_flow_policy=final['cash_flow_policy'],ageing_realism_approved=False,capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,baseline_unchanged=True,
        sha256={n:age.sha(out/n) for n in outputs},
        scope='Isolated DRAFT budget recalibration from certified final FX ledger; original budget IDs, grain, version structure, methods and information cutoffs reproduced; variance evidence including nonbudgeted FX. Formal budget realism review and approvals, canonical assembly, and PostgreSQL certification pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l8a_learning_budget_recalibration.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name);f.write(payload)
    try:os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    # Keep terminal output focused, but retain every year/version summary in the report.
    console={k:x for k,x in result.items() if k!='budget_version_summary'}
    console['budget_version_summary_rows']=len(summaries)
    print(json.dumps(console,indent=2,default=str));print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
