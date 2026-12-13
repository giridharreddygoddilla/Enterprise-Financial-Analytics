"""Stock-aware sales snapshots and fulfilment intentions, GBP baseline."""
import argparse,csv,json,hashlib,tempfile,os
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
def build(cfg,m,receipts):
    r=rng(cfg['seed'],'sales-v1'); n=cfg['targets']['sales_orders']; count=cfg['targets']['sales_order_items']; start=date.fromisoformat(cfg['start_date']); end=date.fromisoformat(cfg['end_date']); batch=cfg['profile']+'-sales-v1'
    if not 0<n<=count:raise ValueError('Invalid sales targets')
    stock=defaultdict(D); staff=defaultdict(list); whs=defaultdict(list); customers=defaultdict(list)
    for x in m['inventory_balances']:stock[int(x['product_id']),int(x['warehouse_id'])]=D(x['quantity_on_hand'])
    for x in m['employees']:staff[int(x['branch_id'])].append(int(x['employee_id']))
    for x in m['warehouses']:whs[int(x['branch_id'])].append(int(x['warehouse_id']))
    for x in m['customers']:customers[x['customer_type']].append(x)
    taxes={int(x['tax_rate_id']):D(x['tax_rate']) for x in m['tax_rates']}; products=m['products']; days=[start+timedelta(days=i) for i in range((end-start).days+1)]; weights=[cfg['assumptions']['monthly_seasonality_weights'][d.month-1]*(1+cfg['assumptions']['annual_order_growth'])**(d.year-start.year) for d in days]; dates=sorted(r.choices(days,weights=weights,k=n)); receipts=sorted(receipts,key=lambda x:(x['receipt_at'],int(x['purchase_order_item_id']))); cursor=0; headers=[]; lines=[]; events=[]
    for i,day in enumerate(dates,1):
        stamp=lambda h:day.isoformat()+f'T{h:02}:00:00+00:00'
        while cursor<len(receipts) and receipts[cursor]['receipt_at']<=stamp(16):
            e=receipts[cursor];stock[int(e['product_id']),int(e['warehouse_id'])]+=D(e['quantity']);cursor+=1
        typ='WHOLESALE' if r.random()<cfg['assumptions']['wholesale_order_share'] else 'RETAIL'; pool=customers[typ] or customers['RETAIL' if typ=='WHOLESALE' else 'WHOLESALE']; c=r.choice(pool);typ=c['customer_type'];bid=int(c['home_branch_id']);wid=r.choice(whs[bid]);emp=r.choice(staff[bid]);cancel=r.random()<.05;subtotal=discount=tax_total=D(0); ordered=fulfilled=0
        for j in range(1,count//n+(i<=count%n)+1):
            p=r.choice(products);pid=int(p['product_id']);qty=r.randint(5,20) if typ=='WHOLESALE' else r.randint(1,4);price=D(p['wholesale_unit_price'] if typ=='WHOLESALE' else p['retail_unit_price']);gross=rounded(qty*price);disc=rounded(gross*D(r.choice([0,0,0,5,10]))/100);tid=int(p['default_tax_rate_id']);rate=taxes[tid];tax=rounded((gross-disc)*rate/100);f=0 if cancel else min(qty,int(stock[pid,wid]));stock[pid,wid]-=f;lid=len(lines)+1;ordered+=qty;fulfilled+=f;subtotal+=gross;discount+=disc;tax_total+=tax
            lines.append(dict(sales_order_item_id=lid,sales_order_id=i,line_number=j,product_id=pid,warehouse_id=wid,quantity_ordered=qty,quantity_fulfilled=f,quantity_cancelled=qty if cancel else 0,unit_price=price,estimated_unit_cost_gbp=D(p['standard_unit_cost']),discount_amount=disc,tax_rate_id=tid,tax_rate_applied=rate,tax_amount=tax,line_status='CANCELLED' if cancel else 'FULFILLED' if f==qty else 'PARTIALLY_FULFILLED' if f else 'PENDING'))
            if f:events.append(dict(sales_order_id=i,sales_order_item_id=lid,product_id=pid,warehouse_id=wid,fulfilment_at=stamp(16),quantity=f,performed_by_employee_id=emp))
        status='CANCELLED' if cancel else 'FULFILLED' if fulfilled==ordered else 'PARTIALLY_FULFILLED' if fulfilled else 'CONFIRMED'
        headers.append(dict(sales_order_id=i,order_number=f'SO-{i:09}',customer_id=int(c['customer_id']),branch_id=bid,employee_id=emp,order_date=stamp(10),required_delivery_date=day,cancelled_at=stamp(11) if cancel else None,cancellation_reason='Synthetic customer cancellation' if cancel else None,order_type=typ,sales_channel=r.choice(['PHONE','EMAIL','SALES_REP'] if typ=='WHOLESALE' else ['IN_STORE','ONLINE']),order_status=status,currency_code='GBP',exchange_rate_to_gbp=D(1),subtotal_amount=subtotal,discount_amount=discount,shipping_amount=D(0),tax_amount=tax_total,**provenance('SYNTHETIC',batch)))
    totals=Counter()
    for e in events:totals[e['sales_order_item_id']]+=e['quantity']
    if len(headers)!=n or len(lines)!=count or any(totals[l['sales_order_item_id']]!=l['quantity_fulfilled'] for l in lines) or any(q<0 for q in stock.values()):raise ValueError('Sales reconciliation failed')
    return headers,lines,events

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'sales'
    if out.exists():raise FileExistsError(out)
    m={};deps={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'))
        if a['profile']!=profile or not a['validation_pass']:raise ValueError('Invalid manifest')
        if 'upstream_manifest_sha256' in a and a['upstream_manifest_sha256']!=deps:raise ValueError('Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a and a[key+'_manifest_sha256']!=deps[key]:raise ValueError('Dependency mismatch')
        deps[folder]=digest(p)
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv')
            if digest(f)!=h:raise ValueError('Checksum mismatch '+name)
            if name in ['products','customers','warehouses','employees','tax_rates','inventory_balances']:m[name]=read(f)
        if folder=='procurement':
            f=p.parent/'receipt_events.csv'
            if digest(f)!=a['receipt_events_sha256']:raise ValueError('Receipt checksum mismatch')
            receipts=read(f)
    headers,lines,events=build(cfg,m,receipts)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'sales';stage.mkdir();counts={};hashes={}
        for name,rows in [('sales_orders',headers),('sales_order_items',lines)]:
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'fulfilment_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=['sales_order_id','sales_order_item_id','product_id','warehouse_id','fulfilment_at','quantity','performed_by_employee_id']);w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,fulfilment_events=len(events),fulfilment_events_sha256=digest(f),order_status_counts=dict(Counter(h['order_status'] for h in headers)),ordered_units=sum(l['quantity_ordered'] for l in lines),fulfilled_units=sum(l['quantity_fulfilled'] for l in lines),cancelled_units=sum(l['quantity_cancelled'] for l in lines),sales_items_are_snapshots=True,inventory_movements_generated=False,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09e4_{profile}_sales_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
