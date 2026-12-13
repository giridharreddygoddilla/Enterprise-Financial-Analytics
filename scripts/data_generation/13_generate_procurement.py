"""Generate purchase order snapshots and receipt intentions; no inventory mutation."""
import argparse,csv,json,hashlib,tempfile,os,calendar
from collections import defaultdict,Counter
from datetime import date,timedelta
from decimal import Decimal as D
from pathlib import Path
from generators.configuration import load_config
from generators.schema_contract import Schema
from generators.common import rng,rounded,provenance

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def build(cfg,m):
    r=rng(cfg['seed'],'procurement-v1'); t=cfg['targets']; n=t['purchase_orders']; count=t['purchase_order_items']; start=date.fromisoformat(cfg['start_date']); end=date.fromisoformat(cfg['end_date']); batch=cfg['profile']+'-procurement-v1'
    if not 0<n<=count:raise ValueError('Invalid procurement targets')
    suppliers={int(x['supplier_id']):x for x in m['suppliers']}; groups=defaultdict(list); staff=defaultdict(list)
    for p in m['products']:groups[int(p['default_supplier_id'])].append(p)
    for e in m['employees']:staff[int(e['branch_id'])].append(int(e['employee_id']))
    taxes={int(x['tax_rate_id']):x for x in m['tax_rates']}; days=[start+timedelta(days=i) for i in range((end-start).days+1)]; weights=[cfg['assumptions']['monthly_seasonality_weights'][d.month-1]*(1+cfg['assumptions']['annual_order_growth'])**(d.year-start.year) for d in days]
    group_ids=sorted(groups); dates=sorted(r.choices(days,weights=weights,k=n)); headers=[]; lines=[]; events=[]
    for i,day in enumerate(dates,1):
        sid=r.choice(group_ids); supplier=suppliers[sid]; wh=r.choice(m['warehouses']); wid=int(wh['warehouse_id']); bid=int(wh['branch_id']); buyer,approver=r.sample(staff[bid],2); due=day+timedelta(days=int(supplier['default_lead_time_days'])); actual=max(day,due+timedelta(days=r.randint(-2,10))); mode=r.choices(['full','partial','cancel','pending'],[80,10,5,5])[0]; mode='pending' if actual>end and mode!='cancel' else mode
        stamp=lambda d,h:d.isoformat()+f'T{h:02}:00:00+00:00'
        subtotal=D(0); tax_total=D(0); k=count//n+(i<=count%n)
        for j in range(1,k+1):
            p=r.choice(groups[sid]); pid=int(p['product_id']); qty=r.randint(60,200); cost=rounded(D(p['standard_unit_cost'])*D(r.randint(90,110))/100,4); taxid=int(p['default_tax_rate_id']); rate=D(taxes[taxid]['tax_rate']); gross=rounded(qty*cost); tax=rounded(gross*rate/100); subtotal+=gross; tax_total+=tax; received=qty if mode=='full' else qty//2 if mode=='partial' else 0; cancelled=qty if mode=='cancel' else 0; lid=len(lines)+1
            lines.append(dict(purchase_order_item_id=lid,purchase_order_id=i,line_number=j,product_id=pid,item_type='INVENTORY',quantity_ordered=qty,quantity_received=received,quantity_cancelled=cancelled,unit_cost=cost,discount_amount=D(0),tax_rate_id=taxid,tax_rate_applied=rate,tax_amount=tax,expected_delivery_date=due,line_status={'full':'RECEIVED','partial':'PARTIALLY_RECEIVED','cancel':'CANCELLED','pending':'PENDING'}[mode]))
            if received:events.append(dict(purchase_order_id=i,purchase_order_item_id=lid,product_id=pid,warehouse_id=wid,receipt_at=stamp(actual,15),quantity=received,unit_cost_gbp=str(cost),receipt_value_gbp=str(rounded(received*cost)),performed_by_employee_id=int(wh['manager_id'])))
        headers.append(dict(purchase_order_id=i,purchase_order_number=f'PO-{i:09}',supplier_id=sid,branch_id=bid,warehouse_id=wid,ordered_by_employee_id=buyer,approved_by_employee_id=approver,order_date=stamp(day,9),approved_at=stamp(day,10),expected_delivery_date=due,cancelled_at=stamp(day,11) if mode=='cancel' else None,purchase_type='INVENTORY',purchase_status={'full':'RECEIVED','partial':'PARTIALLY_RECEIVED','cancel':'CANCELLED','pending':'ORDERED'}[mode],currency_code='GBP',exchange_rate_to_gbp=D(1),payment_terms_days=int(supplier['payment_terms_days']),subtotal_amount=subtotal,discount_amount=D(0),shipping_amount=D(0),tax_amount=tax_total,**provenance('SYNTHETIC',batch)))
    events.sort(key=lambda e:(e['receipt_at'],e['purchase_order_item_id'])); totals=Counter()
    for e in events:totals[e['purchase_order_item_id']]+=e['quantity']
    if len(headers)!=n or len(lines)!=count or any(totals[l['purchase_order_item_id']]!=l['quantity_received'] for l in lines):raise ValueError('Receipt reconciliation failed')
    return headers,lines,events

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json'); cfg=load_config(root,profile,schema.tables); base=root/'data/generated'/profile; out=base/'procurement'
    if out.exists():raise FileExistsError(out)
    m={}; deps={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances']:
        p=base/folder/'manifest.json'; a=json.loads(p.read_text(encoding='utf-8'))
        if a['profile']!=profile or not a['validation_pass']:raise ValueError('Invalid manifest')
        if 'upstream_manifest_sha256' in a and a['upstream_manifest_sha256']!=deps:raise ValueError('Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a and a[key+'_manifest_sha256']!=deps[key]:raise ValueError('Dependency mismatch')
        deps[folder]=digest(p)
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv')
            if digest(f)!=h:raise ValueError('Checksum mismatch '+name)
            if name in ['products','suppliers','warehouses','employees','tax_rates']:m[name]=read(f)
    headers,lines,events=build(cfg,m)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'procurement';stage.mkdir();counts={};hashes={}
        for name,rows in [('purchase_orders',headers),('purchase_order_items',lines)]:
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'receipt_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=['purchase_order_id','purchase_order_item_id','product_id','warehouse_id','receipt_at','quantity','unit_cost_gbp','receipt_value_gbp','performed_by_employee_id']);w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,receipt_events=len(events),receipt_events_sha256=digest(f),receipt_value_gbp=str(sum((D(e['receipt_value_gbp']) for e in events),D(0))),order_status_counts=dict(Counter(h['purchase_status'] for h in headers)),purchase_items_are_snapshots=True,inventory_movements_generated=False,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09e3_{profile}_procurement_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
