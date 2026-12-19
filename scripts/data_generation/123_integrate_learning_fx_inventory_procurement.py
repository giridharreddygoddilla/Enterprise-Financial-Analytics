"""Phase 09L7E: GBP weighted-average inventory and supplier invoice posting bridge.

Reprice receipt costs using the immutable order-date EUR/USD price and rate.
Replay baseline and candidate by movement ID/chronology. Keep quantities,
order and receipt identities, and operational events unchanged. Match invoice
quantities only against received stock, and separate carrying cost, recoverable
VAT, payable and purchase-price variance. Isolated candidate CSVs only.
"""
import argparse
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)


def module(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def require(ok,message):
    if not ok:
        raise ValueError(message)


def q(v,n=2):
    return v.quantize(D(1).scaleb(-n),rounding=ROUND_HALF_UP)


def index(rows,key):
    if isinstance(key,str):
        keyfun=lambda r:r[key]
    else:
        keyfun=key
    result={keyfun(r):r for r in rows}
    require(len(result)==len(rows),'Duplicate key')
    return result


def pos(r):
    return r['product_id'],r['warehouse_id']


def equal_money(a,b,keys):
    return all(D(a[k])==D(b[k]) for k in keys)


def reprice_receipts(receipts,old_items,old_heads,items,heads):
    """Order-date GBP historical cost, not invoice-date or closing FX."""
    oi=index(old_items,'purchase_order_item_id')
    oh=index(old_heads,'purchase_order_id')
    ni=index(items,'purchase_order_item_id')
    nh=index(heads,'purchase_order_id')
    require(set(oi)==set(ni) and set(oh)==set(nh),'Procurement identity changed')
    seen=set()
    quantities=Counter()
    result=[]
    foreign=0
    for r in receipts:
        lid=r['purchase_order_item_id']
        key=(lid,r['receipt_at'])
        require(key not in seen,'Duplicate receipt event')
        seen.add(key)
        a,b=oi[lid],ni[lid]
        h,p=oh[a['purchase_order_id']],nh[b['purchase_order_id']]
        z=D(r['quantity'])
        require(a['purchase_order_id']==b['purchase_order_id']==r['purchase_order_id']
            and a['product_id']==b['product_id']==r['product_id']
            and h['warehouse_id']==p['warehouse_id']==r['warehouse_id']
            and h['order_date']==p['order_date']<=r['receipt_at']
            and h['supplier_id']==p['supplier_id'] and h['branch_id']==p['branch_id']
            and D(a['quantity_ordered'])==D(b['quantity_ordered'])
            and D(a['quantity_received'])==D(b['quantity_received'])
            and D(a['discount_amount'])==D(b['discount_amount'])==0
            and h['currency_code']=='GBP' and D(h['exchange_rate_to_gbp'])==1
            and p['currency_code'] in ('GBP','EUR','USD') and D(p['exchange_rate_to_gbp'])>0
            and z>0,'Receipt order identity/valuation policy mismatch '+lid)
        require(D(r['unit_cost_gbp'])==D(a['unit_cost']) and
                D(r['receipt_value_gbp'])==q(z*D(a['unit_cost'])),'Original receipt cost mismatch '+lid)
        cost=q(D(b['unit_cost'])*D(p['exchange_rate_to_gbp']),4)
        require(cost>=0,'Negative receipt cost')
        if p['currency_code']=='GBP':
            require(D(p['exchange_rate_to_gbp'])==1 and cost==D(a['unit_cost']),
                    'Unplanned GBP receipt repricing')
        x=r.copy()
        x.update(unit_cost_gbp=str(cost),receipt_value_gbp=str(q(z*cost)))
        result.append(x)
        quantities[lid]+=z
        foreign+=p['currency_code']!='GBP'
    require(all(quantities[k]==D(r['quantity_received'])<=D(r['quantity_ordered'])
                for k,r in ni.items()),'Receipt quantities differ from purchase orders')
    return result,foreign


def inventory_replay(moves,balances,opening_moves,opening_balances,receipts,new_receipts,
                     fulfilments,sales_items,sales_heads,warehouses,products):
    """Dual exact WAC replay; every receipt and fulfilment linked to its source."""
    original_open=index(opening_moves,'inventory_movement_id')
    original_pos=index(opening_balances,pos)
    require(set(original_pos)=={pos(r) for r in opening_moves},'Opening position coverage mismatch')
    ri=index(receipts,lambda r:(r['purchase_order_item_id'],r['receipt_at']))
    rn=index(new_receipts,lambda r:(r['purchase_order_item_id'],r['receipt_at']))
    require(set(ri)==set(rn),'Receipt identity changed')
    si=index(sales_items,'sales_order_item_id')
    sh=index(sales_heads,'sales_order_id')
    sectors=index(warehouses,'warehouse_id')
    prod=index(products,'product_id')
    fi=index(fulfilments,lambda r:(r['sales_order_item_id'],r['fulfilment_at']))
    sold=Counter()
    for r in fulfilments:
        item=si[r['sales_order_item_id']]
        head=sh[item['sales_order_id']]
        require(r['sales_order_id']==item['sales_order_id']
            and pos(r)==pos(item) and r['fulfilment_at']>=head['order_date']
            and D(r['quantity'])>0,'Fulfilment order linkage')
        sold[item['sales_order_item_id']]+=D(r['quantity'])
    require(all(sold[k]==D(r['quantity_fulfilled'])<=D(r['quantity_ordered']) for k,r in si.items()),
            'Sales fulfilment coverage mismatch')
    index(moves,'inventory_movement_id')
    stock={}
    last={}
    oldtot=Counter()
    newtot=Counter()
    units=Counter()
    changed=Counter()
    movement_counts=Counter()
    before_events=[]
    after_events=[]
    revised=[]
    used_open=set();used_receipts=set();used_sales=set()
    previous=None
    for original in sorted(moves,key=lambda r:int(r['inventory_movement_id'])):
        r=original.copy()
        mid=r['inventory_movement_id']
        k=pos(r)
        kind=r['movement_type']
        stamp=r['movement_date']
        z=D(r['quantity_change'])
        movement_counts[kind]+=1
        require(k[0] in prod and k[1] in sectors and z!=0,'Invalid stock movement '+mid)
        a,v,w=stock.get(k,(ZERO,ZERO,ZERO))
        if kind=='OPENING_BALANCE':
            require(previous is None and k not in stock and mid in original_open and mid not in used_open
                and all(r.get(field)==value for field,value in original_open[mid].items()),
                'Opening movement identity mismatch '+mid)
            ob=original_pos[k]
            oldvalue=newvalue=D(r['total_cost_gbp'])
            require(z>0 and oldvalue>=0 and D(ob['quantity_on_hand'])==z
                and D(ob['inventory_value_gbp'])==oldvalue and
                D(ob['average_unit_cost_gbp'])==q(oldvalue/z,4),'Opening valuation mismatch')
            used_open.add(mid)
            bucket='opening'
        else:
            require(kind in ('PURCHASE_RECEIPT','SALES_ISSUE'),'Unsupported movement type '+kind)
            receipt=kind=='PURCHASE_RECEIPT'
            lid=r['purchase_order_item_id' if receipt else 'sales_order_item_id']
            order=(stamp,0 if receipt else 1,int(lid))
            require(previous is None or previous<=order,'Movement sequence is not chronological')
            previous=order
            key=lid,stamp
            if receipt:
                e=ri[key];n=rn[key]
                require(key not in used_receipts and z>0 and pos(e)==k and D(e['quantity'])==z
                    and e['performed_by_employee_id']==r['performed_by_employee_id'],'Receipt movement linkage '+mid)
                used_receipts.add(key)
                oldvalue=D(e['receipt_value_gbp'])
                newvalue=D(n['receipt_value_gbp'])
                bucket='receipts';dr,cr='1300','2500'
            else:
                e=fi[key]
                require(key not in used_sales and ZERO<-z<=a and pos(e)==k and D(e['quantity'])==-z
                    and e['performed_by_employee_id']==r['performed_by_employee_id'],'Sales issue linkage or negative stock '+mid)
                used_sales.add(key)
                oldvalue=-(v if -z==a else q(v*(-z)/a))
                newvalue=-(w if -z==a else q(w*(-z)/a))
                bucket='cogs';dr,cr='5100','1300'
            require(D(r['unit_cost_gbp'])==q(abs(oldvalue/z),4)
                and D(r['average_cost_before_gbp'])==(q(v/a,4) if a else ZERO),'Original WAC unit/before mismatch '+mid)
            event=dict(posting_event_key='INVENTORY:'+mid,inventory_movement_id=mid,
                posting_date=stamp[:10],branch_id=sectors[k[1]]['branch_id'],warehouse_id=k[1],product_id=k[0],
                debit_account_code=dr,credit_account_code=cr)
            if oldvalue:
                before_events.append(dict(event,amount_gbp=str(abs(oldvalue))))
            if newvalue:
                after_events.append(dict(event,amount_gbp=str(abs(newvalue))))
            # Current generator stores movement unit price as rounded extended
            # carrying value / quantity, not the unrounded order unit cost.
            r.update(total_cost_gbp=str(newvalue),unit_cost_gbp=str(q(abs(newvalue/z),4)),
                average_cost_before_gbp=str(q(w/a,4) if a else ZERO))
        aq,av,aw=a+z,v+oldvalue,w+newvalue
        require(aq>=0 and av>=0 and aw>=0 and (aq!=0 or av==aw==0),'Invalid carrying state '+mid)
        require(D(original['quantity_before'])==a and D(original['total_cost_gbp'])==oldvalue
            and D(original['average_cost_after_gbp'])==(q(av/aq,4) if aq else ZERO),
            'Original inventory replay differs '+mid)
        if kind!='OPENING_BALANCE':
            r['average_cost_after_gbp']=str(q(aw/aq,4) if aq else ZERO)
        stock[k]=(aq,av,aw)
        last[k]=stamp
        oldtot[bucket]+=abs(oldvalue)
        newtot[bucket]+=abs(newvalue)
        units[bucket]+=abs(z)
        if r!=original:
            # Track economically changed amounts, not mere decimal formatting.
            changed[bucket]+=any(D(r[col])!=D(original[col]) for col in
                ('total_cost_gbp','unit_cost_gbp','average_cost_before_gbp','average_cost_after_gbp'))
        revised.append(r)
    require(used_open==set(original_open) and used_receipts==set(ri) and used_sales==set(fi),
            'Incomplete movement/source coverage')
    oldpos=index(balances,pos)
    require(set(stock)==set(oldpos),'Closing stock coverage differs')
    newbalances=[]
    for original in balances:
        r=original.copy()
        k=pos(r)
        a,v,w=stock[k]
        require(D(r['quantity_on_hand'])==a and D(r['inventory_value_gbp'])==v
            and D(r['average_unit_cost_gbp'])==(q(v/a,4) if a else ZERO)
            and r['last_movement_at']==last[k],'Original closing inventory mismatch '+str(k))
        r.update(inventory_value_gbp=str(w),average_unit_cost_gbp=str(q(w/a,4) if a else ZERO))
        newbalances.append(r)
    closing_units=sum(a for a,v,w in stock.values())
    def summary(tot,i):
        closing=sum(r[i] for r in stock.values())
        require(closing==tot['opening']+tot['receipts']-tot['cogs'] and
            closing_units==units['opening']+units['receipts']-units['cogs'],'Inventory bridge mismatch')
        return dict(opening_gbp=tot['opening'],receipts_gbp=tot['receipts'],cogs_gbp=tot['cogs'],closing_gbp=closing,
            opening_units=units['opening'],received_units=units['receipts'],issued_units=units['cogs'],
            closing_units=closing_units,value_difference_gbp=ZERO,quantity_difference=ZERO)
    before=summary(oldtot,1);after=summary(newtot,2)
    require(before['opening_gbp']==after['opening_gbp'],'Opening stock changed')
    return revised,newbalances,before_events,after_events,before,after,dict(changed),dict(movement_counts)


def procurement_bridge(receipts,headers,items,orders,order_items):
    """Chronological goods received not invoiced (GRNI) and invoice bridge."""
    heads=index(headers,'supplier_invoice_id')
    lines=index(items,'supplier_invoice_item_id')
    ph=index(orders,'purchase_order_id')
    pi=index(order_items,'purchase_order_item_id')
    groups=defaultdict(list)
    for r in lines.values():
        groups[r['supplier_invoice_id']].append(r)
    require(set(groups)==set(heads),'Invoice line coverage mismatch')
    events=[]
    for i,r in enumerate(receipts):
        events.append((r['receipt_at'][:10],0,i,r))
    for k,r in heads.items():
        require(r['accounting_date']>=r['invoice_date'],'Invalid invoice accounting date')
        events.append((r['invoice_date'][:10],1,int(k),r))
    stock=defaultdict(lambda:[ZERO,ZERO])
    tot=Counter()
    out=[]
    for day,kind,_,r in sorted(events,key=lambda e:e[:3]):
        if kind==0:
            k=r['purchase_order_item_id']
            z,v=D(r['quantity']),D(r['receipt_value_gbp'])
            require(z>0 and v>=0,'Invalid receipt')
            stock[k][0]+=z;stock[k][1]+=v
            tot['received']+=z;tot['receipts']+=v
            continue
        p=r;k=p['supplier_invoice_id']
        order=ph[p['purchase_order_id']]
        require(p['currency_code']==order['currency_code'] and p['supplier_id']==order['supplier_id']
                and p['branch_id']==order['branch_id'],'Supplier invoice/order mismatch '+k)
        gross=discount=tax=matched=billed=ZERO
        for l in groups[k]:
            lid=l['purchase_order_item_id']
            item=pi[lid]
            require(item['purchase_order_id']==p['purchase_order_id'] and item['product_id']==l['product_id']
                and D(item['unit_cost'])==D(l['unit_cost']),'Invoice/order line mismatch '+k)
            a,v=stock[lid];z=D(l['quantity'])
            require(ZERO<z<=a,'Invoice exceeds receipts available by invoice date '+lid)
            cost=v if z==a else q(v*z/a)
            stock[lid]=[a-z,v-cost]
            g=q(z*D(l['unit_cost']));d=D(l['discount_amount']);t=D(l['tax_amount'])
            require(ZERO<=d<=g and t==q((g-d)*D(l['tax_rate_applied'])/100)==D(l['recoverable_tax_amount']),
                    'Invoice line tax or price mismatch '+k)
            matched+=cost;billed+=z;gross+=g;discount+=d;tax+=t
        require((gross,discount,tax)==tuple(D(p[name]) for name in ('subtotal_amount','discount_amount','tax_amount'))
                and D(p['shipping_amount'])==0,'Supplier invoice header/shipping mismatch '+k)
        rate=D(p['exchange_rate_to_gbp'])
        require(rate>0,'Invalid invoice rate')
        payable=q((gross-discount+tax)*rate)
        vat=q(tax*rate)
        variance=payable-vat-matched
        require(payable>0 and matched+vat+variance==payable,'Supplier posting imbalance '+k)
        out.append(dict(supplier_invoice_id=k,posting_date=p['accounting_date'],branch_id=p['branch_id'],
            supplier_id=p['supplier_id'],currency_code=p['currency_code'],grni_gbp=str(matched),
            vat_gbp=str(vat),payable_gbp=str(payable),purchase_variance_gbp=str(variance)))
        tot.update(matched=matched,vat=vat,payable=payable,variance=variance,billed=billed)
        tot['foreign_invoices']+=p['currency_code']!='GBP'
    close=sum(v for a,v in stock.values())
    remaining=sum(a for a,v in stock.values())
    require(all(a>=0 and v>=0 and (a!=0 or v==0) for a,v in stock.values()) and
        len(out)==len(heads) and tot['receipts']==tot['matched']+close and
        tot['received']==tot['billed']+remaining and
        tot['matched']+tot['vat']+tot['variance']==tot['payable'],'GRNI bridge reconciliation failed')
    return out,dict(receipts_gbp=tot['receipts'],matched_grni_gbp=tot['matched'],closing_grni_gbp=close,
        vat_gbp=tot['vat'],payable_gbp=tot['payable'],purchase_variance_gbp=tot['variance'],
        received_units=tot['received'],invoiced_units=tot['billed'],uninvoiced_units=remaining,
        foreign_invoices=tot['foreign_invoices'],difference_gbp=ZERO)


def validate_events(actual,expected,key,monetary):
    ai=index(actual,key);ei=index(expected,key)
    require(set(ai)==set(ei),'Baseline accounting event coverage differs '+key)
    for k,e in ei.items():
        r=ai[k]
        require(all((D(r[f])==D(v) if f in monetary else r[f]==v) for f,v in e.items()),
                'Baseline accounting event mismatch '+k)


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    commercial=module(scripts/'121_integrate_learning_fx_commercial_subledgers.py','stage121')
    reports=root/'reports'
    bp=reports/'phase09l6z_learning_ageing_financial_integration.json'
    pp=reports/'phase09l7a_learning_fx_pricing_plan.json'
    sp=reports/'phase09l7b_learning_fx_subledger_cashflow_plan.json'
    cp=reports/'phase09l7c_learning_fx_commercial_subledger_integration.json'
    kp=reports/'phase09l7d_learning_fx_bank_integration.json'
    hashes={p:age.sha(p) for p in (bp,pp,sp,cp,kp)}
    b,p,s,c,bank=(age.load(f) for f in (bp,pp,sp,cp,kp))
    require(all(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256'] and not r['database_loaded']
        for r in (b,p,s,c,bank)) and b['gbp_financial_integration_complete']
        and c['commercial_csv_integration_complete'] and c['subledger_csv_integration_complete']
        and bank['bank_cash_replay_pass'] and bank['opening_funding_reconciled'] and bank['bank_funding_final']
        and bank['baseline_unchanged'] and bank['frozen_transfers_preserved']
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]==c['pricing_plan_sha256']
        and c['subledger_plan_sha256']==hashes[sp]==bank['subledger_plan_sha256']
        and bank['commercial_integration_sha256']==hashes[cp]
        and bank['commercial_workspace']==c['plan_path']
        and bank['subledger_plan_path']==c['subledger_plan_path']==s['plan_path']
        and c['pricing_plan_path']==p['plan_path']==s['pricing_plan_path'],'FX dependency chain failed')
    cal=(root/'data/calibration/learning').resolve()
    w=(root/b['workspace']).resolve()
    require(w.parent==cal and w.name.startswith('ageing_financial_learning_'),'Unsafe GBP baseline')
    def gate(r,prefix,count):
        path=(root/r['plan_path']).resolve()
        require(path.parent==cal and path.name.startswith(prefix) and r==age.load(path/'manifest.json')
            and len(r['sha256'])==count,'Incorrect plan manifest')
        hashes[path/'manifest.json']=age.sha(path/'manifest.json')
        for name,h in r['sha256'].items():
            f=(path/name).resolve()
            require(f.parent==path and age.sha(f)==h,'Plan checksum mismatch '+name)
            hashes[f]=h
        return path
    gate(p,'fx_learning_pricing_',8)
    gate(s,'fx_learning_subledger_',4)
    cd=gate(c,'fx_learning_commercial_',22)
    gate(bank,'fx_learning_bank_',3)
    base=w/'data/generated/learning'
    mp=base/'canonical_dataset_manifest.json'; cfgp=w/'config/learning.json'
    hashes.update({mp:age.sha(mp),cfgp:age.sha(cfgp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
        hashes[cfgp]==b['configuration_sha256']==p['configuration_sha256']==c['configuration_sha256']==bank['configuration_sha256'],
        'Baseline manifest/configuration changed')
    m,cfg=age.load(mp),age.load(cfgp)
    require(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and
        m['table_count']==len(m['tables'])==53 and m['total_rows']==b['total_rows'],'Baseline manifest coverage')
    paths={};counts={};up={}
    for t in m['tables']:
        f=(w/t['path']).resolve()
        require(f.is_relative_to(base) and t['table'] not in paths and age.sha(f)==t['sha256'],
            'Baseline CSV changed '+t['table'])
        paths[t['table']]=f;counts[t['table']]=t['rows'];hashes[f]=t['sha256']
    require(sum(counts.values())==m['total_rows'],'Baseline row total mismatch')
    for folder,digest in m['upstream_manifest_sha256'].items():
        f=(base/folder/'manifest.json').resolve()
        require(f.is_relative_to(base) and age.sha(f)==digest,'Upstream manifest changed')
        hashes[f]=digest;up[folder]=age.load(f)
    def old_table(n):
        data=list(age.rows(paths[n]))
        require(len(data)==counts[n],'Baseline row count mismatch '+n)
        return data
    def new_table(n):
        data=list(age.rows(cd/(n+'.csv')))
        require(len(data)==c['row_counts'][n],'Candidate row count mismatch '+n)
        return data
    def aux(folder,name,opening=False):
        f=(base/folder/(name+'.csv')).resolve()
        manifest=up[folder]
        digest=manifest['sha256'][name] if opening else manifest[name+'_sha256']
        count=manifest['rows'][name] if opening else manifest[name]
        require(f.is_relative_to(base) and age.sha(f)==digest,'Auxiliary evidence checksum mismatch '+name)
        hashes[f]=digest
        data=list(age.rows(f))
        require(len(data)==count,'Auxiliary evidence count mismatch '+name)
        return data
    receipts=aux('procurement','receipt_events')
    fulfilments=aux('sales','fulfilment_events')
    opening_moves=aux('opening_balances','inventory_movements',True)
    opening_balances=aux('opening_balances','inventory_balances',True)
    oldevents=aux('inventory','inventory_accounting_events')
    oldheads=old_table('purchase_orders');olditems=old_table('purchase_order_items')
    heads=new_table('purchase_orders');items=new_table('purchase_order_items')
    newreceipts,foreign_receipts=reprice_receipts(receipts,olditems,oldheads,items,heads)
    print('Replaying',counts['inventory_movements'],'inventory movements...',flush=True)
    moves,balances,be,ae,before,after,changed,move_counts=inventory_replay(
        old_table('inventory_movements'),old_table('inventory_balances'),opening_moves,opening_balances,
        receipts,newreceipts,fulfilments,old_table('sales_order_items'),old_table('sales_orders'),
        old_table('warehouses'),old_table('products'))
    require(equal_money(before,up['inventory']['inventory_reconciliation'],before.keys())
        and before['opening_gbp']==D(b['opening_summary']['opening_inventory_gbp'])
        ==D(bank['opening_funding']['after']['opening_inventory_gbp']),'Certified original inventory totals differ')
    validate_events(oldevents,be,'posting_event_key',{'amount_gbp'})
    require(set(r['posting_event_key'] for r in be)==set(r['posting_event_key'] for r in ae),
        'Inventory event coverage changed; zero-valued event requires review')
    print('Reconciling',counts['supplier_invoices'],'supplier invoices against received goods...',flush=True)
    oldinvoice=old_table('supplier_invoices');oldinvitems=old_table('supplier_invoice_items')
    oldbridge,oldrec=procurement_bridge(receipts,oldinvoice,oldinvitems,oldheads,olditems)
    bridge,rec=procurement_bridge(newreceipts,new_table('supplier_invoices'),
                                 new_table('supplier_invoice_items'),heads,items)
    old_manifest=up['supplier_invoices']['invoice_reconciliation']
    require(equal_money(oldrec,old_manifest,('receipts_gbp','matched_grni_gbp','closing_grni_gbp',
        'payable_gbp','received_units','invoiced_units','uninvoiced_units','difference_gbp'))
        and oldrec['vat_gbp']==D(old_manifest['recoverable_vat_gbp']) and oldrec['purchase_variance_gbp']==0,
        'Original supplier invoice evidence mismatch')
    original_invoice_events=aux('supplier_invoices','supplier_invoice_accounting_events')
    expected_events=[dict(posting_event_key='SUPPLIER_INVOICE:'+r['supplier_invoice_id'],
        supplier_invoice_id=r['supplier_invoice_id'],posting_date=r['posting_date'],branch_id=r['branch_id'],
        supplier_id=r['supplier_id'],grni_gbp=r['grni_gbp'],vat_gbp=r['vat_gbp'],payable_gbp=r['payable_gbp'])
        for r in oldbridge]
    validate_events(original_invoice_events,expected_events,'posting_event_key',{'grni_gbp','vat_gbp','payable_gbp'})
    # Original canonical GL evidence: prove the reconciled baseline, not the
    # new FX candidate, against the original inventory and GRNI control accounts.
    codes={r['account_id']:r['account_code'] for r in old_table('accounts')}
    gl=Counter()
    for l in age.rows(paths['journal_entry_lines']):
        code=codes[l['account_id']]
        if code in ('1300','5100','2500'):
            gl[code]+=D(l['debit_amount_gbp'])-D(l['credit_amount_gbp'])
    require(gl['1300']==before['closing_gbp'] and gl['5100']==before['cogs_gbp']
        and -gl['2500']==oldrec['closing_grni_gbp'],'Original GL investment/COGS/GRNI mismatch')
    require(rec['receipts_gbp']==after['receipts_gbp'] and rec['received_units']==after['received_units']
        and equal_money(rec,oldrec,('received_units','invoiced_units','uninvoiced_units'))
        and rec['foreign_invoices']==c['commercial_results']['supplier_invoice']['foreign_headers'],
        'FX procurement and inventory bridge mismatch')
    require(len(moves)==counts['inventory_movements'] and len(balances)==counts['inventory_balances']
        and len(newreceipts)==len(receipts) and len(bridge)==counts['supplier_invoices'],'Candidate row count mismatch')
    out=Path(tempfile.mkdtemp(prefix='fx_learning_inventory_',dir=cal))
    print('Candidate workspace:',out,flush=True)
    files={};row_counts={}
    for name,rows in [('inventory_movements',moves),('inventory_balances',balances),
            ('receipt_events',newreceipts),('inventory_accounting_events',ae),
            ('supplier_invoice_posting_bridge',bridge)]:
        f=out/(name+'.csv');commercial.write_csv(f,rows)
        check=list(age.rows(f))
        require(len(check)==len(rows) and all(all(x.get(k,r'\N')==v for k,v in r.items()) for x,r in zip(check,rows)),
            'Candidate readback mismatch '+name)
        files[f.name]=age.sha(f);row_counts[name]=len(rows)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],
        plan_path=str(out.relative_to(root)),table_count=2,evidence_file_count=3,file_count=len(files),
        row_counts=row_counts,movement_count=len(moves),balance_count=len(balances),receipt_count=len(receipts),
        foreign_receipt_events=foreign_receipts,inventory_event_count=len(ae),supplier_invoice_count=len(bridge),
        movement_counts=move_counts,changed_movements_by_type=changed,
        baseline_inventory_reconciliation=before,inventory_reconciliation=after,
        inventory_change_gbp={k:after[k]-before[k] for k in ('opening_gbp','receipts_gbp','cogs_gbp','closing_gbp')},
        baseline_procurement_reconciliation=oldrec,reconciliation=rec,
        procurement_change_gbp={k:rec[k]-oldrec[k] for k in ('receipts_gbp','matched_grni_gbp','closing_grni_gbp','vat_gbp','payable_gbp','purchase_variance_gbp')},
        original_gl_controls_verified=True,chronological_inventory_replay_pass=True,
        stock_quantities_preserved=True,receipt_and_fulfilment_ids_preserved=True,
        chronological_grni_reconciliation_pass=True,inventory_csv_integration_complete=True,
        procurement_bridge_complete=True,sha256=files,baseline_unchanged=True,
        fx_integration_complete=False,ageing_realism_approved=b['ageing_realism_approved'],
        capital_calibrated=False,learning_generation_ready=False,database_loaded=False,
        scope='Two candidate inventory tables and three evidence CSVs. Receipt-date quantities preserved; historical order-date GBP acquisition cost, functional GBP weighted-average inventory, chronological received-not-invoiced match, recoverable VAT, payable and purchase-price variance bridge. Original GBP GL reconciled; candidate FX GL, realised/unrealised FX and SQL pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7e_learning_fx_inventory_procurement.json'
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
