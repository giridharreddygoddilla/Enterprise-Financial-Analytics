"""Generate GBP supplier invoices from actual goods receipts."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict,Counter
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
def build(cfg,m):
    orders={r['purchase_order_id']:r for r in m['purchase_orders']}; lines={r['purchase_order_item_id']:r for r in m['purchase_order_items']}; groups=defaultdict(list); seen=Counter(); receipts=D(0)
    account=next(r for r in m['accounts'] if r['account_code']=='2500'); require(str(account['is_postable']).lower() in ('true','t') and str(account['is_active']).lower() in ('true','t'),'GRNI account unavailable')
    for x in m['inventory_movements']:
        if x['movement_type']!='PURCHASE_RECEIPT':continue
        l=lines[x['purchase_order_item_id']]; h=orders[l['purchase_order_id']]; q=D(x['quantity_change']); value=D(x['total_cost_gbp'])
        require(q>0 and x['product_id']==l['product_id'] and x['warehouse_id']==h['warehouse_id'] and x['movement_date']>=h['order_date'] and h['purchase_status']!='CANCELLED' and h['currency_code']=='GBP','Invalid receipt linkage')
        require(value==rounded(q*D(l['unit_cost'])) and D(l['discount_amount'])==0,'Receipt price mismatch')
        seen[l['purchase_order_item_id']]+=q; groups[h['purchase_order_id']].append((l,x,q,value)); receipts+=value
    require(all(seen[k]==D(l['quantity_received']) and seen[k]<=D(l['quantity_ordered']) for k,l in lines.items()),'Receipt quantity mismatch')
    random=rng(cfg['seed'],'supplier-invoice-timing'); headers=[];items=[];events=[]; totals=Counter(); batch=cfg['profile']+'-supplier-invoices-v1'; pending=0
    for oid,group in sorted(groups.items(),key=lambda a:(max(x['movement_date'] for _,x,_,_ in a[1]),int(a[0]))):
        h=orders[oid]; day=date.fromisoformat(max(x['movement_date'] for _,x,_,_ in group)[:10])+timedelta(days=random.randint(0,30))
        if day.isoformat()>cfg['end_date']:pending+=1;continue
        require(day.isoformat()>=cfg['start_date'],'Invoice outside period'); terms=int(h['payment_terms_days']); iid=len(headers)+1; gross=tax=D(0)
        for j,(l,x,q,value) in enumerate(sorted(group,key=lambda a:int(a[1]['inventory_movement_id'])),1):
            rate=D(l['tax_rate_applied']); t=rounded(value*rate/100);gross+=value;tax+=t;totals['units']+=q
            items.append(dict(supplier_invoice_item_id=len(items)+1,supplier_invoice_id=iid,line_number=j,product_id=l['product_id'],purchase_order_item_id=l['purchase_order_item_id'],quantity=q,unit_cost=D(l['unit_cost']),discount_amount=D(0),tax_rate_id=l['tax_rate_id'],tax_rate_applied=rate,tax_amount=t,account_id=account['account_id'],recoverable_tax_amount=t))
        total=gross+tax;require(total>0,'Zero invoice total');headers.append(dict(supplier_invoice_id=iid,invoice_number=f'SI-{iid:09}',supplier_id=h['supplier_id'],branch_id=h['branch_id'],purchase_order_id=oid,invoice_date=day,due_date=day+timedelta(days=terms),accounting_date=day,payment_terms_days=terms,currency_code='GBP',exchange_rate_to_gbp=D(1),subtotal_amount=gross,discount_amount=D(0),shipping_amount=D(0),tax_amount=tax,document_status='DRAFT',**provenance('SYNTHETIC',batch)))
        events.append(dict(posting_event_key=f'SUPPLIER_INVOICE:{iid}',supplier_invoice_id=iid,posting_date=day,branch_id=h['branch_id'],supplier_id=h['supplier_id'],grni_account_code='2500',vat_account_code='1400',payable_account_code='2100',grni_gbp=gross,vat_gbp=tax,payable_gbp=total));totals['gross']+=gross;totals['vat']+=tax;totals['payable']+=total
    # Independently aggregate invoice lines and verify matched cost and quantities.
    matched=sum((rounded(r['quantity']*r['unit_cost']) for r in items),D(0)); vat=sum((r['tax_amount'] for r in items),D(0)); billed=Counter()
    for r in items:billed[r['purchase_order_item_id']]+=r['quantity']
    require(all(q<=seen[k] for k,q in billed.items()) and matched==totals['gross'] and vat==totals['vat'] and matched+vat==totals['payable'] and matched<=receipts,'Invoice reconciliation failed')
    return headers,items,events,dict(receipts_gbp=str(receipts),matched_grni_gbp=str(matched),closing_grni_gbp=str(receipts-matched),recoverable_vat_gbp=str(vat),payable_gbp=str(totals['payable']),received_units=str(sum(seen.values())),invoiced_units=str(sum(billed.values())),uninvoiced_units=str(sum(seen.values())-sum(billed.values())),eligible_orders=len(groups),uninvoiced_orders=pending,difference_gbp=str(matched+vat-totals['payable']))
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'supplier_invoices';require(not out.exists(),'Output already exists');m={};deps={};reports={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory','customer_invoices','customer_payments']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest');require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p);reports[folder]=a
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in ['accounts','purchase_orders','purchase_order_items','inventory_movements']:m[name]=read(f)
        for name in ['receipt_events','fulfilment_events','inventory_accounting_events','customer_invoice_accounting_events','customer_payment_accounting_events']:
            if name+'_sha256' in a:require(digest(p.parent/(name+'.csv'))==a[name+'_sha256'],'Event checksum mismatch')
    heads,items,events,totals=build(cfg,m);require(D(totals['receipts_gbp'])==D(reports['inventory']['inventory_reconciliation']['receipts_gbp']) and D(totals['received_units'])==D(reports['inventory']['inventory_reconciliation']['received_units']),'Upstream totals mismatch')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'supplier_invoices';stage.mkdir();counts={};hashes={}
        for name,rows in [('supplier_invoices',heads),('supplier_invoice_items',items)]:
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'supplier_invoice_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,invoice_reconciliation=totals,supplier_invoice_accounting_events=len(events),supplier_invoice_accounting_events_sha256=digest(f),document_status='DRAFT',database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09f3_{profile}_supplier_invoices_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
