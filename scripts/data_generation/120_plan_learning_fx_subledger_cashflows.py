"""Phase 09L7B: Exact FX subledger/cash-flow candidate and funding projection.

Preserve invoice settlement proportions and event IDs/dates using cumulative
invoice rounding. Derive payment and credit-source capacities from the actual
rounded applications/refunds, not independent rounding of each document.
No canonical CSV, generator, GL or database changes.
"""
import argparse
import csv
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
CENT=D('.01')
CURRENCIES=('EUR','USD')
NULLS=(None,'',r'\N')
TYPES=('invoices','invoice_items','payments','payment_allocations',
       'credit_notes','credit_note_items','credit_note_allocations','refunds')


def module(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def q(v):
    return v.quantize(CENT,rounding=ROUND_HALF_UP)


def total(r):
    return sum((D(r[k]) for k in ('subtotal_amount','shipping_amount','tax_amount')),ZERO)-D(r['discount_amount'])


def index(age,rows,key):
    result={r[key]:r for r in rows}
    age.require(len(result)==len(rows),'Duplicate '+key)
    return result


def spot(age,rates,c,day):
    day=date.fromisoformat(day[:10])
    for delay in range(5):
        rd=day-timedelta(days=delay)
        if (c,rd) in rates:
            r=rates[c,rd]
            age.require(D(r['exchange_rate'])>0,'Invalid spot rate')
            return rd.isoformat(),r['exchange_rate_id'],D(r['exchange_rate'])
    raise ValueError(f'Missing historical {c} rate for {day}')


def credit_amount(age,required,rate):
    """Smallest positive tax-consistent gross covering the planned capacity."""
    age.require(required>0 and 0<=rate<=100,'Invalid credit target/tax rate')
    net=max(CENT,q(required/(1+rate/100)))
    tax=q(net*rate/100)
    while net+tax<required:
        net+=CENT
        tax=q(net*rate/100)
    while net>CENT and net-CENT+q((net-CENT)*rate/100)>=required:
        net-=CENT
        tax=q(net*rate/100)
    return net,tax


def build_side(age,side,data,invoice_plans,invoice_line_plans,rates):
    req=age.require
    ik,pk,ck,rk=(side+'_'+x+'_id' for x in ('invoice','payment','credit_note','refund'))
    party=side+'_id'
    inv=index(age,data['invoices'],ik)
    pay=index(age,data['payments'],pk)
    notes=index(age,data['credit_notes'],ck)
    selected=index(age,invoice_plans,ik)
    req(bool(selected) and set(selected)<=set(inv),'Invalid selected invoices')
    lineplans=index(age,invoice_line_plans,side+'_invoice_item_id')
    original_items=index(age,data['invoice_items'],side+'_invoice_item_id')
    credit_items=defaultdict(list)
    for r in data['credit_note_items']:
        credit_items[r[ck]].append(r)
    factors={k:D(r['total_foreign'])/total(inv[k]) for k,r in selected.items()}
    req(all(v>0 for v in factors.values()),'Invalid invoice conversion factor')
    links=defaultdict(set)
    for r in data['payment_allocations']:
        req(r[pk] in pay and r[ik] in inv,'Orphan payment allocation')
        links[r[pk]].add(r[ik])
    owners={}
    for key,ids in links.items():
        if ids & selected.keys():
            req(len(ids)==1,'Payment crosses invoices; explicit split required')
            owners['payment',key]=next(iter(ids))
    for key,r in notes.items():
        if r[ik] in selected:
            owners['credit_note',key]=r[ik]
    sources={('payment',k):r for k,r in pay.items()}|{('credit_note',k):r for k,r in notes.items()}

    rows=[]
    cash=[]
    sign=1 if side=='customer' else -1
    def emit(typ,key,owner,orig,value,day='',rate_info=None,**extra):
        req(value>=0,'Negative candidate amount')
        rd,rateid,rate=rate_info or ('','','')
        row=dict(source_type=side+'_'+typ,source_id=key,invoice_id=owner,
                 currency_code=selected[owner]['currency_code'],original_gbp=str(orig),
                 amount_foreign=str(value),event_date=day,rate_date=rd,exchange_rate_id=rateid,
                 exchange_rate_to_gbp=str(rate),credit_note_item_id='',credit_net_foreign='',
                 credit_tax_foreign='')
        row.update(extra)
        rows.append(row)

    def emit_cash(typ,key,owner,source,amount,day,direction):
        c=selected[owner]['currency_code']
        rate_info=spot(age,rates,c,day)
        rd,rateid,rate=rate_info
        req(amount>0,'Zero cash amount; preserve and review cash document ID')
        cash.append(dict(source_type=side+'_'+typ,source_id=key,currency_code=c,payment_date=day,
                         original_bank_account_id=source['bank_account_id'],
                         original_amount_gbp=str(D(source['amount'])*direction),
                         signed_cash_foreign=str(amount*direction),settlement_rate=str(rate),
                         signed_cash_gbp=str(q(amount*rate)*direction),rate_date=rd,
                         exchange_rate_id=rateid))
        emit(typ,key,owner,D(source['amount']),amount,day,rate_info)

    old_source=defaultdict(lambda:ZERO)
    new_source=defaultdict(lambda:ZERO)
    old_applied=defaultdict(lambda:ZERO)
    new_applied=defaultdict(lambda:ZERO)
    events=[]
    for typ,sourcekey in [('payment_allocation',pk),('credit_note_allocation',ck)]:
        seen=set()
        ak=side+'_'+typ+'_id'
        parent_type=typ.removesuffix('_allocation')
        for r in data[typ+'s']:
            k=r[ik];sid=r[sourcekey];key=r[ak]
            src=(parent_type,sid)
            req(key not in seen and k in inv and src in sources,'Invalid allocation keys')
            seen.add(key)
            if src in owners or k in selected:
                req(src in owners and owners[src]==k and k in selected,
                    'Cross-currency allocation requires explicit split')
                req(r['allocation_type']=='APPLICATION' and r['currency_code']=='GBP',
                    'Unsupported allocation')
                x=sources[src]
                from_day=x['payment_date' if parent_type=='payment' else 'credit_note_date']
                day=r['allocation_date']
                req(day>=from_day and day>=inv[k]['invoice_date'] and
                    r[party]==inv[k][party]==x[party],'Allocation date/party mismatch')
                events.append((day,typ,int(key),r,src))
    # Cumulative invoice rounding guarantees exact fully settled invoice totals.
    for day,typ,key,r,src in sorted(events,key=lambda e:e[:3]):
        k=r[ik]
        orig=D(r['allocated_amount'])
        old_applied[k]+=orig
        new_total=q(old_applied[k]*factors[k])
        amount=new_total-new_applied[k]
        req(orig>0 and old_applied[k]<=total(inv[k]) and
            new_total<=D(selected[k]['total_foreign']) and amount>0,
            'Zero/overallocated candidate invoice application')
        new_applied[k]=new_total
        old_source[src]+=orig
        new_source[src]+=amount
        emit(typ,str(key),k,orig,amount,day)

    refund_seen=set()
    for r in sorted(data['refunds'],key=lambda r:(r['refund_date'],int(r[rk]))):
        key=r[rk]
        refs=[(t,r.get(idkey)) for t,idkey in [('payment',pk),('credit_note',ck)]
              if r.get(idkey) not in NULLS]
        req(key not in refund_seen and len(refs)==1 and refs[0] in sources,'Invalid refund reference')
        refund_seen.add(key)
        src=refs[0]
        if src not in owners:
            continue
        k=owners[src]
        x=sources[src]
        day=r['refund_date']
        req(day>=x['payment_date' if src[0]=='payment' else 'credit_note_date'] and
            r[party]==x[party] and r['currency_code']=='GBP','Refund date/party mismatch')
        orig=D(r['amount'])
        amount=q(orig*factors[k])
        req(orig>0 and amount>0,'Invalid refund amount')
        old_source[src]+=orig
        new_source[src]+=amount
        emit_cash('refund',key,k,r,amount,day,-sign)

    source_caps={}
    adjustments=Counter()
    max_adjustment=ZERO
    for src,k in sorted(owners.items()):
        typ,key=src
        r=sources[src]
        day=r['payment_date' if typ=='payment' else 'credit_note_date']
        req(r['currency_code']=='GBP' and r[party]==inv[k][party]
            and day>=inv[k]['invoice_date'],'Invalid source document identity')
        orig=D(r['amount']) if typ=='payment' else total(r)
        residual=orig-old_source[src]
        req(orig>0 and residual>=0,'Original source overallocated')
        required=new_source[src]+q(residual*factors[k])
        ideal=q(orig*factors[k])
        req(required>0,'Zero candidate source')
        if typ=='payment':
            amount=required
            emit_cash(typ,key,k,r,amount,day,sign)
        else:
            req(len(credit_items[key])==1,'Unsupported multi-line credit note')
            item=credit_items[key][0]
            iid=item[side+'_invoice_item_id']
            req(iid in lineplans and iid in original_items and original_items[iid][ik]==k
                and D(item['quantity'])==1 and D(item['discount_amount'])==0
                and item['product_id']==original_items[iid]['product_id'],
                'Credit line link/capacity mismatch')
            rate=D(item['tax_rate_applied'])
            net,tax=credit_amount(age,required,rate)
            candidate_line=lineplans[iid]
            req(net<=D(candidate_line['net_foreign']) and tax<=D(candidate_line['tax_amount']),
                'Credit exceeds candidate invoice line')
            amount=net+tax
            emit(typ,key,k,orig,amount,day,spot(age,rates,selected[k]['currency_code'],day),
                 credit_note_item_id=item[side+'_credit_note_item_id'],
                 credit_net_foreign=str(net),credit_tax_foreign=str(tax))
        source_caps[src]=amount
        diff=abs(amount-ideal)
        max_adjustment=max(max_adjustment,diff)
        if diff:
            adjustments[typ]+=1
        # Avoid hiding material differences behind rounding corrections.
        req(diff<=D('.05'),'Source rounding exceeds five minor units; review '+str(src))
        emit(typ+'_unused',key,k,residual,amount-new_source[src])

    # Independent chronological validation using final foreign capacities.
    balances={('invoice',k):D(r['total_foreign']) for k,r in selected.items()}
    balances.update(source_caps)
    by_event={(r['source_type'],r['source_id']):r for r in rows
              if r['source_type'].endswith(('_allocation','_refund'))}
    replay_events=[]
    for day,typ,key,r,src in events:
        replay_events.append((day,0,typ,key,src,('invoice',r[ik])))
    for r in data['refunds']:
        k=(side+'_refund',r[rk])
        if k not in by_event:
            continue
        src=next((t,r[field]) for t,field in [('payment',pk),('credit_note',ck)]
                 if r.get(field) not in NULLS)
        replay_events.append((r['refund_date'],1,'refund',int(r[rk]),src,None))
    for _,_,typ,key,src,dst in sorted(replay_events,key=lambda e:e[:4]):
        v=D(by_event[side+'_'+typ,str(key)]['amount_foreign'])
        req(ZERO<v<=balances[src],'Chronological source overallocated')
        balances[src]-=v
        if dst:
            req(v<=balances[dst],'Chronological invoice overallocated')
            balances[dst]-=v
    balance_by_currency=defaultdict(lambda:ZERO)
    for k in selected:
        old=total(inv[k])-old_applied[k]
        new=balances['invoice',k]
        req(new==D(selected[k]['total_foreign'])-new_applied[k] and (old==0)==(new==0),
            'Invoice settlement status changed')
        emit('invoice_outstanding',k,k,old,new)
        balance_by_currency[selected[k]['currency_code']]+=new
    for src,k in owners.items():
        req(balances[src]==source_caps[src]-new_source[src],'Source residual mismatch')
    req(len({(r['source_type'],r['source_id']) for r in rows})==len(rows),'Duplicate plan rows')
    return rows,cash,dict(foreign_invoices=len(selected),plan_counts=dict(Counter(r['source_type'] for r in rows)),
        cash_counts=dict(Counter(r['source_type'] for r in cash)),
        closing_invoice_balance_by_currency=dict(balance_by_currency),
        payment_credit_rounding_adjustments=dict(adjustments),
        maximum_source_rounding_adjustment_foreign=max_adjustment,
        standalone_unallocated_payments_preserved_gbp=len(set(pay)-set(links)),
        zero_cash_records_removed=0,settlement_status_preserved=True,chronological_capacity_pass=True)


def funding_projection(age,banks,tx,flows,rates,start,development_helper):
    gbp,fx,rerouted=development_helper.replay(banks,tx,flows,reserve=D(5000))
    original={b['bank_account_id']:D(b['opening_balance']) for b in banks}
    lookup={r['source_type'].upper()+':'+r['source_id']:r for r in flows}
    req=age.require
    daynet=defaultdict(lambda:ZERO)
    dayout=defaultdict(lambda:ZERO)
    for r in tx:
        key=r['transaction_reference']
        if key in lookup:
            f=lookup[key]
            k=f['currency_code']
            v=D(f['signed_cash_foreign'])
        else:
            k=r['bank_account_id']
            v=D(r['amount'])
        t=(k,r['transaction_date'])
        daynet[t]+=v
        dayout[t]+=min(ZERO,v)
    projected={**original,**dict.fromkeys(CURRENCIES,ZERO)}
    minimum=projected.copy()
    for (k,day),v in sorted(daynet.items(),key=lambda x:(x[0][1],x[0][0])):
        minimum[k]=min(minimum[k],projected[k]+dayout[k,day])
        projected[k]+=v
    for k in original:
        req(projected[k]==D(gbp[k]['projected_closing_gbp']),'GBP cash replay mismatch')
        additional=(max(ZERO,D(5000)-minimum[k])/100).to_integral_value(rounding=ROUND_CEILING)*100
        gbp[k].update(conservative_minimum_gbp=minimum[k],additional_opening_gbp=additional,
                      adjusted_minimum_gbp=minimum[k]+additional,
                      proposed_opening_gbp=original[k]+additional,
                      proposed_closing_gbp=projected[k]+additional)
    for c in CURRENCIES:
        req(projected[c]==D(fx[c]['net_cash_foreign']),'Foreign cash replay mismatch')
        opening=(max(ZERO,-minimum[c])/100).to_integral_value(rounding=ROUND_CEILING)*100
        rd,rateid,rate=spot(age,rates,c,start.isoformat())
        fx[c].update(conservative_minimum_unfunded=minimum[c],proposed_opening_foreign=opening,
                     opening_rate_date=rd,opening_rate_id=rateid,opening_rate_to_gbp=rate,
                     proposed_opening_gbp=q(opening*rate),adjusted_minimum_foreign=minimum[c]+opening,
                     proposed_closing_foreign=projected[c]+opening)
    req(all(v['adjusted_minimum_gbp']>=5000 for v in gbp.values())
        and all(v['adjusted_minimum_foreign']>=0 for v in fx.values()),'Funding calculation failed')
    return gbp,fx,rerouted


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    req=age.require
    reports=root/'reports'
    prior_path=reports/'phase09l7a_learning_fx_pricing_plan.json'
    baseline_path=reports/'phase09l6z_learning_ageing_financial_integration.json'
    hashes={p:age.sha(p) for p in (prior_path,baseline_path)}
    prior,baseline=age.load(prior_path),age.load(baseline_path)
    req(prior['validation_pass'] and prior['fx_pricing_plan_complete'] and prior['baseline_unchanged']
        and baseline['validation_pass'] and baseline['monthly_control_reconciliation_pass']
        and prior['gbp_baseline_sha256']==hashes[baseline_path]
        and prior['workspace']==baseline['workspace'] and prior['profile']==baseline['profile']=='learning'
        and not prior['fx_integration_complete'],'FX pricing gate failed')
    cal=(root/'data/calibration/learning').resolve()
    work=(root/prior['workspace']).resolve()
    plan=(root/prior['plan_path']).resolve()
    req(work.parent==plan.parent==cal and work.name.startswith('ageing_financial_learning_')
        and plan.name.startswith('fx_learning_pricing_') and prior==age.load(plan/'manifest.json'),
        'Unsafe or stale plan')
    base=work/'data/generated/learning'
    mp=base/'canonical_dataset_manifest.json'
    config=work/'config/learning.json'
    hashes.update({mp:age.sha(mp),config:age.sha(config),plan/'manifest.json':age.sha(plan/'manifest.json')})
    req(hashes[mp]==prior['canonical_manifest_sha256']==baseline['canonical_manifest_sha256']
        and hashes[config]==prior['configuration_sha256'],'GBP baseline changed')
    m,cfg=age.load(mp),age.load(config)
    req(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and
        m['table_count']==len(m['tables'])==53 and m['total_rows']==baseline['total_rows'],
        'Coverage mismatch')
    paths={}
    for t in m['tables']:
        p=(work/t['path']).resolve()
        req(p.is_relative_to(base) and t['table'] not in paths and age.sha(p)==t['sha256'],
            'Canonical CSV changed: '+t['table'])
        paths[t['table']]=p
        hashes[p]=t['sha256']
    for folder,digest in m['upstream_manifest_sha256'].items():
        p=(base/folder/'manifest.json').resolve()
        req(p.is_relative_to(base) and age.sha(p)==digest,'Upstream changed: '+folder)
        hashes[p]=digest
    req(len(prior['sha256'])==8,'Missing pricing plans')
    for name,h in prior['sha256'].items():
        p=(plan/name).resolve()
        req(p.parent==plan and age.sha(p)==h,'Pricing plan changed: '+name)
        hashes[p]=h
    table=lambda n:list(age.rows(paths[n]))
    start,end=(date.fromisoformat(cfg[k]) for k in ('start_date','end_date'))
    rates,_,coverage=pricing.audit_rates(age,table('exchange_rates'),start,end)
    req(coverage==prior['rate_coverage'],'Rate coverage changed')
    dev=work/'scripts/data_generation/58_plan_fx_bank_funding.py'
    hashes[dev]=age.sha(dev)
    helper=module(dev,'funding_helper')
    out=Path(tempfile.mkdtemp(prefix='fx_learning_subledger_',dir=cal))
    print('Candidate workspace:',out,flush=True)
    files={}
    allcash=[]
    results={}
    for side in ('customer','supplier'):
        print('Planning',side,'FX sources and applications...',flush=True)
        data={t:table(side+'_'+t) for t in TYPES}
        invheads=list(age.rows(plan/(side+'_invoice_plan.csv')))
        invlines=list(age.rows(plan/(side+'_invoice_item_plan.csv')))
        req(len(invheads)==prior['invoice_results'][side]['foreign_invoices'],'Invoice plan count mismatch')
        rows,cash,stats=build_side(age,side,data,invheads,invlines,rates)
        results[side]=stats
        allcash.extend(cash)
        p=out/(side+'_subledger_plan.csv')
        pricing.write_csv(p,rows)
        files[p.name]=age.sha(p)
    gbp,foreign,rerouted=funding_projection(age,table('bank_accounts'),table('bank_transactions'),
                                            allcash,rates,start,helper)
    req(all(D(v['baseline_minimum_gbp'])==D(baseline['minimum_bank_balances_gbp'][k])
            for k,v in gbp.items()),'Baseline bank reserve mismatch')
    for name,rows in [('foreign_cashflows.csv',allcash),('rerouted_cashflows.csv',rerouted)]:
        p=out/name
        pricing.write_csv(p,rows)
        files[name]=age.sha(p)
    req(all(age.sha(p)==h for p,h in hashes.items()),'Baseline or pricing input changed')
    result=dict(validation_pass=True,profile='learning',workspace=prior['workspace'],
        canonical_manifest_sha256=hashes[mp],pricing_plan_sha256=hashes[prior_path],
        pricing_plan_path=prior['plan_path'],plan_path=str(out.relative_to(root)),
        results=results,cashflow_counts=dict(Counter(r['source_type'] for r in allcash)),
        matched_cashflows=len(rerouted),gbp_accounts=gbp,foreign_accounts=foreign,
        additional_gbp_bank_opening_funding=sum((v['additional_opening_gbp'] for v in gbp.values()),ZERO),
        proposed_foreign_opening_funding_gbp=sum((v['proposed_opening_gbp'] for v in foreign.values()),ZERO),
        projected_reserve_pass=True,sha256=files,baseline_unchanged=True,
        exact_fx_subledger_plan_complete=True,bank_funding_final=False,fx_integration_complete=False,
        ageing_realism_approved=baseline['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope=('Exact candidate EUR/USD source/application/refund amounts with preserved document IDs, '
               'historical cash rates, tax-consistent credit line capacities and conservative daily '
               'funding projection. Unlinked advances remain GBP; native foreign opening reserve '
               'proposed at zero minimum, GBP reserve at 5000. No GL, materialised bank or SQL changes.'))
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7b_learning_fx_subledger_cashflow_plan.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name)
        f.write(payload)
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
