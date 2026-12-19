"""Phase 09L7F: realised FX, historical monetary carrying values and terminal valuation.

Build six evidence CSVs from the materialised commercial and bank candidates.
Reconcile functional GBP control balances using original recognition amounts
and chronological proportional releases. Separately replay foreign-cash WAC
and value all remaining monetary positions at the final reporting date.
This is the project's terminal-valuation policy, not interim FX reporting.
No journals, canonical data or database are modified.
"""
import argparse
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULLS=(None,'',r'\N')
CURRENCIES=('EUR','USD')
DOC_TYPES=('invoice','payment','credit_note')
EVENT_TYPES=('payment_allocation','credit_note_allocation','refund')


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


def total(r):
    return D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])+D(r['tax_amount'])


def index(rows,key):
    keyfun=key if callable(key) else lambda r:r[key]
    result={keyfun(r):r for r in rows}
    require(len(result)==len(rows),'Duplicate key')
    return result


def check_rate(age,fx,r,rates,day):
    cur=r['currency_code']
    rate=D(r['exchange_rate_to_gbp'])
    require(rate.is_finite() and rate>0,'Invalid source rate')
    if cur=='GBP':
        require(rate==1 and r.get('exchange_rate_id') in NULLS,'Unexpected GBP rate')
        return rate
    require(cur in CURRENCIES,'Unsupported monetary currency')
    _,rid,v=fx.spot(age,rates,cur,day)
    require(r.get('exchange_rate_id')==rid and v==rate,'Historical FX rate mismatch')
    return rate


def position_sign(side,typ):
    return (1 if typ=='invoice' else -1)*(1 if side=='customer' else -1)


def control_code(side,typ):
    return ('1200' if typ=='invoice' else '2400') if side=='customer' else ('2100' if typ=='invoice' else '1510')


