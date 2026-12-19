"""Phase 09L8B/C: review and explicitly approve the synthetic learning candidate.

Recalculate operational targets, FX ageing, opening capital and conservative
cash reserves; present annual budget versus actual diagnostics and policy
choices. Review mode never grants approval. A later explicit hash-bound
approval records project-owner acceptance for the reviewed synthetic scenario.
Budget table statuses remain DRAFT for SQL rehearsal; no SQL writes.
"""
import argparse
import csv
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date,datetime,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULL=r'\N'
NULLS=(None,'',NULL)
BUCKETS=('CURRENT','1-30','31-60','61-90','91-180','181+')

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


def percent(a,b):return (D(a)*100/D(b)).quantize(D('.0001'),rounding=ROUND_HALF_UP) if b else None


def bucket(days):
    return 'CURRENT' if days<=0 else '1-30' if days<=30 else '31-60' if days<=60 else '61-90' if days<=90 else '91-180' if days<=180 else '181+'


def age_invoices(side,table,periods,ratecache,controls):
    """Native invoice applications by event date, remeasured per document at month end."""
    partykey=side+'_id';docs={};events=[];paid=set();late=set();open_ids=set();cash=Counter();settled={}
    start=periods[0]['start_date'];end=periods[-1]['end_date']
    invoices=index(table(side+'_invoices'),side+'_invoice_id')
    for k,x in invoices.items():
        n=D(x['subtotal_amount'])-D(x['discount_amount'])+D(x['shipping_amount'])+D(x['tax_amount'])
        day=x['invoice_date'];due=date.fromisoformat(x['due_date']);terms=int(x['payment_terms_days'])
        require(n>0 and n==q(n) and start<=day<=end and day==x['accounting_date'] and
            due==date.fromisoformat(day)+timedelta(days=terms) and terms>=0 and x['currency_code'] in ('GBP','EUR','USD'),
            'Invalid invoice date or credit terms '+k)
        docs[k]=[n,n,x['currency_code'],x[partykey],due,terms,day,False]
        events.append((day,0,'invoice',int(k),k))
    for typ in ('payment_allocation','credit_note_allocation'):
        for ident,x in index(table(side+'_'+typ+'s'),side+'_'+typ+'_id').items():
            day=x['allocation_date'];require(start<=day<=end and x['allocation_type']=='APPLICATION','Invalid application')
            events.append((day,1,typ,int(ident),x))
    events.sort(key=lambda x:x[:4]);pos=0;months=[]
    code='1200' if side=='customer' else '2100';sign=1 if side=='customer' else -1
    for period in periods:
        pid=period['fiscal_period_id'];day=period['end_date'];cutoff=date.fromisoformat(day)
        while pos<len(events) and events[pos][0]<=day:
            dt,rank,typ,ident,x=events[pos];pos+=1
            if rank==0:
                docs[x][7]=True;open_ids.add(x);continue
            k=x[side+'_invoice_id'];d=docs[k];n=D(x['allocated_amount'])
            require(d[7] and ZERO<n<=d[0] and x[partykey]==d[3] and x['currency_code']==d[2],
                'Invoice application capacity/currency mismatch '+k)
            d[0]-=n
            if typ=='payment_allocation':
                cash[k]+=n
                if d[5]>0:
                    paid.add(k)
                    if date.fromisoformat(dt)>d[4]:late.add(k)
            if d[0]==ZERO:
                open_ids.remove(k);settled[k]=dt
        ageing=Counter();counts=Counter();old_party=Counter();oldest=0;zero_terms=ZERO
        for k in open_ids:
            d=docs[k];n,original,cur,party,due,terms,dt,active=d
            rate=D(1) if cur=='GBP' else ratecache[pid,cur][2]
            gbp=q(n*rate);days=(cutoff-due).days;b=bucket(days)
            ageing[b]+=gbp;counts[b]+=1
            oldest=max(oldest,days)
            if days>0 and terms==0:zero_terms+=gbp
            if b=='181+':old_party[party]+=gbp
        total=sum(ageing.values(),ZERO);overdue=total-ageing['CURRENT']
        expected=D(controls[pid,code,'ALL']['expected_gbp'])
        require(sign*total==expected,'FX ageing versus final remeasured GL mismatch '+side+' '+pid)
        months.append(dict(side=side,fiscal_period_id=pid,as_of=day,invoice_outstanding_gbp=total,
            current_gbp=ageing['CURRENT'],days_1_30_gbp=ageing['1-30'],days_31_60_gbp=ageing['31-60'],
            days_61_90_gbp=ageing['61-90'],days_91_180_gbp=ageing['91-180'],days_181_plus_gbp=ageing['181+'],
            overdue_gbp=overdue,overdue_pct=percent(overdue,total),aged_181_plus_pct=percent(ageing['181+'],total),
            open_invoice_count=sum(counts.values()),oldest_overdue_days=oldest,overdue_zero_term_gbp=zero_terms,
            parties_with_181_plus=len(old_party),top_181_plus_party_share_pct=percent(max(old_party.values(),default=ZERO),ageing['181+']),
            gl_difference_gbp=sign*total-expected))
    require(pos==len(events),'Invoice events remain')
    fullycash={k for k in settled if docs[k][5]>0 and cash[k]==docs[k][1]}
    fullylate={k for k in fullycash if date.fromisoformat(settled[k])>docs[k][4]}
    stats=dict(paid_credit_invoices=len(paid),late_credit_invoices=len(late),late_credit_invoice_pct=percent(len(late),len(paid)),
        fully_cash_settled_credit_invoices=len(fullycash),fully_cash_settled_late_invoices=len(fullylate),
        fully_cash_settled_late_pct=percent(len(fullylate),len(fullycash)),
        months_181_plus_majority=sum(x['days_181_plus_gbp']*2>x['invoice_outstanding_gbp'] for x in months),closing=months[-1])
    return months,stats


