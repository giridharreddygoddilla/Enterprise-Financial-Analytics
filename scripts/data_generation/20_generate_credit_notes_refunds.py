"""GBP price adjustments after existing settlements; no physical returns."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict
from datetime import date,timedelta
from decimal import Decimal as D
from pathlib import Path
from generators.common import rounded,provenance,rng
from generators.configuration import load_config
from generators.schema_contract import Schema

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def require(ok,msg):
    if not ok:raise ValueError(msg)
def total(h):return D(h['subtotal_amount'])-D(h['discount_amount'])+D(h['shipping_amount'])+D(h['tax_amount'])
def build(cfg,m,side):
    s=side; customer=s=='customer'; r=rng(cfg['seed'],s+'-adjustments-v1'); cutoff=date.fromisoformat(cfg['end_date']); batch=cfg['profile']+'-'+s+'-adjustments-v1'; party=s+'_id'; iid=s+'_invoice_id'; pid=s+'_payment_id'; cid=s+'_credit_note_id'; lid=s+'_invoice_item_id'; price='unit_price' if customer else 'unit_cost'; order='sales_order_item_id' if customer else 'purchase_order_item_id'; control='1200' if customer else '2100'; advance='2400' if customer else '1510'; adjustment='4400' if customer else '5300'; vatcode='2200' if customer else '1400'
    accounts={x['account_id']:x['account_code'] for x in m['accounts']}; accountids={v:k for k,v in accounts.items()}; banks=defaultdict(list)
    for b in m['bank_accounts']:
        if b['currency_code']=='GBP' and b['is_active'].lower() in ('true','1'):banks[b['branch_id']].append(b)
    method=next(x['payment_method_id'] for x in m['payment_methods'] if x['method_code']=='BANK_TRANSFER')
    invoices={h[iid]:h for h in m[s+'_invoices']}; payments={h[pid]:h for h in m[s+'_payments']}; balances={k:total(h) for k,h in invoices.items()}; unused={k:D(h['amount']) for k,h in payments.items()}; last={k:date.fromisoformat(h['accounting_date']) for k,h in invoices.items()}; lines=defaultdict(list)
    for l in m[s+'_invoice_items']:lines[l[iid]].append(l)
    for a in m[s+'_payment_allocations']:
        require(a['allocation_type']=='APPLICATION','Unexpected reversal'); v=D(a['allocated_amount']); balances[a[iid]]-=v;unused[a[pid]]-=v;last[a[iid]]=max(last[a[iid]],date.fromisoformat(a['allocation_date']))
    require(min(balances.values())>=0 and min(unused.values())>=0,'Upstream overallocated')
    heads=[];items=[];alloc=[];refunds=[];events=[]; net=tax=applied=credit_refunds=payment_refunds=D(0)
    def event(kind,key,h,dt,dr,cr,amount,bank=None):
        if amount:events.append(dict(posting_event_key=f'{s.upper()}_{kind}:{key}',event_type=kind,source_id=key,posting_date=dt,branch_id=h['branch_id'],party_type=s,party_id=h[party],bank_account_id=bank or '',debit_account_code=dr,credit_account_code=cr,amount_gbp=amount))
    def refund(h,dt,v,payment=None,credit=None):
        key=len(refunds)+1;b=banks[h['branch_id']][0];code=accounts[b['account_id']];refunds.append({s+'_refund_id':key,'refund_reference':f'{s[0].upper()}RF-{key:09}',party:h[party],'branch_id':h['branch_id'],pid:payment,cid:credit,'refund_date':dt,'accounting_date':dt,'refund_reason':'Unused payment' if payment else 'Unused price adjustment credit','payment_method_id':method,'bank_account_id':b['bank_account_id'],'currency_code':'GBP','exchange_rate_to_gbp':D(1),'amount':v,'document_status':'DRAFT',**provenance('SYNTHETIC',batch)})
        event('REFUND',key,h,dt,advance if customer else code,code if customer else advance,v,b['bank_account_id'])
    # Reserve one eligible open invoice for an allocation scenario.
    eligible_open = [k for k in invoices if balances[k]>0 and last[k]<cutoff
                     and any(rounded((rounded(D(l['quantity'])*D(l[price]))-D(l['discount_amount']))*D('.1'))>0 for l in lines[k])]
    forced = min(eligible_open, key=lambda k: (last[k], int(k))) if eligible_open else None
    for k,h in invoices.items():
        selected = r.random()<cfg['assumptions']['return_order_probability']
        if not selected and k!=forced:continue
        dt=last[k]+timedelta(days=min(r.randint(1,15),(cutoff-last[k]).days) if k==forced else r.randint(1,15))
        if dt>cutoff:continue
        l=max(lines[k],key=lambda x:rounded(D(x['quantity'])*D(x[price]))-D(x['discount_amount'])); original=rounded(D(l['quantity'])*D(l[price]))-D(l['discount_amount']); n=rounded(original*D('.1')); t=rounded(n*D(l['tax_rate_applied'])/100); v=n+t
        if n<=0 or t>D(l['tax_amount']):continue
        key=len(heads)+1; heads.append({cid:key,'credit_note_number':f'{s[0].upper()}CN-{key:09}',party:h[party],'branch_id':h['branch_id'],iid:k,'credit_note_date':dt,'accounting_date':dt,'credit_reason':'Price adjustment','currency_code':'GBP','exchange_rate_to_gbp':D(1),'subtotal_amount':n,'discount_amount':D(0),'shipping_amount':D(0),'tax_amount':t,'document_status':'DRAFT',**provenance('SYNTHETIC',batch)})
        item={s+'_credit_note_item_id':key,cid:key,'line_number':1,'product_id':l['product_id'],order:l[order],'quantity':D(1),price:n,'discount_amount':D(0),'tax_rate_id':l['tax_rate_id'],'tax_rate_applied':D(l['tax_rate_applied']),'tax_amount':t,lid:l[lid],'credit_reason':'PRICE_ADJUSTMENT'}
        if not customer:item.update(account_id=accountids[adjustment],recoverable_tax_amount=t)
        items.append(item);net+=n;tax+=t
        # Recognise unused credit in advance control, then apply against invoice.
        event('CREDIT_NET',key,h,dt,adjustment if customer else advance,advance if customer else adjustment,n)
        event('CREDIT_VAT',key,h,dt,vatcode if customer else advance,advance if customer else vatcode,t)
        a=min(v,balances[k]);balances[k]-=a;applied+=a
        if a:
            aid=len(alloc)+1;alloc.append({s+'_credit_note_allocation_id':aid,'allocation_reference':f'{s[0].upper()}CA-{aid:09}',cid:key,iid:k,party:h[party],'currency_code':'GBP','allocation_date':dt,'allocation_type':'APPLICATION','allocated_amount':a});event('CREDIT_ALLOCATION',aid,h,dt,advance if customer else control,control if customer else advance,a)
        if v>a and dt+timedelta(days=1)<=cutoff and r.random()<.7:refund(h,dt+timedelta(days=1),v-a,credit=key);credit_refunds+=v-a
    for k,h in payments.items():
        dt=date.fromisoformat(h['accounting_date'])+timedelta(days=7)
        if unused[k]>0 and dt<=cutoff:refund(h,dt,unused[k],payment=k);payment_refunds+=unused[k]
    outstanding=sum(balances.values(),D(0)); initial=sum(map(total,invoices.values()),D(0))-sum((D(a['allocated_amount']) for a in m[s+'_payment_allocations']),D(0)); remaining=sum(unused.values(),D(0))-payment_refunds+net+tax-applied-credit_refunds
    require(initial-applied==outstanding and remaining>=0,'Adjustment reconciliation failed')
    return dict(zip([s+'_credit_notes',s+'_credit_note_items',s+'_credit_note_allocations',s+'_refunds'],[heads,items,alloc,refunds])),events,{k:str(v) for k,v in dict(opening_outstanding_gbp=initial,credit_net_gbp=net,credit_vat_gbp=tax,credit_allocated_gbp=applied,credit_refunds_gbp=credit_refunds,payment_refunds_gbp=payment_refunds,closing_outstanding_gbp=outstanding,closing_advance_control_gbp=remaining,difference_gbp=initial-applied-outstanding).items()}

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'credit_notes_refunds';require(not out.exists(),'Output already exists');m={};deps={}
    wanted=['accounts','bank_accounts','payment_methods']+[s+'_'+t for s in ('customer','supplier') for t in ('invoices','invoice_items','payments','payment_allocations')]
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory','customer_invoices','customer_payments','supplier_invoices','supplier_payments']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest');require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p)
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in wanted:m[name]=read(f)
        for name,h in a.items():
            if name.endswith('_sha256') and isinstance(h,str) and (p.parent/(name[:-7]+'.csv')).exists():require(digest(p.parent/(name[:-7]+'.csv'))==h,'Event checksum mismatch')
    tables={};events=[];totals={}
    for s in ('customer','supplier'):
        t,e,v=build(cfg,m,s);tables.update(t);events.extend(e);totals[s]=v
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();counts={};hashes={}
        for name,rows in tables.items():
            require(bool(rows),'No rows generated for '+name+'; review sampling before proceeding');f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'credit_refund_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        require(len({e['posting_event_key'] for e in events})==len(events),'Duplicate event')
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,adjustment_reconciliation=totals,credit_refund_accounting_events=len(events),credit_refund_accounting_events_sha256=digest(f),document_status='DRAFT',allocations_require_posted_parents=True,physical_returns=False,controlled_open_invoice_sampling=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09f5_{profile}_credit_notes_refunds_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