def side_reconcile(age,fx,side,data,plans,invoice_plan,procurement,cashflows,rates,start,end):
    """Process both currencies and all GBP documents to prove full controls."""
    party=side+'_id'
    docs={}
    plan=index(plans,lambda r:(r['source_type'],r['source_id']))
    priced=index(invoice_plan,side+'_invoice_id')
    bridge=index(procurement,'supplier_invoice_id') if side=='supplier' else {}
    cash=index(cashflows,lambda r:(r['source_type'],r['source_id']))
    sources_seen=set();cash_seen=set()
    original_control=Counter()
    released_control=Counter()
    recognised=Counter()
    stats=Counter()
    gain_by_currency=Counter()
    gross_gain=ZERO;gross_loss=ZERO
    for typ in DOC_TYPES:
        for r in data[typ+'s']:
            k=(typ,r[side+'_'+typ+'_id'])
            day=r['payment_date' if typ=='payment' else typ+'_date']
            require(k not in docs and start<=day<=end and r['accounting_date']==day,'Document identity/accounting date mismatch '+str(k))
            cur=r['currency_code']
            v=D(r['amount']) if typ=='payment' else total(r)
            require(v>0 and v==q(v),'Invalid native document amount '+str(k))
            rate=check_rate(age,fx,r,rates,day)
            carrying=q(v*rate)
            if typ=='invoice':
                if cur=='GBP':
                    require(k[1] not in priced,'Foreign invoice plan not materialised')
                else:
                    p=priced[k[1]]
                    require(p['currency_code']==cur and D(p['total_foreign'])==v
                        and D(p['total_gbp'])==carrying and D(p['tax_gbp'])==q(D(r['tax_amount'])*rate),
                        'Invoice recognition differs from price plan '+str(k))
                if side=='supplier':
                    p=bridge[k[1]]
                    require(p['currency_code']==cur and D(p['payable_gbp'])==carrying and
                        D(p['vat_gbp'])==q(D(r['tax_amount'])*rate),'Supplier recognition differs from GRNI bridge')
            elif cur!='GBP':
                key=(side+'_'+typ,k[1])
                p=plan[key]
                require(p['currency_code']==cur and D(p['amount_foreign'])==v and p['event_date']==day,
                        'Foreign source document plan mismatch '+str(k))
                sources_seen.add(key)
                if typ=='payment':
                    f=cash[key]
                    direction=1 if side=='customer' else -1
                    require(f['currency_code']==cur and f['payment_date']==day and
                        D(f['signed_cash_foreign'])==v*direction and D(f['signed_cash_gbp'])==carrying*direction,
                        'Payment cash differs from plan '+str(k))
                    cash_seen.add(key)
            docs[k]=dict(currency=cur,amount=v,carrying=carrying,initial_amount=v,
                initial_carrying=carrying,day=day,party=r[party],branch_id=r['branch_id'],
                used_amount=ZERO,used_carrying=ZERO)
            code=control_code(side,typ);sign=position_sign(side,typ)
            original_control[code]+=sign*carrying
            if cur!='GBP':
                recognised[typ]+=1
    require({k[1] for k,d in docs.items() if k[0]=='invoice' and d['currency']!='GBP'}==set(priced),
            'Foreign invoice coverage incomplete')
    if side=='supplier':
        require({k[1] for k in docs if k[0]=='invoice'}==set(bridge),'Procurement bridge invoice coverage incomplete')
    events=[]
    for typ in EVENT_TYPES:
        rows=data[typ+'s'];idcol=side+'_'+typ+'_id'
        index(rows,idcol)
        for r in rows:
            day=r['refund_date' if typ=='refund' else 'allocation_date']
            require(start<=day<=end,'Event outside simulation period')
            events.append((day,typ=='refund',typ,int(r[idcol]),r))
    def consume(k,cur,v,day,party_id):
        require(k in docs,'Missing document '+str(k))
        d=docs[k]
        require(d['currency']==cur and d['party']==party_id and d['day']<=day
            and ZERO<v<=d['amount'],'Document capacity/currency/date/party mismatch '+str(k))
        value=d['carrying'] if v==d['amount'] else q(d['carrying']*v/d['amount'])
        d['amount']-=v;d['carrying']-=value
        d['used_amount']+=v;d['used_carrying']+=value
        require(d['carrying']>=0 and (d['amount']!=0 or d['carrying']==0),'Invalid residual '+str(k))
        released_control[control_code(side,k[0])]+=position_sign(side,k[0])*value
        return value
    rows=[]
    for day,_,typ,ident,r in sorted(events,key=lambda x:x[:4]):
        key=str(ident);cur=r['currency_code']
        amount=D(r['amount' if typ=='refund' else 'allocated_amount'])
        require(amount>0 and amount==q(amount),'Invalid allocation/refund amount')
        if typ=='refund':
            candidates=[(t,r.get(side+'_'+t+'_id')) for t in ('payment','credit_note')
                if r.get(side+'_'+t+'_id') not in NULLS]
            require(len(candidates)==1 and r['accounting_date']==day,'Invalid refund source')
            source=candidates[0];target=('cash',key)
            a=consume(source,cur,amount,day,r[party])
            rate=check_rate(age,fx,r,rates,day)
            z=q(amount*rate)
            if cur!='GBP':
                f=cash[side+'_refund',key]
                direction=-1 if side=='customer' else 1
                require(f['currency_code']==cur and f['payment_date']==day and
                    D(f['signed_cash_foreign'])==amount*direction and D(f['signed_cash_gbp'])==z*direction,
                    'Foreign refund cash differs from plan')
                cash_seen.add((side+'_refund',key))
        else:
            require(r['allocation_type']=='APPLICATION','Unsupported allocation reversal')
            t=typ.removesuffix('_allocation')
            source=(t,r[side+'_'+t+'_id'])
            target=('invoice',r[side+'_invoice_id'])
            a=consume(source,cur,amount,day,r[party])
            z=consume(target,cur,amount,day,r[party])
        gain=a-z if side=='customer' else z-a
        if cur=='GBP':
            require(a==z==amount and gain==0,'Unexpected GBP FX difference')
            continue
        sourcekey=side+'_'+typ,key
        p=plan[sourcekey]
        require(p['currency_code']==cur and p['event_date']==day and D(p['amount_foreign'])==amount,
                'Realised event differs from plan '+str(sourcekey))
        sources_seen.add(sourcekey)
        rows.append(dict(source_type=sourcekey[0],source_id=key,event_date=day,currency_code=cur,
            amount_foreign=str(amount),source_document_type=source[0],source_document_id=source[1],
            target_document_type=target[0],target_document_id=target[1],source_carrying_gbp=str(a),
            target_carrying_gbp=str(z),realised_gain_gbp=str(gain)))
        stats[typ]+=1
        stats['net_realised_gain_gbp']+=gain
        gain_by_currency[cur]+=gain
        gross_gain+=max(ZERO,gain);gross_loss+=max(ZERO,-gain)
    balances=[];native=defaultdict(Counter);hist=Counter();positions=[]
    residual_keys=set()
    for (typ,key),d in sorted(docs.items()):
        amount=d['amount'];carrying=d['carrying'];cur=d['currency']
        require(d['initial_amount']==amount+d['used_amount'] and d['initial_carrying']==carrying+d['used_carrying']
                and amount>=0 and carrying>=0 and (amount!=0 or carrying==0),'Document carrying rollforward failed')
        code=control_code(side,typ);sign=position_sign(side,typ)
        hist[code]+=sign*carrying
        native[typ][cur]+=amount
        if cur=='GBP':
            require(amount==carrying,'GBP residual carrying mismatch')
            continue
        label=typ+('_outstanding' if typ=='invoice' else '_unused')
        plan_key=side+'_'+label,key
        p=plan[plan_key]
        require(p['currency_code']==cur and D(p['amount_foreign'])==amount,
                'Closing native residual differs from stage 120 '+str(plan_key))
        residual_keys.add(plan_key)
        balances.append(dict(document_type=typ,document_id=key,currency_code=cur,document_date=d['day'],
            remaining_foreign=str(amount),remaining_carrying_gbp=str(carrying),
            party_id=d['party'],branch_id=d['branch_id'],initial_foreign=str(d['initial_amount']),
            initial_carrying_gbp=str(d['initial_carrying']),released_carrying_gbp=str(d['used_carrying'])))
        if amount:
            positions.append(dict(position_type=side+'_'+typ,position_id=key,currency_code=cur,
                amount=amount,carrying=carrying,sign=sign,party_id=d['party'],branch_id=d['branch_id'],
                account_code=code))
    require(sources_seen|residual_keys==set(plan) and not(sources_seen&residual_keys),
            'Unmatched subledger planning evidence')
    require(cash_seen==set(cash),'Unmatched foreign cash evidence')
    require(all(hist[k]==original_control[k]-released_control[k] for k in set(hist)|set(original_control)|set(released_control)),
            'Control-account historical carrying rollforward mismatch')
    require(stats['net_realised_gain_gbp']==gross_gain-gross_loss==sum(gain_by_currency.values(),ZERO),
            'Realised gain/loss decomposition mismatch')
    summary=dict(stats)
    summary.update(foreign_documents=dict(recognised),foreign_events=len(rows),
        foreign_open_positions=len(positions),gross_realised_gains_gbp=gross_gain,
        gross_realised_losses_gbp=gross_loss,net_realised_gain_by_currency_gbp=dict(gain_by_currency),
        closing_native_by_document_type={k:dict(v) for k,v in native.items()},
        recognised_controls_signed_gbp=dict(original_control),released_controls_signed_gbp=dict(released_control),
        historical_controls_signed_gbp=dict(hist),foreign_document_count=len(balances),
        document_carrying_rollforward_pass=True)
    return rows,balances,positions,summary