def liquidity(banks,tx,expected):
    """Conservative per-bank daily outflow-first test in each account currency."""
    original={k:D(x['opening_balance']) for k,x in banks.items()}
    native=original.copy();minima=original.copy();daily_net=Counter();daily_out=Counter()
    for t in sorted(tx,key=lambda x:(x['transaction_date'],int(x['bank_transaction_id']))):
        bid=t['bank_account_id'];day=t['transaction_date'];n=D(t['amount'])
        require(t['currency_code']==banks[bid]['currency_code'],'Cash currency mismatch')
        native[bid]+=n;minima[bid]=min(minima[bid],native[bid])
        require(native[bid]==D(t['statement_balance']),'Bank statement balance mismatch')
        daily_net[bid,day]+=n;daily_out[bid,day]+=min(n,ZERO)
    conservative=original.copy();daybal=original.copy()
    for (bid,day),n in sorted(daily_net.items(),key=lambda x:(x[0][1],x[0][0])):
        conservative[bid]=min(conservative[bid],daybal[bid]+daily_out[bid,day]);daybal[bid]+=n
    result=[]
    for bid,b in banks.items():
        cur=b['currency_code'];x=expected[bid];floor=D(5000) if cur=='GBP' else ZERO
        require(native[bid]==daybal[bid]==D(x['closing']) and minima[bid]==D(x['minimum'])
            and conservative[bid]==D(x['conservative_minimum']),'Cash replay differs '+bid)
        result.append(dict(bank_account_id=bid,currency_code=cur,opening_balance=original[bid],
            minimum_statement_balance=minima[bid],conservative_minimum=conservative[bid],
            reserve_floor=floor,closing_balance=native[bid],reserve_pass=conservative[bid]>=floor))
    return result


