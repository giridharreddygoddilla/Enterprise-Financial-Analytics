"""Phase 09L7C: materialise exact FX commercial and subledger CSVs.

An isolated candidate only. No bank transactions, opening journals, inventory,
canonical manifest, GL, PostgreSQL or parent workspace are modified.
"""
import argparse
import csv
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from pathlib import Path
import importlib.util

ZERO = D(0)
CURRENCIES = ('EUR', 'USD')
NULL = r'\N'


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def index(rows, key):
    result = {r[key]: r for r in rows}
    require(len(result) == len(rows), 'Duplicate ' + key)
    return result


def total(row):
    return D(row['subtotal_amount']) - D(row['discount_amount']) + D(row['shipping_amount']) + D(row['tax_amount'])


def write_csv(path, rows):
    require(bool(rows), 'Empty candidate table: ' + path.name)
    fields = list(rows[0])
    fields += sorted(set().union(*(r.keys() for r in rows)) - set(fields))
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, restval=NULL)
        writer.writeheader()
        writer.writerows(rows)


def set_rate(age, fx, row, plan, rates, day):
    cur = plan['currency_code']
    rd, rid, rate = fx.spot(age, rates, cur, day)
    require(plan['rate_date'] == rd and D(plan['exchange_rate_to_gbp']) == rate
            and ('exchange_rate_id' not in plan or plan['exchange_rate_id'] == rid),
            'Historical FX rate mismatch')
    row.update(currency_code=cur, exchange_rate_id=rid, exchange_rate_to_gbp=str(rate))


def commercial(age, pricing, fx, heads, lines, hp, lp, prefix, rates):
    order = prefix.endswith('_order')
    kind = prefix.removesuffix('_order' if order else '_invoice')
    hk, lk = prefix+'_id', prefix+'_item_id'
    price = 'unit_price' if kind in ('sales', 'customer') else 'unit_cost'
    datecol = 'order_date' if order else 'invoice_date'
    qtycol = 'quantity_ordered' if order else 'quantity'
    original = index(heads, hk)
    original_lines = index(lines, lk)
    ph, pl = index(hp, hk), index(lp, lk)
    pricing.validate_plan(age, hp, lp, original, kind, order, rates)
    require(set(ph) <= set(original) and set(pl) <= set(original_lines)
            and set(pl) == {k for k,r in original_lines.items() if r[hk] in ph},
            'Incomplete priced line coverage: '+prefix)
    results = []
    for r in heads:
        x = r.copy()
        require(x['currency_code']=='GBP' and D(x['exchange_rate_to_gbp'])==1,
                'Unexpected baseline currency')
        p = ph.get(x[hk])
        if p:
            require(x[datecol] == p[datecol], 'Header date changed')
            set_rate(age, fx, x, p, rates, x[datecol])
            for field in ('subtotal_amount','discount_amount','shipping_amount','tax_amount'):
                x[field] = p[field]
            require(total(x)==D(p['total_foreign']), 'Materialised header total mismatch')
        results.append(x)
    newlines = []
    sums = defaultdict(lambda: [ZERO,ZERO,ZERO])
    for r in lines:
        x = r.copy()
        p = pl.get(r[lk])
        if p:
            require(r[hk]==p[hk] and D(r[qtycol])==D(p[qtycol]), 'Line identity changed')
            x[price] = p['unit_price_foreign' if order else price]
            x['discount_amount'] = p['discount_foreign' if order else 'discount_amount']
            x['tax_amount'] = p['tax_foreign' if order else 'tax_amount']
            if prefix=='supplier_invoice':
                x['recoverable_tax_amount'] = p['tax_amount']
            gross = pricing.q(D(x[qtycol])*D(x[price]))
            disc, tax = D(x['discount_amount']),D(x['tax_amount'])
            require(gross==D(p['gross_foreign']) and
                    tax==pricing.q((gross-disc)*D(x['tax_rate_applied'])/100),
                    'Materialised line calculation mismatch')
            sums[x[hk]] = [a+b for a,b in zip(sums[x[hk]],(gross,disc,tax))]
        newlines.append(x)
    for r in results:
        if r[hk] in ph:
            require(sums[r[hk]]==[D(r[k]) for k in ('subtotal_amount','discount_amount','tax_amount')],
                    'Materialised header/line imbalance')
    return results,newlines,dict(headers=len(heads),items=len(lines),foreign_headers=len(hp),
        foreign_items=len(lp),currency_counts=dict(Counter(r['currency_code'] for r in results)))