def bank_replay(age,fx,tx,bankmasters,bank_report,flows,rates,start,end):
    """Separate bank disposal gains from remaining cash carrying value."""
    banks=index(bankmasters,'bank_account_id')
    flowmap=index(flows,lambda r:r['source_type'].upper()+':'+r['source_id'])
    require(set(banks)==set(bank_report['bank_accounts']),'Bank account coverage mismatch')
    ids=set();matched=set();events=[];positions=[];summary={}
    units={k:D(r['opening_balance']) for k,r in banks.items()}
    carrying={k:units[k] if banks[k]['currency_code']=='GBP' else ZERO for k in banks}
    require(all(units[k]==0 for k,r in banks.items() if r['currency_code']!='GBP'),
            'Foreign nonzero opening not supported by current policy')
    net=Counter();real=Counter();gross_gain=Counter();gross_loss=Counter();counts=Counter()
    for x in sorted(tx,key=lambda r:(r['transaction_date'],int(r['bank_transaction_id']))):
        ident=x['bank_transaction_id'];k=x['bank_account_id'];cur=x['currency_code']
        day=x['transaction_date'];v=D(x['amount'])
        require(ident not in ids and k in banks and cur==banks[k]['currency_code']
                and start<=day<=end and v!=0,'Invalid bank movement '+ident)
        ids.add(ident)
        rate=check_rate(age,fx,x,rates,day)
        spot=q(v*rate)
        net[k]+=spot
        if cur=='GBP':
            carrying[k]+=spot;units[k]+=v
            require(x['transaction_reference'] not in flowmap and carrying[k]==units[k]==D(x['statement_balance']),
                    'GBP bank movement does not reconcile '+ident)
            continue
        ref=x['transaction_reference'];f=flowmap[ref]
        require(ref not in matched and f['currency_code']==cur and f['payment_date']==day
            and D(f['signed_cash_foreign'])==v and D(f['signed_cash_gbp'])==spot
            and f['exchange_rate_id']==x['exchange_rate_id'],'Bank cash flow differs from plan '+ident)
        matched.add(ref)
        released=gain=ZERO
        if v>0:
            carrying[k]+=spot
        else:
            require(-v<=units[k],'Negative foreign liquidity '+ident)
            released=carrying[k] if -v==units[k] else q(carrying[k]*(-v)/units[k])
            carrying[k]-=released
            gain=-spot-released
            real[k]+=gain
        units[k]+=v
        gross_gain[k]+=max(ZERO,gain);gross_loss[k]+=max(ZERO,-gain)
        counts[k]+=1
        require(units[k]==D(x['statement_balance']) and units[k]>=0 and carrying[k]>=0
                and (units[k]!=0 or carrying[k]==0) and carrying[k]==net[k]+real[k],
                'Foreign bank carrying or statement identity failed '+ident)
        events.append(dict(bank_transaction_id=ident,bank_account_id=k,transaction_date=day,currency_code=cur,
            amount_foreign=str(v),spot_signed_gbp=str(spot),released_carrying_gbp=str(released),
            realised_gain_gbp=str(gain),closing_foreign=str(units[k]),closing_carrying_gbp=str(carrying[k]),
            transaction_reference=ref))
    require(matched==set(flowmap) and len(events)==bank_report['matched_foreign_cashflows']
            and len(ids)==bank_report['bank_transactions'],'Bank plan coverage mismatch')
    for k,r in banks.items():
        b=bank_report['bank_accounts'][k]
        require(units[k]==D(b['closing']) and net[k]==D(b['net_transaction_value_gbp'])
                and units[k]>=0,'Bank closing statement mismatch '+k)
        if r['currency_code']=='GBP':
            continue
        require(real[k]==gross_gain[k]-gross_loss[k],'Bank realised classification mismatch')
        summary[k]=dict(currency=r['currency_code'],closing_foreign=units[k],carrying_gbp=carrying[k],
            net_spot_movements_gbp=net[k],realised_gain_gbp=real[k],
            gross_realised_gains_gbp=gross_gain[k],gross_realised_losses_gbp=gross_loss[k],
            event_count=counts[k])
        positions.append(dict(position_type='bank',position_id=k,currency_code=r['currency_code'],
            amount=units[k],carrying=carrying[k],sign=1,party_id=r'\N',branch_id=r['branch_id'],
            account_code=r['gl_account_code']))
    return events,positions,summary