def operational(moves,balances,sales,start,end):
    stock={};daily=Counter();totals=Counter();ids=set();fulfilled=Counter()
    for x in sorted(moves,key=lambda x:(datetime.fromisoformat(x['movement_date']),int(x['inventory_movement_id']))):
        ident=x['inventory_movement_id'];day=datetime.fromisoformat(x['movement_date']).date()
        k=(x['product_id'],x['warehouse_id']);qty,val=stock.get(k,(ZERO,ZERO))
        n=D(x['quantity_change']);v=D(x['total_cost_gbp']);kind=x['movement_type']
        require(ident not in ids and start<=day<=end and D(x['quantity_before'])==qty,'Invalid inventory before-state')
        ids.add(ident)
        require(D(x['average_cost_before_gbp'])==((val/qty).quantize(D('.0001'),rounding=ROUND_HALF_UP) if qty else ZERO),'Inventory WAC before-state mismatch')
        if kind=='OPENING_BALANCE':require(k not in stock and n>0 and v>=0,'Invalid inventory opening')
        elif kind=='PURCHASE_RECEIPT':require(n>0 and v>=0,'Invalid receipt')
        elif kind=='SALES_ISSUE':
            require(n<0 and -n<=qty and v==-(val if -n==qty else q(val*(-n)/qty)),'Inventory WAC issue mismatch')
            fulfilled[x['sales_order_item_id']]-=n
        else:raise ValueError('Unknown inventory movement')
        qty+=n;val+=v;require(qty>=0 and val>=0 and (qty!=0 or val==0),'Negative inventory')
        require(D(x['average_cost_after_gbp'])==((val/qty).quantize(D('.0001'),rounding=ROUND_HALF_UP) if qty else ZERO),'Inventory WAC after-state mismatch')
        stock[k]=(qty,val);daily[day]+=v;totals[kind]+=v
    expected=index(balances,lambda x:(x['product_id'],x['warehouse_id']))
    require(set(stock)==set(expected) and all(stock[k]==(D(x['quantity_on_hand']),D(x['inventory_value_gbp'])) for k,x in expected.items()),
        'Closing inventory snapshot mismatch')
    salemap=index(sales,'sales_order_item_id')
    require(set(fulfilled)<=set(salemap) and all(fulfilled[k]==D(x['quantity_fulfilled']) for k,x in salemap.items()),'Fulfilment inventory mismatch')
    ordered=sum((D(x['quantity_ordered'])-D(x['quantity_cancelled']) for x in sales),ZERO)
    sent=sum(fulfilled.values(),ZERO);cogs=-totals['SALES_ISSUE']
    run=ZERO;acc=ZERO;days=(end-start).days+1
    for n in range(days):
        run+=daily[start+timedelta(days=n)];require(run>=0,'Negative daily inventory');acc+=run
    require(run==sum((v for q_,v in stock.values()),ZERO) and acc>0 and cogs>0 and ordered>0,'Inventory KPI denominator mismatch')
    return dict(fulfilment_pct=sent*100/ordered,inventory_turnover=cogs*365/acc,inventory_days=acc/cogs,negative_stock_positions=0,
        cogs_gbp=cogs,closing_inventory_gbp=run,average_daily_inventory_gbp=acc/D(days))


def write_csv(path,rows):
    require(bool(rows),'Empty business review evidence '+str(path))
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def atomic_json(path,result):
    payload=json.dumps(result,indent=2,default=str)+'\n'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
        tmp=Path(f.name);f.write(payload)
    try:os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)


