"""Phase 09L7J: plan monthly FX remeasurement and next-period reversals.

Reconstruct 60 month-end monetary positions, independently reconcile
historical carrying amounts to the draft GL, and plan reversible interim
valuation entries. Final-date valuation from Stage 125 is retained exactly.
No source CSVs, journals, canonical manifests, SQL or budgets are modified.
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


def value_position(period,typ,ident,cur,n,carrying,sign,party,branch,code,rate):
    rd,rid,rate=rate
    require(cur in ('EUR','USD') and n>=0 and carrying>=0 and (n!=0 or carrying==0)
        and sign in (-1,1) and rate>0,'Invalid FX monetary position')
    closing=q(n*rate);gain=sign*(closing-carrying)
    return dict(fiscal_period_id=period['fiscal_period_id'],position_type=typ,position_id=ident,
        currency_code=cur,valuation_date=period['end_date'],rate_date=rd,exchange_rate_id=rid,
        exchange_rate_to_gbp=str(rate),remaining_foreign=str(n),historical_carrying_gbp=str(carrying),
        closing_value_gbp=str(closing),position_sign=str(sign),net_fx_gain_gbp=str(gain),
        party_id=party,branch_id=branch,account_code=code)


def replay_side(side,table,periods,closing_rates):
    """Chronological source replay, registering docs before same-day applications."""
    party=side+'_id';docs={};events=[];hist=Counter();open_fx=set()
    sign_invoice=1 if side=='customer' else -1
    start=periods[0]['start_date'];end=periods[-1]['end_date']
    def code(typ):
        return (('1200' if typ=='invoice' else '2400') if side=='customer'
                else ('2100' if typ=='invoice' else '1510'))
    def sign(typ):return sign_invoice*(1 if typ=='invoice' else -1)
    for typ in ('invoice','payment','credit_note'):
        for ident,x in index(table(side+'_'+typ+'s'),side+'_'+typ+'_id').items():
            day=x['payment_date' if typ=='payment' else typ+'_date']
            require(start<=day<=end and day==x['accounting_date'],'Document date mismatch')
            n=D(x['amount']) if typ=='payment' else D(x['subtotal_amount'])-D(x['discount_amount'])+D(x['shipping_amount'])+D(x['tax_amount'])
            value=q(n*D(x['exchange_rate_to_gbp']))
            require(n>0 and n==q(n) and value>=0 and x['currency_code'] in ('GBP','EUR','USD'),'Invalid document value')
            k=(typ,ident)
            docs[k]=[n,value,x['currency_code'],x[party],day,x['branch_id'],False]
            events.append((day,0,typ,int(ident),k))
    for typ in ('payment_allocation','credit_note_allocation','refund'):
        for ident,x in index(table(side+'_'+typ+'s'),side+'_'+typ+'_id').items():
            day=x['refund_date' if typ=='refund' else 'allocation_date']
            require(start<=day<=end,'Money event outside periods')
            events.append((day,2 if typ=='refund' else 1,typ,int(ident),x))
    events.sort(key=lambda e:e[:4]);pos=0;realised=ZERO
    def consume(k,n,x,day):
        d=docs[k]
        require(d[6] and ZERO<n<=d[0] and n==q(n) and x['currency_code']==d[2]
            and x[party]==d[3] and d[4]<=day,'Invalid document application '+str(k))
        value=d[1] if n==d[0] else q(d[1]*n/d[0])
        d[0]-=n;d[1]-=value
        hist[code(k[0]),d[3]]-=sign(k[0])*value
        require(d[1]>=0 and (d[0]!=0 or d[1]==0),'Residual carrying invalid')
        if d[0]==0:open_fx.discard(k)
        return value
    snapshots={};positions=[]
    for period in periods:
        pid=period['fiscal_period_id'];end=period['end_date']
        while pos<len(events) and events[pos][0]<=end:
            day,rank,typ,ident,x=events[pos];pos+=1
            if rank==0:
                d=docs[x];require(not d[6],'Document registered twice')
                d[6]=True;hist[code(typ),d[3]]+=sign(typ)*d[1]
                if d[2]!='GBP':open_fx.add(x)
                continue
            n=D(x['amount' if typ=='refund' else 'allocated_amount'])
            if typ=='refund':
                keys=[(t,x.get(side+'_'+t+'_id')) for t in ('payment','credit_note') if x.get(side+'_'+t+'_id') not in NULLS]
                require(len(keys)==1 and day==x['accounting_date'],'Invalid refund source')
                a=consume(keys[0],n,x,day);z=q(n*D(x['exchange_rate_to_gbp']))
            else:
                require(x['allocation_type']=='APPLICATION','Unsupported allocation reversal')
                t=typ.removesuffix('_allocation')
                a=consume((t,x[side+'_'+t+'_id']),n,x,day)
                z=consume(('invoice',x[side+'_invoice_id']),n,x,day)
            gain=sign_invoice*(a-z)
            if x['currency_code']=='GBP':require(a==z==n,'GBP monetary carrying mismatch')
            realised+=gain
        snapshots[pid]=hist.copy()
        for typ,ident in sorted(open_fx):
            n,value,cur,pid_party,day,branch,registered=docs[typ,ident]
            require(registered and n>0,'Invalid open FX position')
            positions.append(value_position(period,side+'_'+typ,ident,cur,n,value,sign(typ),
                pid_party,branch,code(typ),closing_rates[pid,cur]))
    require(pos==len(events) and all(d[6] for d in docs.values()),'Unprocessed monetary documents/events')
    return snapshots,positions,dict(documents=len(docs),events=len(events)-len(docs),net_realised_gain_gbp=realised)


def replay_bank(tx,banks,codes,periods,closing_rates,carrying_evidence):
    entries=sorted(tx,key=lambda r:(r['transaction_date'],int(r['bank_transaction_id'])))
    index(entries,'bank_transaction_id')
    native={k:D(b['opening_balance']) for k,b in banks.items()}
    carrying=native.copy();realised=Counter();snapshots={};positions=[];pos=0;seen=set()
    require(all(native[k]==0 for k,b in banks.items() if b['currency_code']!='GBP'),'Unexpected FX opening cash')
    for period in periods:
        pid=period['fiscal_period_id'];end=period['end_date']
        while pos<len(entries) and entries[pos]['transaction_date']<=end:
            t=entries[pos];pos+=1
            bid=t['bank_account_id'];cur=t['currency_code'];ident=t['bank_transaction_id'];n=D(t['amount'])
            require(cur==banks[bid]['currency_code'] and n!=0 and native[bid]+n>=0
                and t['transaction_date']>=period['start_date'],'Invalid cash movement')
            spot=q(n*D(t['exchange_rate_to_gbp']))
            released=gain=ZERO
            if n>0:carrying[bid]+=spot
            else:
                released=carrying[bid] if -n==native[bid] else q(carrying[bid]*(-n)/native[bid])
                carrying[bid]-=released;gain=-spot-released
            native[bid]+=n;realised[bid]+=gain
            require(native[bid]==D(t['statement_balance']) and carrying[bid]>=0
                and (native[bid]!=0 or carrying[bid]==0),'Native cash or carrying rollforward failed')
            if cur=='GBP':
                require(carrying[bid]==native[bid] and gain==0 and ident not in carrying_evidence,'GBP carrying mismatch')
            else:
                e=carrying_evidence[ident];seen.add(ident)
                require(e['bank_account_id']==bid and e['currency_code']==cur and
                    D(e['amount_foreign'])==n and D(e['spot_signed_gbp'])==spot and
                    D(e['released_carrying_gbp'])==released and D(e['realised_gain_gbp'])==gain and
                    D(e['closing_foreign'])==native[bid] and D(e['closing_carrying_gbp'])==carrying[bid],
                    'Historical FX bank carrying mismatch '+ident)
        snapshots[pid]=carrying.copy()
        for bid,b in sorted(banks.items()):
            cur=b['currency_code']
            if cur!='GBP':
                positions.append(value_position(period,'bank',bid,cur,native[bid],carrying[bid],1,NULL,
                    b['branch_id'],codes[b['account_id']],closing_rates[pid,cur]))
    require(pos==len(entries) and seen==set(carrying_evidence),'Remaining cash events')
    return snapshots,positions,realised


def plan_journals(periods,positions):
    """One functional-GBP control/FX journal plus opposite next-month entry.
    Leave the existing terminal-date journals untouched."""
    byperiod={p['fiscal_period_id']:i for i,p in enumerate(periods)}
    rows=[];keys=set();monthly=defaultdict(Counter)
    for x in positions:
        pid=x['fiscal_period_id'];idx=byperiod[pid];gain=D(x['net_fx_gain_gbp'])
        if not gain or idx==len(periods)-1:continue
        period=periods[idx];following=periods[idx+1];typ=x['position_type'];ident=x['position_id']
        tag=period['end_date']+':'+typ+':'+ident
        fxcode='7300' if gain>0 else '7400'
        for event,key,p,date_,amount in (
            ('INTERIM_REVALUATION','FX_REVALUE:INTERIM:'+tag,period,period['end_date'],gain),
            ('INTERIM_REVERSAL','FX_REVERSE:INTERIM:'+tag,following,following['start_date'],-gain)):
            require(key not in keys,'Duplicate FX plan posting key')
            keys.add(key)
            rows.append(dict(posting_event_key=key,event_type=event,valuation_date=period['end_date'],
                posting_date=date_,fiscal_period_id=p['fiscal_period_id'],position_type=typ,position_id=ident,
                currency_code=x['currency_code'],branch_id=x['branch_id'],
                customer_id=x['party_id'] if typ.startswith('customer_') else NULL,
                supplier_id=x['party_id'] if typ.startswith('supplier_') else NULL,
                bank_account_id=ident if typ=='bank' else NULL,control_account_code=x['account_code'],
                fx_account_code=fxcode,control_signed_gbp=str(amount),fx_signed_gbp=str(-amount),
                original_revaluation_key='FX_REVALUE:INTERIM:'+tag))
            monthly[p['fiscal_period_id']][x['account_code']]+=amount
    require(sum((D(x['control_signed_gbp']) for x in rows),ZERO)==0,'Interim entries do not reverse')
    return rows,monthly


def write_csv(path,rows):
    require(bool(rows),'Empty FX evidence '+str(path))
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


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
    codes={k:x['account_code'] for k,x in accounts.items()}
    account_types={x['account_code']:x['account_type'] for x in accounts.values()}
    banks=index(candidate(cd,c,'bank_accounts'),'bank_account_id')
    bank_by_account={x['account_id']:k for k,x in banks.items()}
    bankcodes={codes[k] for k in bank_by_account}
    require(len(bank_by_account)==len(banks)==14 and len(accounts)==69,'Incorrect account coverage')
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    pi=index(periods,'fiscal_period_id')
    require(len(periods)==60 and periods[0]['start_date']==cfg['start_date'] and periods[-1]['end_date']==cfg['end_date']
        and all(date.fromisoformat(x['end_date'])+timedelta(days=1)==date.fromisoformat(y['start_date'])
            for x,y in zip(periods,periods[1:])) and all(x['period_status']=='OPEN' for x in periods),'Fiscal period coverage failed')
    periodids=[x['fiscal_period_id'] for x in periods]
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Historical spot rate coverage changed')
    closing_rates={(pp['fiscal_period_id'],cur):fx.spot(age,rates,cur,pp['end_date']) for pp in periods for cur in ('EUR','USD')}
    print('Replaying customer and supplier positions at all 60 month ends...',flush=True)
    snapshots={pid:Counter() for pid in periodids};positions=[];side_reports={}
    for side in ('customer','supplier'):
        ss,rows,stats=replay_side(side,lambda n:candidate(cd,c,n),periods,closing_rates)
        for pid in periodids:snapshots[pid].update(ss[pid])
        positions.extend(rows);side_reports[side]=stats
        prior=fs['customer_supplier_replay'][side]
        require(stats['documents']==prior['documents'] and stats['events']==prior['events']
            and stats['net_realised_gain_gbp']==D(prior['net_realised_gain_gbp']),'Subledger replay differs from Stage 127')
    print('Replaying all bank carrying values...',flush=True)
    bank_snapshots,bank_positions,bank_realised=replay_bank(candidate(bd,bank,'bank_transactions'),banks,codes,periods,
        closing_rates,index(candidate(vd,v,'bank_fx_carrying_events'),'bank_transaction_id'))
    positions.extend(bank_positions)
    require(sum(bank_realised.values(),ZERO)==D(v['net_realised_bank_gain_gbp']),'Bank realised FX differs')
    # Require the independent final date positions to reproduce every terminal source row (including zero changes).
    terminal_expected=index(candidate(vd,v,'closing_fx_valuation'),lambda x:(x['position_type'],x['position_id']))
    terminal_actual=index([x for x in positions if x['fiscal_period_id']==periodids[-1]],lambda x:(x['position_type'],x['position_id']))
    require(set(terminal_expected)==set(terminal_actual),'Final FX position coverage differs')
    decimal_fields={'remaining_foreign','historical_carrying_gbp','closing_value_gbp','position_sign','net_fx_gain_gbp','exchange_rate_to_gbp'}
    for k,t in terminal_expected.items():
        a=terminal_actual[k]
        require(all((D(a[x])==D(t[x]) if x in decimal_fields else a[x]==t[x]) for x in t),
                'Terminal FX position differs '+str(k))
    print('Checking historical and terminal control balances against the serialized general ledger...',flush=True)
    headers={};headerkeys=set()
    for h in age.rows(gd/'journal_entries.csv'):
        jid=h['journal_entry_id'];key=h['posting_event_key'];pid=h['fiscal_period_id'];day=h['entry_date']
        require(jid not in headers and key not in headerkeys and pid in pi
            and pi[pid]['start_date']<=day<=pi[pid]['end_date'] and h['journal_status']=='DRAFT','Invalid draft header')
        headers[jid]=(pid,key);headerkeys.add(key)
    require(len(headers)==fs['journal_count'],'Header count mismatch')
    gl_hist=defaultdict(Counter);gl_bank=defaultdict(Counter);terminal_control=Counter();terminal_bank=Counter();n=0
    for x in age.rows(rd/'journal_entry_lines.csv'):
        n+=1;pid,key=headers[x['journal_entry_id']];aid=x['account_id'];code=codes[aid];value=signed(x,'_gbp')
        valuation=key.startswith('FX_REVALUE:')
        if valuation:require(pid==periodids[-1],'Unexpected interim value in baseline')
        if code in CONTROL:
            party=x[CONTROL[code]];require(party not in NULLS,'Missing party dimension')
            if valuation:terminal_control[code,party]+=value
            else:gl_hist[pid][code,party]+=value
        if aid in bank_by_account:
            bid=bank_by_account[aid];require(x['bank_account_id']==bid,'Incorrect bank dimension')
            if valuation:terminal_bank[bid]+=value
            else:gl_bank[pid][bid]+=value
    require(n==fs['journal_line_count'],'Journal line count mismatch')
    positions.sort(key=lambda x:(periodids.index(x['fiscal_period_id']),x['position_type'],int(x['position_id'])))
    bymonth=defaultdict(list)
    for x in positions:bymonth[x['fiscal_period_id']].append(x)
    historical=Counter();historical_bank=Counter();controls=[];party_checks=0;bank_checks=0
    closing_gains={};gain_by_code={}
    for pid in periodids:
        historical.update(gl_hist[pid]);historical_bank.update(gl_bank[pid])
        expected=snapshots[pid];actual=bank_snapshots[pid]
        allkeys=set(historical)|set(expected)
        require(all(historical[k]==expected[k] for k in allkeys),'Monthly historical party control differs '+pid)
        require(all(historical_bank[k]==actual[k] for k in banks),'Monthly historical bank GL differs '+pid)
        party_checks+=len(allkeys);bank_checks+=len(banks)
        monthpositions=bymonth[pid];monthkeys={(x['position_type'],x['position_id']) for x in monthpositions}
        require(len(monthkeys)==len(monthpositions),'Duplicate month-end FX monetary position')
        gains=Counter();party_gains=Counter();bank_gains=Counter()
        for x in monthpositions:
            value=D(x['net_fx_gain_gbp']);gains[x['account_code']]+=value
            if x['position_type']=='bank':bank_gains[x['position_id']]+=value
            else:party_gains[x['account_code'],x['party_id']]+=value
        if pid==periodids[-1]:
            require(all(party_gains[k]==terminal_control[k] for k in set(party_gains)|set(terminal_control))
                and all(bank_gains[k]==terminal_bank[k] for k in banks),'Terminal revaluation GL mismatch')
        closing_gains[pid]=sum(gains.values(),ZERO);gain_by_code[pid]=gains
        for code in sorted(CONTROL):
            vhist=sum((value for (c_,party),value in historical.items() if c_==code),ZERO)
            vh=sum((value for (c_,party),value in expected.items() if c_==code),ZERO)
            controls.append(dict(fiscal_period_id=pid,account_code=code,party_or_bank_id='ALL',
                historical_gl_signed_gbp=vhist,source_historical_signed_gbp=vh,
                expected_adjustment_gbp=gains[code],remeasured_signed_gbp=vh+gains[code],difference_gbp=vhist-vh))
        for bid,x in sorted(banks.items()):
            controls.append(dict(fiscal_period_id=pid,account_code=codes[x['account_id']],party_or_bank_id=bid,
                historical_gl_signed_gbp=historical_bank[bid],source_historical_signed_gbp=actual[bid],
                expected_adjustment_gbp=bank_gains[bid],remeasured_signed_gbp=actual[bid]+bank_gains[bid],
                difference_gbp=historical_bank[bid]-actual[bid]))
    require(closing_gains[periodids[-1]]==D(v['net_unrealised_gain_gbp']),'Terminal FX gain differs')
    print('Planning interim journals and their first-day reversals...',flush=True)
    plan,planned_movements=plan_journals(periods,positions)
    require(not ({x['posting_event_key'] for x in plan}&headerkeys),'Posting key collides with existing GL')
    require(len(plan)%2==0 and len(plan)>0,'Missing interim journal pairs')
    original=index(candidate(fd,fs,'monthly_financial_statement_validation'),'fiscal_period_id')
    require(set(original)==set(pi),'Stage 127 month coverage mismatch')
    bridges=[];prior_extra=Counter();prior_cash=D(fs['cash_flow_statement_gbp']['opening_cash']);cumulative=Counter()
    for period in periods:
        pid=period['fiscal_period_id'];base_month=original[pid]
        require(base_month['period_start']==period['start_date'] and base_month['period_end']==period['end_date'],'Statement period mismatch')
        # The existing terminal journal already contains the last month's valuation.
        extra=gain_by_code[pid] if pid!=periodids[-1] else Counter()
        delta=planned_movements[pid];cumulative.update(delta)
        require(all(cumulative[k]==extra[k] and delta[k]==extra[k]-prior_extra[k]
            for k in set(cumulative)|set(delta)|set(extra)|set(prior_extra)),'Reversal and valuation rollforward mismatch '+pid)
        net_extra=sum(extra.values(),ZERO);net_delta=sum(delta.values(),ZERO)
        bank_extra=sum((extra[k] for k in bankcodes),ZERO);bank_delta=sum((delta[k] for k in bankcodes),ZERO)
        asset_extra=sum((a for k,a in extra.items() if account_types[k]=='ASSET'),ZERO)
        liability_extra=-sum((a for k,a in extra.items() if account_types[k]=='LIABILITY'),ZERO)
        require(asset_extra-liability_extra==net_extra,'Unsupported monetary control classification')
        pbt=D(base_month['profit_before_tax'])+net_delta
        fxgain=D(base_month['net_fx_gain'])+net_delta
        assets=D(base_month['closing_assets'])+asset_extra
        liabilities=D(base_month['closing_liabilities'])+liability_extra
        equity=D(base_month['closing_equity'])+net_extra
        cash=D(base_month['closing_cash'])+bank_extra
        exchange=D(base_month['realised_bank_fx_effect'])+D(base_month['terminal_bank_fx_effect'])+bank_delta
        flows=sum((D(base_month[k]) for k in ('operating_cash_flow','investing_cash_flow','financing_cash_flow','net_internal_transfers')),ZERO)
        require(assets==liabilities+equity and prior_cash+flows+exchange==cash,
            'Remeasured balance sheet or cash bridge does not balance '+pid)
        bridges.append(dict(fiscal_period_id=pid,period_start=period['start_date'],period_end=period['end_date'],
            foreign_monetary_positions=len(bymonth[pid]),closing_unrealised_fx_gbp=closing_gains[pid],
            incremental_fx_journal_movement_gbp=net_delta,incremental_bank_fx_movement_gbp=bank_delta,
            historical_or_terminal_fx_gain_gbp=base_month['net_fx_gain'],remeasured_month_fx_gain_gbp=fxgain,
            original_profit_before_tax_gbp=base_month['profit_before_tax'],remeasured_profit_before_tax_gbp=pbt,
            closing_assets_gbp=assets,closing_liabilities_gbp=liabilities,closing_equity_gbp=equity,
            balance_sheet_difference_gbp=assets-liabilities-equity,
            opening_cash_gbp=prior_cash,operating_cash_flow_gbp=base_month['operating_cash_flow'],
            investing_cash_flow_gbp=base_month['investing_cash_flow'],financing_cash_flow_gbp=base_month['financing_cash_flow'],
            exchange_effect_on_cash_gbp=exchange,closing_cash_gbp=cash,cash_bridge_difference_gbp=prior_cash+flows+exchange-cash))
        prior_cash=cash;prior_extra=extra
    full=fs['financial_statements_gbp'];cf=fs['cash_flow_statement_gbp'];last=bridges[-1]
    require(all(x==0 for x in cumulative.values()) and
        sum((x['remeasured_profit_before_tax_gbp'] for x in bridges),ZERO)==D(full['profit_before_tax']) and
        sum((x['remeasured_month_fx_gain_gbp'] for x in bridges),ZERO)==D(full['net_fx_gain']) and
        sum((x['exchange_effect_on_cash_gbp'] for x in bridges),ZERO)==D(cf['exchange_effect_on_cash']) and
        last['closing_assets_gbp']==D(full['assets']) and last['closing_liabilities_gbp']==D(full['liabilities'])
        and last['closing_equity_gbp']==D(full['equity']) and last['closing_cash_gbp']==D(cf['closing_cash']),
        'Interim revaluation would change certified final-date totals')
    out=Path(tempfile.mkdtemp(prefix='fx_learning_monthly_revaluation_',dir=cal))
    outputs={'monthly_fx_positions.csv':positions,'interim_fx_journal_plan.csv':plan,
             'monthly_fx_statement_bridge.csv':bridges,'monthly_fx_control_reconciliation.csv':controls}
    for name,rows in outputs.items():
        write_csv(out/name,rows);check=list(age.rows(out/name))
        require(len(check)==len(rows) and all(all(x[k]==str(val) for k,val in y.items()) for x,y in zip(check,rows)),
                'FX evidence readback mismatch '+name)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        fx_valuation_sha256=hashes[vp],general_ledger_sha256=hashes[gp],bank_reconciliation_sha256=hashes[rp],
        financial_statements_sha256=hashes[fp],commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],
        valuation_workspace=v['plan_path'],gl_workspace=gl['plan_path'],reconciliation_workspace=r['plan_path'],
        statements_workspace=fs['plan_path'],plan_path=str(out.relative_to(root)),evidence_file_count=len(outputs),
        row_counts={Path(n).stem:len(x) for n,x in outputs.items()},months_checked=len(periods),rate_month_currency_checks=len(closing_rates),
        journal_lines_checked=n,customer_supplier_replay=side_reports,monthly_party_control_checks=party_checks,
        monthly_bank_control_checks=bank_checks,monthly_foreign_position_count=len(positions),
        terminal_positions_reproduced=len(terminal_actual),interim_months_planned=len(periods)-1,
        interim_revaluation_journal_count=len(plan)//2,interim_reversal_journal_count=len(plan)//2,
        planned_journal_count=len(plan),planned_journal_line_count=len(plan)*2,
        monthly_historical_control_pass=True,monthly_bank_control_pass=True,terminal_position_reproduction_pass=True,
        monthly_remeasured_balance_sheet_pass=True,monthly_remeasured_cash_flow_bridge_pass=True,
        terminal_financial_totals_preserved=True,full_period_profit_before_tax_gbp=D(full['profit_before_tax']),
        full_period_net_fx_gain_gbp=D(full['net_fx_gain']),closing_cash_gbp=D(cf['closing_cash']),
        terminal_unrealised_fx_gbp=closing_gains[periodids[-1]],
        interim_revaluation_plan_complete=True,interim_revaluation_complete=False,fx_integration_complete=False,
        interim_policy='Revalue each open foreign monetary position at the latest eligible month-end SPOT rate, with complete first-day next-period reversal. Preserve the historical carrying method for settlements. Existing terminal revaluation remains unchanged. Reversal uses the original FX gain/loss account, not a reclassification.',
        monetary_advance_policy=v['monetary_advance_policy'],cash_flow_policy=fs['cash_flow_policy'],
        budget_status='DRAFT',ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,baseline_unchanged=True,
        sha256={n:age.sha(out/n) for n in outputs},
        scope='Isolated monthly revaluation and reversal plan with projected statements and cash flow. Does not materialise, post or load any new journal. Interim completion requires draft GL integration plus independent validation. Refundable-advance treatment remains provisional; budget and SQL certification pending.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7j_learning_monthly_fx_revaluation_plan.json'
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