def bank_masters(accounts,banks,plan):
    accounts = [r.copy() for r in accounts]
    banks = [r.copy() for r in banks]
    ix = index(accounts,'account_id')
    old = index(banks,'bank_account_id')
    require(set(old)==set(plan['gbp_accounts'])
        and all(r['currency_code']=='GBP' for r in banks),'GBP funding coverage mismatch')
    template = min(banks,key=lambda r:int(r['bank_account_id'])).copy()
    at = ix[template['account_id']].copy()
    for r in banks:
        p=plan['gbp_accounts'][r['bank_account_id']]
        require(D(r['opening_balance'])==D(p['opening_gbp']) and
            D(p['additional_opening_gbp'])>=0 and
            D(p['proposed_opening_gbp'])==D(r['opening_balance'])+D(p['additional_opening_gbp'])
            and D(p['adjusted_minimum_gbp'])>=5000,'Inconsistent GBP bank funding')
        r['opening_balance']=p['proposed_opening_gbp']
    require(set(plan['foreign_accounts'])==set(CURRENCIES),'Foreign funding coverage mismatch')
    ids={}
    for c in CURRENCIES:
        f=plan['foreign_accounts'][c]
        # Current plan has zero foreign opening capital. A later nonzero plan
        # needs an explicit currency-specific opening journal design.
        require(D(f['proposed_opening_foreign'])==D(f['proposed_opening_gbp'])==0
                and D(f['adjusted_minimum_foreign'])>=0,'Nonzero FX opening funding requires review')
        aid=str(max(int(r['account_id']) for r in accounts)+1)
        bid=str(max(int(r['bank_account_id']) for r in banks)+1)
        ar=at.copy()
        ar.update(account_id=aid,account_code='1100-'+c,account_name=c+' bank account',
                  display_order=str(max(int(r['display_order']) for r in accounts)+1))
        br=template.copy()
        br.update(bank_account_id=bid,account_id=aid,account_code='BANK-'+c,
                  account_name=c+' operating bank',currency_code=c,opening_balance='0')
        accounts.append(ar)
        banks.append(br)
        ids[c]=bid
    index(accounts,'account_code')
    index(banks,'account_code')
    index(banks,'account_id')
    return accounts,banks,ids