def run(root,approve_review=None):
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
    budgetp=reports/'phase09l8a_learning_budget_recalibration.json'
    budget=age.load(budgetp);hashes[budgetp]=age.sha(budgetp)
    require(budget['validation_pass'] and budget['profile']=='learning' and budget['workspace']==b['workspace']
        and budget['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and budget['configuration_sha256']==b['configuration_sha256']
        and budget['commercial_integration_sha256']==hashes[cp] and budget['bank_integration_sha256']==hashes[kp]
        and budget['general_ledger_sha256']==hashes[gp] and budget['bank_reconciliation_sha256']==hashes[rp]
        and budget['monthly_fx_journal_integration_sha256']==hashes[lp_report] and
        budget['final_fx_financial_validation_sha256']==hashes[finalp]
        and budget['monthly_gl_workspace']==lg['plan_path'] and budget['final_financials_workspace']==final['plan_path']
        and budget['all_original_budget_rows_reproduced'] and budget['budget_grain_and_ids_preserved']
        and budget['actual_to_date_pass'] and budget['no_future_actual_leakage_pass']
        and budget['monthly_budget_actual_financial_reconciliation_pass']
        and budget['annual_budget_actual_financial_reconciliation_pass']
        and budget['budget_recalibration_complete'] and budget['budget_status']=='DRAFT'
        and budget['fx_integration_complete'] and budget['interim_revaluation_complete']
        and budget['baseline_unchanged'] and not budget['database_loaded'],'Stage 131 dependency chain failed')
    budd=gate(budget,'learning_budget_recalibration_',5)
    gate(p,'fx_learning_pricing_',8);gate(s,'fx_learning_subledger_',4)
    cd=gate(c,'fx_learning_commercial_',22);bd=gate(bank,'fx_learning_bank_',3)
    invd=gate(i,'fx_learning_inventory_',5);vd=gate(v,'fx_learning_valuation_',6);gd=gate(gl,'fx_learning_gl_',3)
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
    # The review and approval bind to the exact immutable candidate files.
    businessp=reports/'phase09l6b_learning_business_calibration.json'
    initial_agep=reports/'phase09l6w_learning_ageing_realism.json'
    business=age.load(businessp);initial_age=age.load(initial_agep)
    hashes.update({businessp:age.sha(businessp),initial_agep:age.sha(initial_agep)})
    require(business['validation_pass'] and business['profile']=='learning' and initial_age['validation_pass']
        and initial_age['profile']=='learning' and b['ageing_correction_complete'] and b['ageing_realism_screen_pass']
        and b['reserve_target_pass'] and b['profitability_target_pass'],'Earlier business calibration evidence missing')
    targets=business['calibration_targets']
    fingerprints={str(f.relative_to(root)):h for f,h in sorted(hashes.items(),key=lambda kv:str(kv[0]))}
    reviewpath=reports/'phase09l8b_learning_business_readiness_review.json'
    approvalpath=reports/'phase09l8c_learning_business_approval.json'
    if approve_review is not None:
        require(age.sha(reviewpath)==approve_review,'Review hash does not match; review again before approving')
        review=age.load(reviewpath);reviewdir=(root/review['plan_path']).resolve()
        require(review['validation_pass'] and review['business_screen_pass'] and review['approval_eligible']
            and review['profile']=='learning' and review['workspace']==b['workspace'] and
            review['source_fingerprints']==fingerprints and review['budget_recalibration_sha256']==hashes[budgetp]
            and review['review_status']=='REVIEW_REQUIRED' and not review['database_loaded']
            and reviewdir.parent==cal and reviewdir.name.startswith('learning_readiness_review_')
            and review==age.load(reviewdir/'manifest.json'),'Review has drifted or is not eligible for project approval')
        for name,h in review['sha256'].items():
            f=(reviewdir/name).resolve()
            require(f.parent==reviewdir and age.sha(f)==h,'Review evidence changed '+name)
        require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
        result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
            canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
            final_fx_financial_validation_sha256=hashes[finalp],monthly_fx_journal_integration_sha256=hashes[lp_report],
            budget_recalibration_sha256=hashes[budgetp],business_review_sha256=approve_review,
            review_workspace=review['plan_path'],budget_workspace=budget['plan_path'],monthly_gl_workspace=lg['plan_path'],
            final_financials_workspace=final['plan_path'],commercial_workspace=c['plan_path'],
            bank_workspace=bank['plan_path'],reconciliation_workspace=r['plan_path'],inventory_workspace=i['plan_path'],
            source_fingerprints=fingerprints,approved_policies=review['policies_requiring_owner_acceptance'],
            review_diagnostics_acknowledged=review['review_diagnostics'],approval_method='Explicit project owner execution with reviewed SHA256',
            business_approval_complete=True,ageing_realism_approved=True,capital_calibrated=True,
            budget_approved=True,budget_approval_scope='Synthetic planning policy and recalibrated amounts only; budget_versions remain DRAFT for SQL workflow.',
            budget_status='DRAFT',interim_revaluation_complete=True,fx_integration_complete=True,
            canonical_assembly_ready=True,learning_generation_ready=False,database_loaded=False,
            scope='Project-owner acceptance of reviewed synthetic dataset and policies. Canonical generation, constraints, SQL posting/approval lifecycle and PostgreSQL certification remain pending.')
        atomic_json(approvalpath,result)
        print(json.dumps({k:x for k,x in result.items() if k!='source_fingerprints'},indent=2,default=str))
        print('Report:',approvalpath)
        return
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    require(len(periods)==60 and periods[0]['start_date']==cfg['start_date'] and periods[-1]['end_date']==cfg['end_date'],'Fiscal period coverage differs')
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Rate coverage changed')
    ratecache={(pp['fiscal_period_id'],cur):fx.spot(age,rates,cur,pp['end_date']) for pp in periods for cur in ('EUR','USD')}
    print('Rechecking the calibrated inventory and order metrics...',flush=True)
    sales=candidate(cd,c,'sales_order_items')
    operational_metrics=operational(candidate(invd,i,'inventory_movements'),candidate(invd,i,'inventory_balances'),
        sales,date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(operational_metrics['cogs_gbp']==D(i['inventory_reconciliation']['cogs_gbp']) and
        operational_metrics['closing_inventory_gbp']==D(i['inventory_reconciliation']['closing_gbp']),'Inventory bridge differs')
    ordermetrics={}
    for side,table in (('sales','sales_orders'),('purchase','purchase_orders')):
        rows=candidate(cd,c,table);currencies=Counter(x['currency_code'] for x in rows)
        require(set(currencies)<= {'GBP','EUR','USD'} and len(rows)==p['order_results'][side]['orders'],'Order count/currency coverage differs')
        foreign=currencies['EUR']+currencies['USD']
        require(foreign==p['order_results'][side]['foreign_orders'],'Foreign order assignment differs')
        ordermetrics[side]=dict(orders=len(rows),foreign_orders=foreign,foreign_order_pct=D(foreign)*100/D(len(rows)),currency_counts=dict(currencies))
    print('Replaying FX-aware accounts receivable/payable ageing...',flush=True)
    ctrl=index(candidate(finald,final,'monthly_fx_control_validation'),lambda x:(x['fiscal_period_id'],x['account_code'],x['party_or_bank_id']))
    ageing_months=[];ageing={}
    for side in ('customer','supplier'):
        months,stats=age_invoices(side,lambda n:candidate(cd,c,n),periods,ratecache,ctrl)
        ageing_months.extend(months)
        old=initial_age['results'][side]['closing'];prior=b['results'][side]
        require(stats['paid_credit_invoices']==prior['paid_credit_invoices'] and stats['late_credit_invoices']==prior['late_credit_invoices'],
            'Late payment policy changed unexpectedly '+side)
        stats['reduction_of_181_plus_vs_original_gbp']=D(old['ageing_gbp']['181+'])-stats['closing']['days_181_plus_gbp']
        stats['late_target_pass']=targets['late_credit_payment_pct'][0]<=stats['late_credit_invoice_pct']<=targets['late_credit_payment_pct'][1]
        stats['ageing_screen_pass']=stats['late_target_pass'] and stats['reduction_of_181_plus_vs_original_gbp']>0 and (
            stats['closing']['days_181_plus_gbp']*2<=stats['closing']['invoice_outstanding_gbp'])
        ageing[side]=stats
    print('Rechecking opening capital and bank liquidity...',flush=True)
    accounts=index(candidate(cd,c,'accounts'),'account_id');banks=index(candidate(cd,c,'bank_accounts'),'bank_account_id')
    bankrows=liquidity(banks,candidate(bd,bank,'bank_transactions'),bank['bank_accounts'])
    min_gbp=min(x['minimum_statement_balance'] for x in bankrows if x['currency_code']=='GBP')
    min_conservative=min(x['conservative_minimum'] for x in bankrows if x['currency_code']=='GBP')
    opening_headers=index(candidate(bd,bank,'opening_journal_entries'),'journal_entry_id')
    opening_lines=candidate(bd,bank,'opening_journal_entry_lines');opening_by_code=Counter()
    for x in opening_lines:
        require(x['journal_entry_id'] in opening_headers and x['currency_code']=='GBP','Opening journal not functional GBP')
        opening_by_code[accounts[x['account_id']]['account_code']]+=signed(x,'_gbp')
    opening_cash=sum((x['opening_balance'] for x in bankrows if x['currency_code']=='GBP'),ZERO)
    opening_inventory=opening_by_code['1300'];opening_equity=-opening_by_code['3100']
    require(opening_cash==sum((opening_by_code[accounts[x['account_id']]['account_code']] for x in banks.values()),ZERO)
        and opening_cash==D(bank['gbp_opening_cash'])==D(final['financial_statements_gbp']['opening_cash'])
        and opening_inventory==D(bank['opening_funding']['after']['opening_inventory_gbp'])
        and opening_equity==D(bank['opening_funding']['after']['opening_equity_gbp'])
        and opening_cash+opening_inventory==opening_equity and sum(opening_by_code.values(),ZERO)==0,'Opening equity bridge mismatch')
    f=final['financial_statements_gbp'];gm=D(f['gross_margin_pct']);em=D(f['ebitda_margin_pct'])
    checks={}
    for name in ('inventory_turnover','inventory_days','fulfilment_pct'):
        lo,hi=targets[name];checks[name]=lo<=operational_metrics[name]<=hi
    for name,value in (('gross_margin_pct',gm),('ebitda_margin_pct',em)):
        lo,hi=targets[name];checks[name]=lo<=value<=hi
    for side,x in ordermetrics.items():
        lo,hi=targets['foreign_order_pct'];checks[side+'_foreign_order_pct']=lo<=x['foreign_order_pct']<=hi
    checks.update(negative_stock_positions=operational_metrics['negative_stock_positions']==targets['negative_stock_positions'],
        customer_late_payment_pct=ageing['customer']['late_target_pass'],supplier_late_payment_pct=ageing['supplier']['late_target_pass'],
        customer_ageing_screen=ageing['customer']['ageing_screen_pass'],supplier_ageing_screen=ageing['supplier']['ageing_screen_pass'],
        bank_reserve_floor=all(x['reserve_pass'] for x in bankrows),opening_equity_balanced=True,
        trial_balance= D(f['closing_trial_balance_debit'])-D(f['closing_trial_balance_credit'])==D(targets['trial_balance_difference_gbp']),
        balance_sheet=D(f['balance_sheet_difference'])==0,cash_flow=D(f['cash_bridge_difference'])==0,
        budget_grain_and_cutoffs=budget['actual_to_date_pass'] and budget['no_future_actual_leakage_pass'])
    print('Reviewing 15 budget versions and annual financial outcomes...',flush=True)
    annual=candidate(budd,budget,'annual_budget_actual_variance')
    annualactual=index(candidate(finald,final,'annual_financial_statements'),'fiscal_year')
    versions=index(candidate(budd,budget,'budget_versions'),'budget_version_id')
    budget_review=[];diagnostics=[]
    require(len(annual)==len(versions)==15 and len(annualactual)==5,'Budget version coverage mismatch')
    for x in annual:
        vid=x['budget_version_id'];year=x['fiscal_year'];kind=x['version_kind'];act=annualactual[year]
        require(versions[vid]['budget_status']=='DRAFT' and D(x['actual_profit_before_tax_gbp'])==D(act['profit_before_tax'])
            and D(x['actual_net_revenue_gbp'])==D(act['net_revenue']) and D(x['actual_net_fx_gain_gbp'])==D(act['net_fx_gain']),
            'Annual budget actual evidence mismatch '+vid)
        br=D(x['budget_net_revenue_gbp']);ar=D(x['actual_net_revenue_gbp']);bp_=D(x['budget_profit_before_fx_gbp'])
        ap=D(x['actual_profit_before_fx_gbp']);bdp=D(x['budget_depreciation_gbp']);adp=D(x['actual_depreciation_gbp'])
        row=dict(fiscal_year=year,budget_version_code=x['budget_version_code'],version_kind=kind,
            information_cutoff=x['information_cutoff'],actual_to_date_months=x['actual_to_date_months'],
            budget_net_revenue_gbp=br,actual_net_revenue_gbp=ar,revenue_variance_pct=percent(ar-br,br),
            budget_ebitda_gbp=D(x['budget_ebitda_gbp']),actual_ebitda_gbp=D(x['actual_ebitda_gbp']),
            budget_ebitda_margin_pct=percent(D(x['budget_ebitda_gbp']),br),
            actual_ebitda_margin_pct=percent(D(x['actual_ebitda_gbp']),ar),
            budget_depreciation_gbp=bdp,actual_depreciation_gbp=adp,
            budget_profit_before_fx_gbp=bp_,actual_profit_before_fx_gbp=ap,
            favourable_profit_variance_gbp=ap-bp_,actual_net_fx_gain_gbp=D(x['actual_net_fx_gain_gbp']),
            actual_profit_before_tax_gbp=D(x['actual_profit_before_tax_gbp']))
        budget_review.append(row)
        if bp_<0:diagnostics.append(f"{x['budget_version_code']}: planned pre-FX loss GBP {bp_:.2f}.")
        if D(x['actual_to_date_months'])==0 and adp>0 and bdp>2*adp:
            diagnostics.append(f"{x['budget_version_code']}: planned depreciation exceeds twice the subsequent realised amount. Cold-start or prior-year plan accuracy review; not a leakage failure.")
    # No invented hard budget-accuracy thresholds: differences are disclosed for owner review.
    diagnostics.extend([f"{side}: {x['months_181_plus_majority']} month(s) with 181+ majority; oldest closing overdue {x['closing']['oldest_overdue_days']} days."
                        for side,x in ageing.items()])
    diagnostics.append('Late-payment denominator is credit invoices with at least one cash allocation; not all credit invoices.')
    diagnostics.append('Forecasts can miss actuals; no numeric budget-accuracy threshold was specified in the original calibration contract.')
    policies=dict(ageing='Accept corrected balanced ageing policy and the conditional 10-20% late target; 181+ majority is a proposed review screen, not an external benchmark.',
        funding='Accept synthetic opening cash/equity and GBP 5000 conservative daily reserve with nonnegative EUR/USD native cash.',
        budgeting=budget['budget_policy']+' '+budget['fx_budget_policy'],
        monetary_advances=final['monetary_advance_policy'],cash_flow=final['cash_flow_policy'],
        exchange_remeasurement=final['interim_policy'],posting=final['posting_policy'],
        budget_lifecycle='Accept synthetic version/amount calibration while retaining DRAFT CSV statuses. Approval in actual SQL workflow remains pending.')
    out=Path(tempfile.mkdtemp(prefix='learning_readiness_review_',dir=cal))
    outputs={'monthly_fx_ageing_review.csv':ageing_months,'bank_liquidity_review.csv':bankrows,'annual_budget_review.csv':budget_review}
    for name,data in outputs.items():
        write_csv(out/name,data);readback=list(age.rows(out/name))
        require(len(readback)==len(data) and all(all(a[k]==str(v_) if v_ is not None else a[k]=='' for k,v_ in b_.items()) for a,b_ in zip(readback,data)),
            'Business evidence readback differs '+name)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    passed=all(checks.values())
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        final_fx_financial_validation_sha256=hashes[finalp],monthly_fx_journal_integration_sha256=hashes[lp_report],
        budget_recalibration_sha256=hashes[budgetp],monthly_gl_workspace=lg['plan_path'],
        final_financials_workspace=final['plan_path'],budget_workspace=budget['plan_path'],commercial_workspace=c['plan_path'],
        bank_workspace=bank['plan_path'],reconciliation_workspace=r['plan_path'],inventory_workspace=i['plan_path'],
        plan_path=str(out.relative_to(root)),source_fingerprints=fingerprints,evidence_file_count=len(outputs),
        row_counts={Path(n).stem:len(x) for n,x in outputs.items()},calibration_targets=targets,
        business_target_checks=checks,business_screen_pass=passed,approval_eligible=passed,
        operational_metrics=operational_metrics,foreign_order_metrics=ordermetrics,
        ageing_review=ageing,funding_review=dict(opening_cash_gbp=opening_cash,opening_inventory_gbp=opening_inventory,
            opening_equity_gbp=opening_equity,closing_cash_gbp=D(f['closing_cash']),
            minimum_gbp_bank_balance=min_gbp,minimum_conservative_gbp_bank_balance=min_conservative,
            reserve_target_gbp=5000,foreign_reserves_nonnegative=all(x['reserve_pass'] for x in bankrows if x['currency_code']!='GBP')),
        profitability=dict(net_revenue_gbp=D(f['net_revenue']),gross_margin_pct=gm,ebitda_margin_pct=em,
            profit_before_tax_gbp=D(f['profit_before_tax'])),budget_review=budget_review,
        review_diagnostics=diagnostics,policies_requiring_owner_acceptance=policies,
        review_status='REVIEW_REQUIRED',business_approval_complete=False,budget_approved=False,budget_status='DRAFT',
        ageing_realism_approved=False,capital_calibrated=False,canonical_assembly_ready=False,
        fx_integration_complete=True,interim_revaluation_complete=True,learning_generation_ready=False,database_loaded=False,
        sha256={n:age.sha(out/n) for n in outputs},baseline_unchanged=True,
        scope='Readiness review only; no approvals assumed. Owner may explicitly accept the hash-bound review if all defined screens pass. Budget diagnostics are not automatic approval. No SQL or canonical writes.')
    atomic_json(out/'manifest.json',result);atomic_json(reviewpath,result)
    console={k:x for k,x in result.items() if k not in ('source_fingerprints','budget_review')}
    console['budget_review']=[{k:x[k] for k in ('budget_version_code','budget_net_revenue_gbp',
        'actual_net_revenue_gbp','budget_profit_before_fx_gbp','actual_profit_before_fx_gbp',
        'budget_depreciation_gbp','actual_depreciation_gbp')} for x in budget_review]
    print(json.dumps(console,indent=2,default=str))
    print('Report:',reviewpath)
    print('Review SHA256:',age.sha(reviewpath))
    if not passed:print('BUSINESS SCREEN NOT PASSED; resolve failed checks before approval.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--approve-review',help='Explicitly accept a previously reviewed eligible report, using its exact SHA256.')
    a=p.parse_args();run(a.root.resolve(),a.approve_review)


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
