"""Generate GBP invoices from actual fulfilled sales quantities."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict,Counter
from datetime import date,timedelta
from decimal import Decimal as D
from pathlib import Path
from generators.common import rounded,provenance
from generators.configuration import load_config
from generators.schema_contract import Schema

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def require(ok,msg):
    if not ok:raise ValueError(msg)
def build(cfg,m):
    customers={r['customer_id']:r for r in m['customers']}; orders={r['sales_order_id']:r for r in m['sales_orders']}; lines={r['sales_order_item_id']:r for r in m['sales_order_items']}; groups=defaultdict(list); seen=Counter(); cogs=D(0)
    for x in m['inventory_movements']:
        if x['movement_type']!='SALES_ISSUE':continue
        l=lines[x['sales_order_item_id']]; h=orders[l['sales_order_id']]; q=-D(x['quantity_change']); require(q>0 and x['product_id']==l['product_id'] and x['warehouse_id']==l['warehouse_id'] and x['movement_date']>=h['order_date'] and h['order_status']!='CANCELLED','Invalid issue linkage'); seen[l['sales_order_item_id']]+=q;groups[h['sales_order_id']].append((l,x,q));cogs-=D(x['total_cost_gbp'])
    require(all(seen[k]==D(l['quantity_fulfilled']) for k,l in lines.items()),'Fulfilment mismatch')
    headers=[];items=[];events=[];totals=Counter();batch=cfg['profile']+'-customer-invoices-v1'
    for oid,group in sorted(groups.items(),key=lambda a:(max(x['movement_date'] for _,x,_ in a[1]),int(a[0]))):
        h=orders[oid]; require(h['currency_code']=='GBP','Non GBP order'); day=date.fromisoformat(max(x['movement_date'] for _,x,_ in group)[:10]); require(cfg['start_date']<=day.isoformat()<=cfg['end_date'],'Invoice outside period'); terms=int(customers[h['customer_id']]['payment_terms_days']); iid=len(headers)+1; gross=disc=tax=D(0)
        # Aggregate by order line to avoid rounding discounts separately across receipts.
        for j,(lid,q) in enumerate(sorted({l['sales_order_item_id']:seen[l['sales_order_item_id']] for l,_,_ in group}.items(),key=lambda a:int(a[0])),1):
            l=lines[lid]; price=D(l['unit_price']); g=rounded(q*price); d=min(g,rounded(D(l['discount_amount'])*q/D(l['quantity_ordered']))); rate=D(l['tax_rate_applied']); t=rounded((g-d)*rate/100);gross+=g;disc+=d;tax+=t
            items.append(dict(customer_invoice_item_id=len(items)+1,customer_invoice_id=iid,line_number=j,product_id=l['product_id'],sales_order_item_id=lid,quantity=q,unit_price=price,discount_amount=d,tax_rate_id=l['tax_rate_id'],tax_rate_applied=rate,tax_amount=t))
        net=gross-disc; total=net+tax;require(total>0,'Zero invoice total');headers.append(dict(customer_invoice_id=iid,invoice_number=f'CI-{iid:09}',customer_id=h['customer_id'],branch_id=h['branch_id'],sales_order_id=oid,invoice_date=day,due_date=day+timedelta(days=terms),accounting_date=day,payment_terms_days=terms,currency_code='GBP',exchange_rate_to_gbp=D(1),subtotal_amount=gross,discount_amount=disc,shipping_amount=D(0),tax_amount=tax,document_status='DRAFT',**provenance('SYNTHETIC',batch)))
        require(h['order_type'] in ('RETAIL','WHOLESALE'),'Unknown order type')
        events.append(dict(posting_event_key=f'CUSTOMER_INVOICE:{iid}',customer_invoice_id=iid,posting_date=day,branch_id=h['branch_id'],customer_id=h['customer_id'],receivable_account_code='1200',revenue_account_code='4100' if h['order_type']=='RETAIL' else '4200',vat_account_code='2200',receivable_gbp=total,revenue_gbp=net,vat_gbp=tax));totals['gross']+=gross;totals['discount']+=disc;totals['revenue']+=net;totals['vat']+=tax;totals['receivable']+=total
    require(totals['receivable']==totals['revenue']+totals['vat'] and sum((r['quantity'] for r in items),D(0))==sum(seen.values()),'Invoice reconciliation failed')
    return headers,items,events,dict(gross_gbp=str(totals['gross']),discount_gbp=str(totals['discount']),revenue_gbp=str(totals['revenue']),vat_gbp=str(totals['vat']),receivable_gbp=str(totals['receivable']),cogs_gbp=str(cogs),gross_profit_gbp=str(totals['revenue']-cogs),invoiced_units=str(sum(seen.values())),difference_gbp='0.00')
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'customer_invoices';require(not out.exists(),'Output already exists');m={};deps={};reports={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest');require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p);reports[folder]=a
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in ['customers','sales_orders','sales_order_items','inventory_movements']:m[name]=read(f)
        for name in ['receipt_events','fulfilment_events','inventory_accounting_events']:
            if name+'_sha256' in a:require(digest(p.parent/(name+'.csv'))==a[name+'_sha256'],'Event checksum mismatch')
    heads,items,events,totals=build(cfg,m);require(D(totals['cogs_gbp'])==D(reports['inventory']['inventory_reconciliation']['cogs_gbp']) and D(totals['invoiced_units'])==D(reports['sales']['fulfilled_units']),'Upstream totals mismatch')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'customer_invoices';stage.mkdir();counts={};hashes={}
        for name,rows in [('customer_invoices',heads),('customer_invoice_items',items)]:
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'customer_invoice_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,invoice_reconciliation=totals,customer_invoice_accounting_events=len(events),customer_invoice_accounting_events_sha256=digest(f),document_status='DRAFT',database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09f1_{profile}_customer_invoices_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