def replay(side, data, expected, cash, ids, pricing):
    """Independent event replay on materialised documents, not the plan."""
    party=side+'_id'
    ik,pk,ck=(side+'_'+t+'_id' for t in ('invoice','payment','credit_note'))
    docs={}
    for typ in ('invoice','payment','credit_note'):
        for r in data[typ+'s']:
            k=(typ,r[side+'_'+typ+'_id'])
            amount=D(r['amount']) if typ=='payment' else total(r)
            day=r['payment_date' if typ=='payment' else typ+'_date']
            require(k not in docs and amount>0,'Invalid document identity/capacity')
            docs[k]=[amount,r['currency_code'],day,r[party]]
    events=[]
    for typ in ('payment_allocation','credit_note_allocation','refund'):
        for r in data[typ+'s']:
            day=r['refund_date' if typ=='refund' else 'allocation_date']
            events.append((day,typ=='refund',typ,int(r[side+'_'+typ+'_id']),r))
    def consume(k,r,v,day):
        require(k in docs,'Missing document '+str(k))
        d=docs[k]
        require(ZERO<v<=d[0] and d[1]==r['currency_code'] and day>=d[2]
            and d[3]==r[party],'Invalid capacity, currency, date or party '+str(k))
        d[0]-=v
    for day,_,typ,_,r in sorted(events,key=lambda e:e[:4]):
        if typ=='refund':
            keys=[(t,r.get(k)) for t,k in [('payment',pk),('credit_note',ck)]
                  if r.get(k) not in (None,'',NULL)]
            require(len(keys)==1,'Refund source ambiguity')
            consume(keys[0],r,D(r['amount']),day)
        else:
            src=typ.removesuffix('_allocation')
            require(r['allocation_type']=='APPLICATION','Unsupported allocation type')
            v=D(r['allocated_amount'])
            consume((src,r[side+'_'+src+'_id']),r,v,day)
            consume(('invoice',r[ik]),r,v,day)
    residuals=defaultdict(lambda:ZERO)
    for (typ,k),(amount,c,_,_) in docs.items():
        if c=='GBP':
            continue
        label=typ+('_outstanding' if typ=='invoice' else '_unused')
        p=expected[label,k]
        require(D(p['amount_foreign'])==amount and p['currency_code']==c,
                'Foreign residual differs from exact plan '+str((typ,k)))
        if typ=='invoice':
            require((D(p['original_gbp'])==0)==(amount==0),'Settlement status changed')
            residuals[c]+=amount
    count=0
    for typ,sign in [('payment',1 if side=='customer' else -1),
                     ('refund',-1 if side=='customer' else 1)]:
        daycol=typ+'_date'
        for r in data[typ+'s']:
            k=(side+'_'+typ,r[side+'_'+typ+'_id'])
            if r['currency_code']=='GBP':
                require(k not in cash,'Planned foreign cash not materialised')
                continue
            f=cash[k]; v=D(r['amount'])*sign
            require(r['bank_account_id']==ids[r['currency_code']] and
                f['currency_code']==r['currency_code'] and f['payment_date']==r[daycol] and
                f['exchange_rate_id']==r['exchange_rate_id'] and
                D(f['settlement_rate'])==D(r['exchange_rate_to_gbp']) and
                D(f['signed_cash_foreign'])==v and
                D(f['signed_cash_gbp'])==pricing.q(v*D(r['exchange_rate_to_gbp'])),
                'Materialised foreign cash differs from plan '+str(k))
            count+=1
    return dict(foreign_cash_documents=count,closing_invoice_balance_by_currency=dict(residuals),
                chronological_capacity_pass=True,settlement_status_preserved=True)


