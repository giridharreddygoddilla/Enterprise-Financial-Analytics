"""Phase 09L7I: independent FX financial statement validation.

Read-only against verified stages 118-126. Rebuild the functional trial
balance and all-period statements from the serialized draft GL; replay
native cash reconciliations, direct spot cash flows and terminal subledgers.
Intermediate month ends use historical carrying values, NOT monthly FX
remeasurement. No source, budget, database, or posting changes.
"""
import argparse
import csv
import importlib.util
import itertools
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
NATIVE_FIELDS={'currency_code','exchange_rate_id','exchange_rate_to_gbp','debit_amount','credit_amount'}
CATEGORIES=('OPERATING','INVESTING','FINANCING','INTERNAL_TRANSFER')
CONTROL={'1200':'customer_id','2400':'customer_id','2100':'supplier_id','1510':'supplier_id'}

def module(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def require(ok,message):
    if not ok:
        raise ValueError(message)


def q(v):
    return v.quantize(D('.01'),rounding=ROUND_HALF_UP)


def index(rows,key):
    keyfun=key if callable(key) else lambda r:r[key]
    result={keyfun(r):r for r in rows}
    require(len(result)==len(rows),'Duplicate key')
    return result


def signed(r,suffix=''):
    return D(r['debit_amount'+suffix])-D(r['credit_amount'+suffix])


def bank_key(r):
    key=r['transaction_reference']
    kind=r['transaction_type']
    if kind.startswith('TRANSFER_'):
        key=r['external_reference']
    elif kind=='EXPENSE':
        key+=':SETTLEMENT'
    return key,r['bank_account_id'],r['transaction_date']


def statement(bal,accounts):
    """Independent account-type and management P&L classifications."""
    types=Counter()
    for code,a in accounts.items():
        types[a['account_type']]+=bal[code]
    rev=-sum((bal[k] for k in ('4100','4200','4400')),ZERO)
    cost=bal['5100']+bal['5300']
    gross=rev-cost
    opex=sum((bal[str(k)] for k in range(6100,6700,100)),ZERO)
    ebitda=gross-opex
    dep=bal['6800'];ebit=ebitda-dep
    interest=bal['7200'];fx=-bal['7300']-bal['7400']
    pbt=ebit-interest+fx
    assets=types['ASSET'];liabilities=-types['LIABILITY'];equity=-types['EQUITY']+pbt
    require(pbt==-types['REVENUE']-types['EXPENSE'],'Unclassified income/expense')
    require(assets==liabilities+equity and sum(bal.values(),ZERO)==0,'Balance sheet does not balance')
    return dict(net_revenue=rev,cost_of_sales=cost,gross_profit=gross,operating_expenses=opex,
        ebitda=ebitda,depreciation=dep,ebit=ebit,interest_expense=interest,net_fx_gain=fx,
        profit_before_tax=pbt,assets=assets,liabilities=liabilities,equity=equity,
        balance_sheet_difference=assets-liabilities-equity)


def category(t):
    kind=t['transaction_type']
    if kind in ('CUSTOMER_PAYMENT','SUPPLIER_PAYMENT','CUSTOMER_REFUND','SUPPLIER_REFUND','EXPENSE'):
        return 'OPERATING'
    if kind=='ASSET_ACQUISITION':return 'INVESTING'
    if kind in ('LOAN_DRAWDOWN','LOAN_PRINCIPAL_REPAYMENT','LOAN_INTEREST_PAYMENT'):return 'FINANCING'
    if kind in ('TRANSFER_IN','TRANSFER_OUT'):return 'INTERNAL_TRANSFER'
    raise ValueError('Unknown cash flow type '+kind)


def replay_side(side,table,valuation,closing_rates,start,end):
    """Reconstruct residual historical monetary carrying per source document."""
    party=side+'_id';docs={};events=[]
    hist=Counter();terminal=Counter();realised=ZERO
    sign_invoice=1 if side=='customer' else -1
    def control(typ):return (('1200' if typ=='invoice' else '2400') if side=='customer'
                           else ('2100' if typ=='invoice' else '1510'))
    for typ in ('invoice','payment','credit_note'):
        for x in table(side+'_'+typ+'s'):
            k=(typ,x[side+'_'+typ+'_id']);day=x['payment_date' if typ=='payment' else typ+'_date']
            n=D(x['amount']) if typ=='payment' else D(x['subtotal_amount'])-D(x['discount_amount'])+D(x['shipping_amount'])+D(x['tax_amount'])
            value=q(n*D(x['exchange_rate_to_gbp']))
            require(k not in docs and n>0 and n==q(n) and start<=day<=end and day==x['accounting_date']
                and x['currency_code'] in ('GBP','EUR','USD'),'Invalid source monetary document '+str(k))
            docs[k]=[n,value,x['currency_code'],x[party],day,x['branch_id'],n,value]
    for typ in ('payment_allocation','credit_note_allocation','refund'):
        rows=table(side+'_'+typ+'s')
        for k,x in index(rows,side+'_'+typ+'_id').items():
            day=x['refund_date' if typ=='refund' else 'allocation_date']
            require(start<=day<=end,'Allocation outside financial period')
            events.append((day,typ=='refund',typ,int(k),x))
    def consume(k,n,x,day):
        d=docs[k]
        require(ZERO<n<=d[0] and n==q(n) and x['currency_code']==d[2] and x[party]==d[3] and d[4]<=day,
                'Invalid monetary source consumption '+str(k))
        value=d[1] if n==d[0] else q(d[1]*n/d[0])
        d[0]-=n;d[1]-=value
        require(d[1]>=0 and (d[0]!=0 or d[1]==0),'Incorrect residual carrying value')
        return value
    realised_rows=index(valuation(side+'_realised_fx'),lambda x:(x['source_type'],x['source_id']))
    consumed=set()
    for day,_,typ,ident,x in sorted(events,key=lambda e:e[:4]):
        n=D(x['amount' if typ=='refund' else 'allocated_amount'])
        if typ=='refund':
            keys=[(t,x.get(side+'_'+t+'_id')) for t in ('payment','credit_note') if x.get(side+'_'+t+'_id') not in NULLS]
            require(len(keys)==1 and x['accounting_date']==day,'Invalid refund source')
            a=consume(keys[0],n,x,day);z=q(n*D(x['exchange_rate_to_gbp']))
            source=keys[0];target=('cash',str(ident))
        else:
            require(x['allocation_type']=='APPLICATION','Reversal not supported')
            t=typ.removesuffix('_allocation');source=(t,x[side+'_'+t+'_id']);target=('invoice',x[side+'_invoice_id'])
            a=consume(source,n,x,day);z=consume(target,n,x,day)
        gain=sign_invoice*(a-z)
        if x['currency_code']=='GBP':
            require(a==z==n and gain==0,'Unexpected GBP settlement difference')
        else:
            key=(side+'_'+typ,str(ident));e=realised_rows[key];consumed.add(key)
            require(e['event_date']==day and e['currency_code']==x['currency_code']
                and D(e['amount_foreign'])==n and (e['source_document_type'],e['source_document_id'])==source
                and (e['target_document_type'],e['target_document_id'])==target
                and D(e['source_carrying_gbp'])==a and D(e['target_carrying_gbp'])==z
                and D(e['realised_gain_gbp'])==gain,'Realised FX event mismatch '+str(key))
            realised+=gain
    require(consumed==set(realised_rows),'Realised FX evidence coverage mismatch')
    residuals=index(valuation(side+'_open_carrying_values'),lambda x:(x['document_type'],x['document_id']))
    positions=index([x for x in valuation('closing_fx_valuation') if x['position_type'].startswith(side+'_')],
        lambda x:(x['position_type'].removeprefix(side+'_'),x['position_id']))
    verified=set();valued=set()
    for k,d in docs.items():
        typ,ident=k;n,value,cur,pid,day,branch,initial_n,initial_value=d
        sign=sign_invoice*(1 if typ=='invoice' else -1);code=control(typ);key=(code,pid)
        hist[key]+=sign*value
        closing=value
        if cur!='GBP':
            e=residuals[k];verified.add(k)
            require(e['currency_code']==cur and e['document_date']==day and e['party_id']==pid and e['branch_id']==branch
                and D(e['remaining_foreign'])==n and D(e['remaining_carrying_gbp'])==value
                and D(e['initial_foreign'])==initial_n and D(e['initial_carrying_gbp'])==initial_value
                and D(e['released_carrying_gbp'])==initial_value-value,'Historical carrying residual mismatch '+str(k))
            if n:
                pos=positions[k];valued.add(k)
                rate=D(closing_rates[cur]['exchange_rate_to_gbp']);closing=q(n*rate)
                require(pos['currency_code']==cur and pos['valuation_date']==end and pos['party_id']==pid
                    and pos['branch_id']==branch and pos['account_code']==code and D(pos['position_sign'])==sign
                    and D(pos['exchange_rate_to_gbp'])==rate and D(pos['remaining_foreign'])==n
                    and D(pos['historical_carrying_gbp'])==value and D(pos['closing_value_gbp'])==closing
                    and D(pos['net_fx_gain_gbp'])==sign*(closing-value),'Terminal value mismatch '+str(k))
        else:
            require(n==value,'GBP residual mismatch')
        terminal[key]+=sign*closing
    require(verified==set(residuals) and valued==set(positions),'Monetary position evidence coverage mismatch')
    return hist,terminal,dict(documents=len(docs),events=len(events),foreign_residuals=len(verified),
        foreign_open_positions=len(valued),net_realised_gain_gbp=realised)


def write_csv(path,rows):
    require(bool(rows),'Empty financial evidence '+str(path))
    with path.open('w',encoding='utf-8',newline='') as x:
        w=csv.DictWriter(x,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')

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
    accounts=index(candidate(cd,c,'accounts'),'account_id')
    codes=index(list(accounts.values()),'account_code')
    banks=index(candidate(cd,c,'bank_accounts'),'bank_account_id')
    bank_codes={x['account_id']:bid for bid,x in banks.items()}
    require(len(bank_codes)==len(banks)==14 and len(accounts)==69,'Incorrect account coverage')
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    pi=index(periods,'fiscal_period_id')
    require(len(periods)==60 and periods[0]['start_date']==cfg['start_date'] and periods[-1]['end_date']==cfg['end_date']
        and all(date.fromisoformat(x['end_date'])+timedelta(days=1)==date.fromisoformat(y['start_date'])
            for x,y in zip(periods,periods[1:])),'Fiscal period coverage differs')
    monthid={x['start_date'][:7]:x['fiscal_period_id'] for x in periods}
    require(len(monthid)==60 and all(x['period_status']=='OPEN' and x['start_date'][:7]==x['end_date'][:7] for x in periods),
        'Incorrect monthly periods')
    headers={};keys=set()
    for h in age.rows(gd/'journal_entries.csv'):
        jid=h['journal_entry_id'];key=h['posting_event_key'];period=h['fiscal_period_id'];day=h['entry_date']
        require(jid not in headers and key not in keys and h['journal_status']=='DRAFT'
            and h['functional_currency_code']=='GBP' and pi[period]['start_date']<=day<=pi[period]['end_date'],
            'Incorrect journal header '+jid)
        headers[jid]=(key,day,period);keys.add(key)
    require(len(headers)==gl['journal_count']==r['journal_count'],'Journal header count mismatch')
    tx=index(candidate(bd,bank,'bank_transactions'),'bank_transaction_id')
    rec=index(candidate(rd,r,'bank_reconciliations'),'bank_reconciliation_id')
    recmonth=index(list(rec.values()),lambda x:(x['bank_account_id'],x['fiscal_period_id']))
    items=index(candidate(rd,r,'bank_reconciliation_items'),'journal_entry_line_id')
    require(len(set(x['bank_reconciliation_item_id'] for x in items.values()))==len(items)
        and set(x['bank_transaction_id'] for x in items.values())==set(tx)
        and len(items)==len(tx)==r['matched_items'] and len(rec)==len(recmonth)==840,'Bank reconciliation coverage mismatch')
    carrying=index(candidate(vd,v,'bank_fx_carrying_events'),'bank_transaction_id')
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Rate coverage changed')
    bymonth=defaultdict(Counter);turn=defaultdict(lambda:[ZERO,ZERO]);jnet=Counter();jcount=Counter()
    control_hist=Counter();control_final=Counter();opening=Counter();terminal=Counter();bankgl=Counter()
    spot=defaultdict(Counter);carry=defaultdict(Counter);realised=Counter()
    realised_by_bank=Counter();monthly_native=Counter();lineids=set();seen=set();foreign=set()
    terminal_fx_profit=ZERO;historical_fx_profit=ZERO
    print('Independently streaming',r['journal_line_count'],'final journal lines...',flush=True)
    for old,x in itertools.zip_longest(age.rows(gd/'journal_entry_lines.csv'),age.rows(rd/'journal_entry_lines.csv')):
        require(old is not None and x is not None,'Journal line count changed')
        lid=x['journal_entry_line_id'];jid=x['journal_entry_id'];aid=x['account_id']
        require(lid not in lineids and jid in headers and aid in accounts and
            all(x.get(k,NULL)==old.get(k,NULL) for k in set(x)|set(old) if k not in NATIVE_FIELDS),
            'Duplicate/orphan or altered functional journal line '+lid)
        lineids.add(lid);key,day,period=headers[jid];code=accounts[aid]['account_code']
        dr=D(x['debit_amount_gbp']);cr=D(x['credit_amount_gbp']);amount=dr-cr
        require(dr>=0 and cr>=0 and (dr>0)!=(cr>0) and dr==q(dr) and cr==q(cr),'Invalid journal amounts '+lid)
        jnet[jid]+=amount;jcount[jid]+=1;bymonth[period][code]+=amount
        turn[code][0]+=dr;turn[code][1]+=cr
        isvaluation=key.startswith('FX_REVALUE:')
        if code in ('7300','7400'):
            if isvaluation:terminal_fx_profit-=amount
            else:historical_fx_profit-=amount
        if code in CONTROL:
            pid=x.get(CONTROL[code]);require(pid not in NULLS,'Undimensioned AR/AP control '+lid)
            control_final[code,pid]+=amount
            if not isvaluation:control_hist[code,pid]+=amount
        bid=bank_codes.get(aid)
        require((bid is None and x.get('bank_account_id') in NULLS) or
            (bid is not None and x['bank_account_id']==bid and x['branch_id']==banks[bid]['branch_id']),
            'Invalid bank dimension '+lid)
        if lid not in items:
            require(all(x.get(k,NULL)==old.get(k,NULL) for k in NATIVE_FIELDS),'Unexpected native line alteration '+lid)
            if bid is not None:
                if key.startswith('OPENING:'):
                    require(x['currency_code']=='GBP' and period==periods[0]['fiscal_period_id'] and
                        x.get('cash_flow_category') in NULLS,'Incorrect opening cash line')
                    opening[bid]+=amount
                else:
                    require(isvaluation and day==cfg['end_date'] and banks[bid]['currency_code']!='GBP'
                        and x.get('cash_flow_category') in NULLS,'Unmatched cash journal '+lid)
                    terminal[bid]+=amount
                bankgl[bid]+=amount
        else:
            item=items[lid];tid=item['bank_transaction_id'];t=tx[tid]
            rr=rec[item['bank_reconciliation_id']];cat=category(t)
            rate=D(t['exchange_rate_to_gbp']);native=D(t['amount']);spotvalue=q(native*rate)
            require(bid==t['bank_account_id']==rr['bank_account_id'] and period==rr['fiscal_period_id'] and
                day==t['transaction_date'] and bank_key(t)==(key,bid,day) and
                cat==x['cash_flow_category'] and item['matching_group_reference']==key and
                item['matching_status']=='MATCHED' and item['item_type']=='MATCHED_TRANSACTION' and
                item['matching_method']=='SOURCE_EXACT' and tid not in seen and
                signed(x)==native==D(item['bank_amount'])==D(item['ledger_amount']) and
                x['currency_code']==t['currency_code']==banks[bid]['currency_code'] and
                D(x['exchange_rate_to_gbp'])==rate,'Cash transaction or reconciliation match failed '+tid)
            seen.add(tid)
            if t['currency_code']=='GBP':
                require(native==amount and rate==1 and tid not in carrying and
                    all(x.get(k,NULL)==old.get(k,NULL) for k in NATIVE_FIELDS),'GBP cash value differs')
            else:
                _,rid,spotrate=fx.spot(age,rates,t['currency_code'],day);e=carrying[tid]
                require(x['exchange_rate_id']==t['exchange_rate_id']==rid and rate==spotrate
                    and e['bank_account_id']==bid and e['currency_code']==t['currency_code']
                    and D(e['amount_foreign'])==native and D(e['spot_signed_gbp'])==spotvalue
                    and D(e['realised_gain_gbp'])==amount-spotvalue,'FX cash carrying mismatch '+tid)
                foreign.add(tid)
            bankgl[bid]+=amount;monthly_native[bid,period]+=native
            spot[period][cat]+=spotvalue;carry[period][cat]+=amount
            realised[period]+=amount-spotvalue;realised_by_bank[bid]+=amount-spotvalue
        if len(lineids)%200000==0:print('  Journal lines checked:',len(lineids),flush=True)
    require(len(lineids)==r['journal_line_count']==gl['line_count'] and seen==set(tx)
        and foreign==set(carrying) and len(foreign)==r['converted_cash_lines'] and set(jnet)==set(headers)
        and all(val==0 and jcount[jid]>=2 for jid,val in jnet.items()),'Journal balance/cash coverage failed')
    print('Replaying all native bank statement months...',flush=True)
    grouped=defaultdict(list)
    for t in tx.values():grouped[t['bank_account_id'],monthid[t['transaction_date'][:7]]].append(t)
    for bid,bankmaster in banks.items():
        n=D(bankmaster['opening_balance']);minimum=n
        require(n==opening[bid]==D(r['bank_accounts'][bid]['opening_native']),'Opening bank difference')
        for pp in periods:
            pid=pp['fiscal_period_id'];rr=recmonth[bid,pid];start=pp['start_date'];end=pp['end_date']
            require(rr['reconciliation_status']=='DRAFT' and rr['statement_start_date']==start
                and rr['statement_end_date']==end and D(rr['statement_opening_balance'])==n,'Bank month header mismatch')
            oldn=n
            for t in sorted(grouped[bid,pid],key=lambda t:(t['transaction_date'],int(t['bank_transaction_id']))):
                n+=D(t['amount']);minimum=min(n,minimum)
                require(start<=t['transaction_date']<=end and n==D(t['statement_balance']),'Statement balance mismatch')
            require(n-oldn==monthly_native[bid,pid] and n==D(rr['statement_closing_balance'])==D(rr['ledger_closing_balance']),
                'Monthly native rollforward failed')
        summary=r['bank_accounts'][bid]
        require(n==D(summary['closing_native']) and minimum==D(summary['minimum_native']) and
            minimum>=(D(5000) if bankmaster['currency_code']=='GBP' else ZERO)
            and bankgl[bid]==D(summary['closing_gbp']) and terminal[bid]==D(summary['terminal_adjustment_gbp']),
            'Bank closing/reserve mismatch '+bid)
        closing=n if bankmaster['currency_code']=='GBP' else q(n*D(v['closing_rates'][bankmaster['currency_code']]['exchange_rate_to_gbp']))
        require(closing==bankgl[bid],'Terminal functional cash mismatch '+bid)
    print('Replaying independent customer and supplier monetary balances...',flush=True)
    expected_hist=Counter();expected_final=Counter();side_reports={}
    for side in ('customer','supplier'):
        hh,tt,stats=replay_side(side,lambda n:candidate(cd,c,n),lambda n:candidate(vd,v,n),
            v['closing_rates'],cfg['start_date'],cfg['end_date'])
        expected_hist.update(hh);expected_final.update(tt);side_reports[side]=stats
    controls=[]
    for code in sorted(CONTROL):
        hkeys={kk for kk in set(expected_hist)|set(control_hist)|set(expected_final)|set(control_final) if kk[0]==code}
        require(all(expected_hist[kk]==control_hist[kk] and expected_final[kk]==control_final[kk] for kk in hkeys),
            'Party-level monetary control mismatch '+code)
        historical=sum((control_hist[kk] for kk in hkeys),ZERO);final=sum((control_final[kk] for kk in hkeys),ZERO)
        require(historical==D(v['historical_subledger_controls_signed_gbp'][code])
            and final==D(v['expected_terminal_subledger_controls_signed_gbp'][code]),'Control total mismatch '+code)
        controls.append(dict(account_code=code,party_checks=len(hkeys),historical_signed_gbp=historical,
            terminal_signed_gbp=final,expected_terminal_signed_gbp=sum((expected_final[kk] for kk in hkeys),ZERO),
            difference_gbp=ZERO))
    require(sum((x['net_realised_gain_gbp'] for x in side_reports.values()),ZERO)==D(v['realised_subledger_gain_gbp'])
        and sum(realised.values(),ZERO)==D(v['net_realised_bank_gain_gbp'])
        and historical_fx_profit==D(v['net_realised_gain_gbp'])
        and terminal_fx_profit==D(v['net_unrealised_gain_gbp']), 'Realised/unrealised GL FX mismatch')
    print('Building 60 monthly financial statements and full-period cash flow...',flush=True)
    balance=Counter();monthly=[];total_spot=Counter();total_carry=Counter()
    first_cash=sum(opening.values(),ZERO);prev_cash=first_cash;final_bank_fx=sum(terminal.values(),ZERO)
    bc={accounts[aid]['account_code'] for aid in bank_codes}
    pnls=('net_revenue','cost_of_sales','gross_profit','operating_expenses','ebitda','depreciation','ebit','interest_expense','net_fx_gain','profit_before_tax')
    for pp in periods:
        pid=pp['fiscal_period_id'];movement=bymonth[pid]
        period_statement=statement(movement,codes)
        balance.update(movement);bs=statement(balance,codes)
        # Opening capital/inventory is treated as brought-forward capital, not current financing flow.
        closing_cash=sum((balance[k] for k in bc),ZERO)
        terminal_month_fx=final_bank_fx if pid==periods[-1]['fiscal_period_id'] else ZERO
        fx_effect=realised[pid]+terminal_month_fx
        require(spot[pid]['INTERNAL_TRANSFER']==carry[pid]['INTERNAL_TRANSFER']==0
            and sum(carry[pid].values(),ZERO)==sum(spot[pid].values(),ZERO)+realised[pid]
            and prev_cash+sum(spot[pid].values(),ZERO)+fx_effect==closing_cash,'Monthly cash bridge mismatch '+pid)
        total_spot.update(spot[pid]);total_carry.update(carry[pid])
        monthly.append(dict(fiscal_period_id=pid,period_start=pp['start_date'],period_end=pp['end_date'],
            valuation_basis='TERMINAL_REVALUATION' if pid==periods[-1]['fiscal_period_id'] else 'HISTORICAL_CARRYING_NO_INTERIM_REVALUATION',
            **{k:period_statement[k] for k in pnls},closing_assets=bs['assets'],closing_liabilities=bs['liabilities'],
            closing_equity=bs['equity'],balance_sheet_difference=bs['balance_sheet_difference'],
            opening_cash=prev_cash,operating_cash_flow=spot[pid]['OPERATING'],investing_cash_flow=spot[pid]['INVESTING'],
            financing_cash_flow=spot[pid]['FINANCING'],net_internal_transfers=spot[pid]['INTERNAL_TRANSFER'],
            realised_bank_fx_effect=realised[pid],terminal_bank_fx_effect=terminal_month_fx,closing_cash=closing_cash,
            cash_flow_difference=prev_cash+sum(spot[pid].values(),ZERO)+fx_effect-closing_cash,
            closing_trial_balance_debit=sum((max(a,ZERO) for a in balance.values()),ZERO),
            closing_trial_balance_credit=sum((max(-a,ZERO) for a in balance.values()),ZERO)))
        prev_cash=closing_cash
    final=statement(balance,codes)
    trial=index(candidate(gd,gl,'trial_balance'),'account_code');require(set(trial)==set(codes),'Trial balance coverage mismatch')
    for code,t in trial.items():
        require(turn[code]==[D(t['debit_turnover_gbp']),D(t['credit_turnover_gbp'])]
            and balance[code]==D(t['closing_debit_gbp'])-D(t['closing_credit_gbp']),'Trial balance mismatch '+code)
    final.update(opening_cash=first_cash,closing_cash=prev_cash,terminal_bank_valuation=final_bank_fx,
        cash_bridge_difference=first_cash+sum(total_spot.values(),ZERO)+sum(realised.values(),ZERO)+final_bank_fx-prev_cash,
        closing_trial_balance_debit=sum((max(a,ZERO) for a in balance.values()),ZERO),
        closing_trial_balance_credit=sum((max(-a,ZERO) for a in balance.values()),ZERO),
        gross_margin_pct=final['gross_profit']*100/final['net_revenue'],
        ebitda_margin_pct=final['ebitda']*100/final['net_revenue'])
    for name,value in gl['financial_statements_gbp'].items():
        require(name in final and abs(final[name]-D(value))<=(D('0.000000000000000000001') if name.endswith('_pct') else ZERO),
            'Financial statement checkpoint mismatch '+name)
    require(all(total_spot[k]==D(r['spot_cash_movements_by_category_gbp'][k]) and
        total_carry[k]==D(r['carrying_cash_movements_by_category_gbp'][k]) for k in CATEGORIES)
        and final_bank_fx==D(r['terminal_bank_fx_effect_gbp']) and first_cash==D(r['opening_cash_gbp'])
        and prev_cash==D(r['closing_cash_gbp']) and final['cash_bridge_difference']==0
        and final['closing_trial_balance_debit']==final['closing_trial_balance_credit']
        and all(sum((x[k] for x in monthly),ZERO)==final[k] for k in pnls),'Full-period statement reconciliation failed')
    cash=dict(opening_cash=first_cash,operating_cash_flow=total_spot['OPERATING'],
        investing_cash_flow=total_spot['INVESTING'],financing_cash_flow=total_spot['FINANCING'],
        internal_transfers=total_spot['INTERNAL_TRANSFER'],net_cash_flows=sum(total_spot.values(),ZERO),
        realised_bank_fx_effect=sum(realised.values(),ZERO),terminal_bank_fx_effect=final_bank_fx,
        exchange_effect_on_cash=sum(realised.values(),ZERO)+final_bank_fx,closing_cash=prev_cash,
        cash_flow_difference=final['cash_bridge_difference'])
    require(cash['exchange_effect_on_cash']==D(r['combined_bank_fx_effect_gbp']),'FX cash bridge mismatch')
    # All evidence remains outside generated/canonical data.
    out=Path(tempfile.mkdtemp(prefix='fx_learning_statements_',dir=cal))
    outputs={'financial_statements.csv': [dict(metric=k,amount_gbp=str(x)) for k,x in final.items() if not k.endswith('_pct')],
             'cash_flow_statement.csv':[dict(metric=k,amount_gbp=str(x)) for k,x in cash.items()],
             'monthly_financial_statement_validation.csv':monthly,'control_account_reconciliation.csv':controls}
    for name,rows in outputs.items():
        write_csv(out/name,rows)
        check=list(age.rows(out/name))
        require(len(check)==len(rows) and all(all(x[k]==str(val) for k,val in y.items())
            for x,y in zip(check,rows)),'Statement CSV readback mismatch')
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        fx_valuation_sha256=hashes[vp],general_ledger_sha256=hashes[gp],bank_reconciliation_sha256=hashes[rp],
        commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],valuation_workspace=v['plan_path'],
        gl_workspace=gl['plan_path'],reconciliation_workspace=r['plan_path'],plan_path=str(out.relative_to(root)),
        evidence_file_count=len(outputs),row_counts={Path(n).stem:len(x) for n,x in outputs.items()},
        journal_count=len(headers),journal_line_count=len(lineids),accounts_reconciled=len(accounts),
        bank_transactions_matched=len(seen),foreign_bank_transactions_matched=len(foreign),
        bank_months_reconciled=len(rec),months_checked=len(monthly),
        customer_supplier_replay=side_reports,control_accounts_reconciled=len(controls),
        party_control_checks=sum(x['party_checks'] for x in controls),
        financial_statements_gbp=final,cash_flow_statement_gbp=cash,realised_fx_gbp=historical_fx_profit,
        unrealised_fx_gbp=terminal_fx_profit,net_fx_gain_gbp=historical_fx_profit+terminal_fx_profit,
        trial_balance_pass=True,financial_statement_validation_pass=True,monthly_balance_sheet_pass=True,
        direct_spot_cash_flow_pass=True,monthly_spot_cash_bridge_pass=True,terminal_party_control_pass=True,
        interim_revaluation_complete=False,financial_statement_basis='Cumulative draft GBP historical carrying, terminal FX remeasurement only',
        cash_flow_policy='Project convention: loan interest payments classified as financing; opening capital is brought forward; bank carrying/spot and closing translation effects shown separately.',
        monetary_advance_policy=v['monetary_advance_policy'],sha256={n:age.sha(out/n) for n in outputs},
        baseline_unchanged=True,fx_financial_statements_validated=True,fx_integration_complete=False,
        budget_status='DRAFT',ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope='Independent draft ledger, party controls and terminal FX financial statements; direct spot cash flows over 60 months. Intermediate statements are historical-carrying diagnostics only, not fully remeasured monthly financial statements. Interim FX policy, approvals, budget and PostgreSQL certification pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7i_learning_fx_financial_statements.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name);f.write(payload)
    try:os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    print(payload)
    print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