def terminal_positions(age,fx,positions,rates,day):
    """All differences here are strictly unrealised, including bank positions."""
    seen=set();rows=[];gains=Counter();losses=Counter();counts=Counter();controls=Counter()
    for p in positions:
        typ=p['position_type'];k=p['position_id'];cur=p['currency_code']
        a=p['amount'];carrying=p['carrying'];sign=p['sign']
        require((typ,k) not in seen and cur in CURRENCIES and a>=0 and carrying>=0
                and sign in (-1,1) and (a!=0 or carrying==0),'Invalid valuation position')
        seen.add((typ,k))
        rd,rid,rate=fx.spot(age,rates,cur,day)
        closing=q(a*rate)
        gain=sign*(closing-carrying)
        rows.append(dict(position_type=typ,position_id=k,currency_code=cur,valuation_date=day,
            rate_date=rd,exchange_rate_id=rid,exchange_rate_to_gbp=str(rate),remaining_foreign=str(a),
            historical_carrying_gbp=str(carrying),closing_value_gbp=str(closing),position_sign=str(sign),
            net_fx_gain_gbp=str(gain),party_id=p['party_id'],branch_id=p['branch_id'],account_code=p['account_code']))
        gains[typ]+=max(ZERO,gain);losses[typ]+=max(ZERO,-gain);counts[typ]+=1
        controls[p['account_code']]+=gain
    net={k:gains[k]-losses[k] for k in counts}
    require(sum(net.values(),ZERO)==sum(controls.values(),ZERO),'Terminal valuation/account control mismatch')
    return rows,dict(position_counts=dict(counts),net_fx_gain_by_position_gbp=net,
        gross_unrealised_gains_gbp=sum(gains.values(),ZERO),gross_unrealised_losses_gbp=sum(losses.values(),ZERO),
        net_unrealised_gain_gbp=sum(net.values(),ZERO),valuation_adjustments_signed_gbp=dict(controls))


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')
    commercial=module(scripts/'121_integrate_learning_fx_commercial_subledgers.py','stage121')
    reports=root/'reports'
    names=('phase09l6z_learning_ageing_financial_integration.json','phase09l7a_learning_fx_pricing_plan.json',
        'phase09l7b_learning_fx_subledger_cashflow_plan.json','phase09l7c_learning_fx_commercial_subledger_integration.json',
        'phase09l7d_learning_fx_bank_integration.json','phase09l7e_learning_fx_inventory_procurement.json')
    bp,pp,sp,cp,kp,ip=(reports/n for n in names)
    hashes={p:age.sha(p) for p in (bp,pp,sp,cp,kp,ip)}
    b,p,s,c,bank,i=(age.load(f) for f in (bp,pp,sp,cp,kp,ip))
    require(all(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256'] and not r['database_loaded']
        for r in (b,p,s,c,bank,i)) and b['gbp_financial_integration_complete']
        and c['commercial_csv_integration_complete'] and c['subledger_csv_integration_complete']
        and bank['bank_cash_replay_pass'] and bank['opening_funding_reconciled'] and bank['bank_funding_final']
        and i['inventory_csv_integration_complete'] and i['procurement_bridge_complete']
        and i['chronological_grni_reconciliation_pass'] and i['baseline_unchanged']
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]==c['pricing_plan_sha256']
        and c['subledger_plan_sha256']==hashes[sp]==bank['subledger_plan_sha256']
        and bank['commercial_integration_sha256']==hashes[cp]==i['commercial_integration_sha256']
        and i['bank_integration_sha256']==hashes[kp]
        and i['commercial_workspace']==bank['commercial_workspace']==c['plan_path']
        and i['bank_workspace']==bank['plan_path']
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
    pd=gate(p,'fx_learning_pricing_',8)
    sd=gate(s,'fx_learning_subledger_',4)
    cd=gate(c,'fx_learning_commercial_',22)
    bd=gate(bank,'fx_learning_bank_',3)
    inv=gate(i,'fx_learning_inventory_',5)
    base=w/'data/generated/learning';mp=base/'canonical_dataset_manifest.json';cfgp=w/'config/learning.json'
    hashes.update({mp:age.sha(mp),cfgp:age.sha(cfgp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
        hashes[cfgp]==b['configuration_sha256']==p['configuration_sha256']==c['configuration_sha256']
        ==bank['configuration_sha256']==i['configuration_sha256'],'Baseline manifest/configuration changed')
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
    start,end=cfg['start_date'],cfg['end_date']
    rates,_,coverage=pricing.audit_rates(age,list(age.rows(paths['exchange_rates'])),date.fromisoformat(start),date.fromisoformat(end))
    require(coverage==p['rate_coverage'],'Historical spot rate coverage changed')
    def table(n):
        data=list(age.rows(cd/(n+'.csv')))
        require(len(data)==c['row_counts'][n],'Commercial candidate row count mismatch '+n)
        return data
    flows=list(age.rows(sd/'foreign_cashflows.csv'))
    require(len(flows)==s['matched_cashflows']==bank['matched_foreign_cashflows'],'Foreign cash count mismatch')
    procurement=list(age.rows(inv/'supplier_invoice_posting_bridge.csv'))
    require(len(procurement)==i['supplier_invoice_count'],'Procurement count mismatch')
    out=Path(tempfile.mkdtemp(prefix='fx_learning_valuation_',dir=cal))
    print('Candidate workspace:',out,flush=True)
    files={};row_counts={};results={};allpositions=[];history=Counter()
    def save(name,rows):
        file=out/(name+'.csv')
        commercial.write_csv(file,rows)
        check=list(age.rows(file))
        require(len(check)==len(rows) and all(all(x.get(k,r'\N')==v for k,v in r.items())
            for x,r in zip(check,rows)),'CSV readback mismatch '+name)
        files[file.name]=age.sha(file);row_counts[name]=len(rows)
    for side in ('customer','supplier'):
        print('Replaying',side,'historical monetary carrying values...',flush=True)
        data={t+'s':table(side+'_'+t+'s') for t in DOC_TYPES+EVENT_TYPES}
        plans=list(age.rows(sd/(side+'_subledger_plan.csv')))
        invoiceplan=list(age.rows(pd/(side+'_invoice_plan.csv')))
        f=[r for r in flows if r['source_type'].startswith(side+'_')]
        rows,balances,pos,stats=side_reconcile(age,fx,side,data,plans,invoiceplan,procurement,f,rates,start,end)
        require(stats['foreign_documents']['invoice']==c['commercial_results'][side+'_invoice']['foreign_headers']
            and stats['foreign_documents']['payment']==c['subledger_results'][side]['tables']['payment']['foreign_rows']
            and stats['foreign_documents']['credit_note']==c['subledger_results'][side]['tables']['credit_note']['foreign_rows']
            and all(stats.get(t,0)==c['subledger_results'][side]['tables'][t]['foreign_rows'] for t in EVENT_TYPES),
            'Foreign document/event count differs from materialised subledger')
        expected=c['subledger_results'][side]['closing_invoice_balance_by_currency']
        require({k:v for k,v in stats['closing_native_by_document_type']['invoice'].items() if k!='GBP'}
            =={k:D(v) for k,v in expected.items()},'Invoice residual currency total mismatch')
        save(side+'_realised_fx',rows);save(side+'_open_carrying_values',balances)
        allpositions.extend(pos);results[side]=stats
        history.update(stats['historical_controls_signed_gbp'])
    accounts=index(table('accounts'),'account_id')
    bankmasters=table('bank_accounts')
    for r in bankmasters:
        r['gl_account_code']=accounts[r['account_id']]['account_code']
    print('Replaying historical carrying amounts for EUR/USD bank accounts...',flush=True)
    tx=list(age.rows(bd/'bank_transactions.csv'))
    events,pos,banks=bank_replay(age,fx,tx,bankmasters,bank,flows,rates,start,end)
    save('bank_fx_carrying_events',events)
    allpositions.extend(pos)
    print('Valuing terminal monetary positions at',end,flush=True)
    terminal,val=terminal_positions(age,fx,allpositions,rates,end)
    bankpos={r['position_id']:r for r in terminal if r['position_type']=='bank'}
    require(set(bankpos)==set(banks)==set(bank['foreign_bank_ids'].values()),'Closing foreign bank position mismatch')
    for k,t in banks.items():
        p0=bankpos[k]
        closing=D(p0['closing_value_gbp']);unreal=D(p0['net_fx_gain_gbp'])
        t.update(closing_gbp=closing,unrealised_gain_gbp=unreal,
            combined_gain_gbp=t['realised_gain_gbp']+unreal)
        require(t['combined_gain_gbp']==closing-t['net_spot_movements_gbp'],'Bank combined FX identity failed')
    save('closing_fx_valuation',terminal)
    controls={k:history[k]+val['valuation_adjustments_signed_gbp'].get(k,ZERO) for k in history}
    realised_sides=sum((r['net_realised_gain_gbp'] for r in results.values()),ZERO)
    realised_banks=sum((r['realised_gain_gbp'] for r in banks.values()),ZERO)
    unrealised_banks=sum((r['unrealised_gain_gbp'] for r in banks.values()),ZERO)
    realised=realised_sides+realised_banks
    unrealised=val['net_unrealised_gain_gbp']
    gross_realised_gains=sum((r['gross_realised_gains_gbp'] for r in results.values()),ZERO)+sum((r['gross_realised_gains_gbp'] for r in banks.values()),ZERO)
    gross_realised_losses=sum((r['gross_realised_losses_gbp'] for r in results.values()),ZERO)+sum((r['gross_realised_losses_gbp'] for r in banks.values()),ZERO)
    require(realised==gross_realised_gains-gross_realised_losses,'Combined realised classification mismatch')
    gbp_cash=D(bank['gbp_closing_cash']);cash_total=gbp_cash+sum((r['closing_gbp'] for r in banks.values()),ZERO)
    closing_rates={}
    for cur in CURRENCIES:
        rd,rid,rate=fx.spot(age,rates,cur,end)
        closing_rates[cur]=dict(rate_date=rd,exchange_rate_id=rid,exchange_rate_to_gbp=rate)
    require(len(files)==6 and all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed or output incomplete')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        inventory_procurement_sha256=hashes[ip],commercial_workspace=c['plan_path'],
        bank_workspace=bank['plan_path'],inventory_workspace=i['plan_path'],
        subledger_plan_sha256=hashes[sp],plan_path=str(out.relative_to(root)),file_count=len(files),
        row_counts=row_counts,valuation_date=end,closing_rates=closing_rates,results=results,
        bank_accounts=banks,bank_carrying_event_count=len(events),
        realised_subledger_gain_gbp=realised_sides,net_realised_bank_gain_gbp=realised_banks,
        gross_realised_gains_gbp=gross_realised_gains,gross_realised_losses_gbp=gross_realised_losses,
        net_realised_gain_gbp=realised,net_unrealised_bank_gain_gbp=unrealised_banks,
        net_unrealised_subledger_gain_gbp=unrealised-unrealised_banks,
        **val,net_total_fx_gain_gbp=realised+unrealised,
        historical_subledger_controls_signed_gbp=dict(history),
        expected_terminal_subledger_controls_signed_gbp=controls,
        gbp_functional_closing_cash=cash_total,realised_fx_bridge_complete=True,
        bank_carrying_values_complete=True,terminal_valuation_complete=True,
        interim_revaluation_complete=False,monetary_advance_policy='Refundable synthetic advances and unused credits treated as monetary; confirm before final certification.',
        sha256=files,baseline_unchanged=True,fx_integration_complete=False,
        ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope='Historical document carrying and proportional settlements, cash disposal WAC, and final-date monetary revaluation, including full GBP+FX control-balance targets. Terminal net gain excludes already-realised bank gains. No monthly or annual interim revaluation journals, GL or SQL posting. Refundable advances and unused credits modelled as monetary. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7f_learning_fx_gains_losses.json'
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