def subledger(age, pricing, fx, side, original, heads, lines, plans, cash, rates, ids):
    data={t:[r.copy() for r in rows] for t,rows in original.items()}
    data['invoices'],data['invoice_items']=heads,lines
    types=('payment','credit_note','payment_allocation','credit_note_allocation','refund')
    pk,ck,ik=(side+'_'+t+'_id' for t in ('payment','credit_note','invoice'))
    plan={(r['source_type'].removeprefix(side+'_'),r['source_id']):r for r in plans}
    require(len(plan)==len(plans) and all(r['source_type'].startswith(side+'_') for r in plans),
            'Duplicate or wrong-side subledger plan')
    inv=index(heads,ik)
    items=index(data['credit_note_items'],side+'_credit_note_item_id')
    invitems=index(lines,side+'_invoice_item_id')
    used=set()
    credit_lines=set()
    stats={}
    for typ in types:
        key=side+'_'+typ+'_id'
        records=data[typ+'s']
        index(records,key)
        for r in records:
            require(r['currency_code']=='GBP','Non-GBP source before integration')
            p=plan.get((typ,r[key]))
            if p is None:
                continue
            used.add((typ,r[key]))
            c=p['currency_code']
            require(c in ids and p['invoice_id'] in inv and
                    inv[p['invoice_id']]['currency_code']==c,'Invalid FX invoice owner')
            amount=D(p['amount_foreign'])
            field='allocated_amount' if typ.endswith('_allocation') else 'amount'
            old=total(r) if typ=='credit_note' else D(r[field])
            require(old==D(p['original_gbp']) and amount>0,'Original or candidate amount mismatch')
            daycol='allocation_date' if typ.endswith('_allocation') else typ+'_date'
            require(r[daycol]==p['event_date'],'Event date mismatch')
            if typ.endswith('_allocation'):
                require(r[ik]==p['invoice_id'],'Allocation invoice mismatch')
                r.update(currency_code=c,allocated_amount=p['amount_foreign'])
            elif typ=='credit_note':
                require(r[ik]==p['invoice_id'],'Credit invoice mismatch')
                set_rate(age,fx,r,p,rates,r[daycol])
                line=items[p['credit_note_item_id']]
                require(line[ck]==r[ck] and line[side+'_credit_note_item_id'] not in credit_lines
                        and D(line['quantity'])==1 and D(line['discount_amount'])==0,
                        'Credit line identity mismatch')
                credit_lines.add(line[side+'_credit_note_item_id'])
                linked=invitems[line[side+'_invoice_item_id']]
                price='unit_price' if side=='customer' else 'unit_cost'
                net,tax=D(p['credit_net_foreign']),D(p['credit_tax_foreign'])
                require(net+tax==amount and net>0 and
                        tax==pricing.q(net*D(line['tax_rate_applied'])/100) and
                        linked[ik]==r[ik] and linked['product_id']==line['product_id'] and
                        net<=pricing.q(D(linked['quantity'])*D(linked[price]))-D(linked['discount_amount'])
                        and tax<=D(linked['tax_amount']),'Credit line capacity/tax mismatch')
                line.update({price:str(net),'tax_amount':str(tax)})
                if side=='supplier':
                    line['recoverable_tax_amount']=str(tax)
                r.update(subtotal_amount=str(net),discount_amount='0',shipping_amount='0',tax_amount=str(tax))
            else:
                f=cash[side+'_'+typ,r[key]]
                require(f['original_bank_account_id']==r['bank_account_id'] and
                        abs(D(f['original_amount_gbp']))==old,'Original cash identity mismatch')
                set_rate(age,fx,r,p,rates,r[daycol])
                r.update(amount=p['amount_foreign'],bank_account_id=ids[c])
        stats[typ]=dict(rows=len(records),foreign_rows=sum(r['currency_code']!='GBP' for r in records))
    require(used=={k for k in plan if k[0] in types},'Unmatched source plan')
    expected_residual_keys={(typ+('_outstanding' if typ=='invoice' else '_unused'),r[side+'_'+typ+'_id'])
        for typ in ('invoice','payment','credit_note') for r in data[typ+'s'] if r['currency_code']!='GBP'}
    require(set(plan)==used|expected_residual_keys,'Unexpected or missing residual plan')
    result=replay(side,data,plan,cash,ids,pricing)
    stats['credit_note_item']=dict(rows=len(items),foreign_rows=len(credit_lines))
    result['tables']=stats
    return {t:rows for t,rows in data.items() if t not in ('invoices','invoice_items')}, result


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')
    reports=root/'reports'
    bp=reports/'phase09l6z_learning_ageing_financial_integration.json'
    pp=reports/'phase09l7a_learning_fx_pricing_plan.json'
    sp=reports/'phase09l7b_learning_fx_subledger_cashflow_plan.json'
    hashes={p:age.sha(p) for p in (bp,pp,sp)}
    b,p,s=(age.load(path) for path in (bp,pp,sp))
    require(all(r['validation_pass'] and r['profile']=='learning' for r in (b,p,s))
        and b['gbp_financial_integration_complete'] and b['monthly_control_reconciliation_pass']
        and p['fx_pricing_plan_complete'] and s['exact_fx_subledger_plan_complete']
        and s['projected_reserve_pass'] and p['baseline_unchanged'] and s['baseline_unchanged']
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]
        and b['workspace']==p['workspace']==s['workspace'] and p['plan_path']==s['pricing_plan_path']
        and b['canonical_manifest_sha256']==p['canonical_manifest_sha256']==s['canonical_manifest_sha256']
        and not any(r['database_loaded'] for r in (b,p,s)),'Phase 09L7B dependency gate failed')
    cal=(root/'data/calibration/learning').resolve()
    work=(root/b['workspace']).resolve()
    require(work.parent==cal and work.name.startswith('ageing_financial_learning_'),'Unsafe baseline')
    def gate(report,prefix,expected):
        path=(root/report['plan_path']).resolve()
        require(path.parent==cal and path.name.startswith(prefix) and report==age.load(path/'manifest.json')
            and set(report['sha256'])==expected,'Invalid plan manifest')
        hashes[path/'manifest.json']=age.sha(path/'manifest.json')
        for name,digest in report['sha256'].items():
            f=(path/name).resolve()
            require(f.parent==path and age.sha(f)==digest,'Plan hash mismatch: '+name)
            hashes[f]=digest
        return path
    pricing_names={k+'_order_plan.csv' for k in ('sales','purchase')}|{k+'_item_plan.csv' for k in ('sales','purchase')}|{k+'_invoice_plan.csv' for k in ('customer','supplier')}|{k+'_invoice_item_plan.csv' for k in ('customer','supplier')}
    pd=gate(p,'fx_learning_pricing_',pricing_names)
    sd=gate(s,'fx_learning_subledger_',{'customer_subledger_plan.csv','supplier_subledger_plan.csv','foreign_cashflows.csv','rerouted_cashflows.csv'})
    base=work/'data/generated/learning'
    mp=base/'canonical_dataset_manifest.json'
    cp=work/'config/learning.json'
    hashes.update({mp:age.sha(mp),cp:age.sha(cp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
            hashes[cp]==b['configuration_sha256']==p['configuration_sha256'],'GBP inputs changed')
    m,cfg=age.load(mp),age.load(cp)
    require(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and m['table_count']==len(m['tables'])==53
            and m['total_rows']==b['total_rows'],'Canonical manifest mismatch')
    paths={}
    counts={}
    for t in m['tables']:
        f=(work/t['path']).resolve()
        require(f.is_relative_to(base) and t['table'] not in paths and age.sha(f)==t['sha256'],'Canonical input changed: '+t['table'])
        paths[t['table']]=f
        counts[t['table']]=t['rows']
        hashes[f]=t['sha256']
    require(sum(counts.values())==m['total_rows'],'Canonical row count mismatch')
    for folder,digest in m['upstream_manifest_sha256'].items():
        f=(base/folder/'manifest.json').resolve()
        require(f.is_relative_to(base) and age.sha(f)==digest,'Upstream manifest changed')
        hashes[f]=digest
    def table(name):
        data=list(age.rows(paths[name]))
        require(len(data)==counts[name],'Canonical table count mismatch: '+name)
        return data
    rates,_,coverage=pricing.audit_rates(age,table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Historical spot rate coverage changed')
    cashrows=list(age.rows(sd/'foreign_cashflows.csv'))
    cash={(r['source_type'],r['source_id']):r for r in cashrows}
    require(len(cash)==len(cashrows)==s['matched_cashflows'],'Foreign cash coverage mismatch')
    ac,ba,ids=bank_masters(table('accounts'),table('bank_accounts'),s)
    out=Path(tempfile.mkdtemp(prefix='fx_learning_commercial_',dir=cal))
    print('Candidate workspace:',out,flush=True)
    files={}
    row_counts={}
    def save(name,rows,new=0):
        require(len(rows)==counts[name]+new,'Row count changed: '+name)
        file=out/(name+'.csv')
        write_csv(file,rows)
        # Read the actual output back, including nulls and column ordering.
        verified=list(age.rows(file))
        require(len(verified)==len(rows) and all(
                all(x.get(k,NULL)==v for k,v in r.items()) for x,r in zip(verified,rows)),
                'CSV readback differs: '+name)
        files[file.name]=age.sha(file)
        row_counts[name]=len(rows)
    save('accounts',ac,2)
    save('bank_accounts',ba,2)
    cr={}
    sr={}
    for kind,side in [('sales','customer'),('purchase','supplier')]:
        print('Materialising',kind,'orders and',side,'subledger...',flush=True)
        oh,ol,oi=commercial(age,pricing,fx,table(kind+'_orders'),table(kind+'_order_items'),
            list(age.rows(pd/(kind+'_order_plan.csv'))),list(age.rows(pd/(kind+'_item_plan.csv'))),kind+'_order',rates)
        cr[kind+'_order']=oi
        require(oi['foreign_headers']==p['order_results'][kind]['foreign_orders'],'Order count changed')
        save(kind+'_orders',oh);save(kind+'_order_items',ol)
        original={t:table(side+'_'+t) for t in fx.TYPES}
        hp=list(age.rows(pd/(side+'_invoice_plan.csv')))
        lp=list(age.rows(pd/(side+'_invoice_item_plan.csv')))
        ih,il,ii=commercial(age,pricing,fx,original['invoices'],original['invoice_items'],hp,lp,side+'_invoice',rates)
        cr[side+'_invoice']=ii
        ordermap=index(oh,kind+'_order_id')
        require(all(r['currency_code']==ordermap[r[kind+'_order_id']]['currency_code'] for r in ih)
            and ii['foreign_headers']==p['invoice_results'][side]['foreign_invoices'],'Invoice order currency/count mismatch')
        save(side+'_invoices',ih);save(side+'_invoice_items',il)
        planrows=list(age.rows(sd/(side+'_subledger_plan.csv')))
        require(dict(Counter(r['source_type'] for r in planrows))==s['results'][side]['plan_counts'],'Subledger plan counts changed')
        # Independently rebuild exact planning from immutable originals; reject
        # edited values even if a plan manifest were manually regenerated.
        expected,expected_cash,_=fx.build_side(age,side,original,hp,lp,rates)
        require(expected==planrows and
            expected_cash==[r for r in cashrows if r['source_type'].startswith(side+'_')],
            'Exact settlement plan could not be reproduced')
        converted,stats=subledger(age,pricing,fx,side,original,ih,il,planrows,cash,rates,ids)
        for t,rows in converted.items():
            save(side+'_'+t,rows)
        require({k:D(v) for k,v in stats['closing_invoice_balance_by_currency'].items()}==
                {k:D(v) for k,v in s['results'][side]['closing_invoice_balance_by_currency'].items()},
                'Materialised closing balances differ from stage 120')
        sr[side]=stats
    require(len(files)==22 and sum(v['foreign_cash_documents'] for v in sr.values())==len(cash)
        and all(age.sha(path)==h for path,h in hashes.items()),'Output coverage or immutable input check failed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cp],
        pricing_plan_sha256=hashes[pp],subledger_plan_sha256=hashes[sp],
        pricing_plan_path=p['plan_path'],subledger_plan_path=s['plan_path'],
        plan_path=str(out.relative_to(root)),table_count=len(files),row_counts=row_counts,
        total_rows=sum(row_counts.values()),commercial_results=cr,subledger_results=sr,
        foreign_bank_ids=ids,bank_accounts=len(ba),accounts=len(ac),
        planned_additional_opening_funding_gbp=s['additional_gbp_bank_opening_funding'],
        proposed_opening_cash_gbp=sum((D(r['opening_balance']) for r in ba if r['currency_code']=='GBP'),ZERO),
        foreign_cash_documents=len(cash),exact_plan_reproduced=True,source_document_ids_preserved=True,
        zero_source_records_removed=True,sha256=files,baseline_unchanged=True,
        commercial_csv_integration_complete=True,subledger_csv_integration_complete=True,
        bank_master_candidate_complete=True,bank_funding_final=False,fx_integration_complete=False,
        ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope='22 isolated candidate CSVs: commercial pricing, exact source/application/refund amounts, independent native-currency capacity replay and proposed bank masters. Bank transactions, opening journals, inventory, FX GL and SQL not yet integrated. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7c_learning_fx_commercial_subledger_integration.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name);f.write(payload)
    try:os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    print(payload)
    print('Report:',dest)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',choices=['learning'],default='learning')
    parser.add_argument('--root',type=Path,default=Path.cwd())
    run(parser.parse_args().root.resolve())


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
