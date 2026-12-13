"""Replay opening, receipt and fulfilment events using PostgreSQL carrying-value rules."""
import argparse,csv,json,os,tempfile,hashlib
from collections import Counter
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
def build(cfg,m,receipts,sales):
    stock={}; balances={}; movements=[]; postings=[]; totals=Counter(); qty=Counter(); batch=cfg['profile']+'-inventory-v1'
    products={x['product_id']:x for x in m['products']}; warehouses={x['warehouse_id']:x for x in m['warehouses']}; employees={x['employee_id'] for x in m['employees']}
    opening={(x['product_id'],x['warehouse_id']):x for x in m['inventory_balances']}; require(len(opening)==len(m['inventory_balances']),'Duplicate opening balance')
    for x in sorted(m['inventory_movements'],key=lambda x:int(x['inventory_movement_id'])):
        k=x['product_id'],x['warehouse_id']; q=D(x['quantity_change']); v=D(x['total_cost_gbp']); b=opening[k]; require(k not in stock and q>0 and v>=0 and x['movement_type']=='OPENING_BALANCE' and D(b['quantity_on_hand'])==q and D(b['inventory_value_gbp'])==v and D(b['average_unit_cost_gbp'])==rounded(v/q,4),'Opening mismatch')
        stock[k]=(q,v); balances[k]={a:None if z=='\\N' else z for a,z in b.items()}; movements.append({a:None if z=='\\N' else z for a,z in x.items()}); totals['opening']+=v;qty['opening']+=q
    require(set(stock)==set(opening),'Missing opening movement')
    events=[]
    for kind,rows,table,idcol,parent,stamp,quantity in [('PURCHASE_RECEIPT',receipts,'purchase_order_items','purchase_order_item_id','purchase_order_id','receipt_at','quantity_received'),('SALES_ISSUE',sales,'sales_order_items','sales_order_item_id','sales_order_id','fulfilment_at','quantity_fulfilled')]:
        items={x[idcol]:x for x in m[table]}; heads={x[parent]:x for x in m['purchase_orders' if kind=='PURCHASE_RECEIPT' else 'sales_orders']}; seen=Counter()
        for e in rows:
            l=items[e[idcol]]; h=heads[e[parent]]; q=D(e['quantity']); require(q>0 and l[parent]==e[parent] and l['product_id']==e['product_id'] and (h if kind=='PURCHASE_RECEIPT' else l)['warehouse_id']==e['warehouse_id'] and e[stamp]>=h['order_date'] and cfg['start_date']<=e[stamp][:10]<=cfg['end_date'] and e['performed_by_employee_id'] in employees,'Invalid event linkage'); seen[e[idcol]]+=q
            if kind=='PURCHASE_RECEIPT':require(D(e['receipt_value_gbp'])==rounded(q*D(l['unit_cost'])) and D(e['unit_cost_gbp'])==D(l['unit_cost']),'Receipt cost mismatch')
            events.append((e[stamp],0 if kind=='PURCHASE_RECEIPT' else 1,int(e[idcol]),kind,e))
        require(all(seen[k]==D(l[quantity]) for k,l in items.items()),'Order line quantity mismatch')
    next_balance=max((int(b['inventory_balance_id']) for b in balances.values()),default=0); next_movement=max((int(x['inventory_movement_id']) for x in movements),default=0)
    for stamp,_,lid,kind,e in sorted(events,key=lambda x:x[:3]):
        k=e['product_id'],e['warehouse_id']; p=products[k[0]]; wh=warehouses[k[1]]; q,v=stock.get(k,(D(0),D(0))); change=D(e['quantity']); before=rounded(v/q,4) if q else D(0)
        if kind=='PURCHASE_RECEIPT':value=D(e['receipt_value_gbp']); totals['receipts']+=value;qty['receipts']+=change; debit,credit='1300','2500'
        else:
            require(0<change<=q,'Negative stock'); value=-(v if change==q else rounded(v*change/q)); totals['cogs']-=value;qty['issues']+=change;change=-change;debit,credit='5100','1300'
        aq,av=q+change,v+value;require(aq>=0 and av>=0 and (aq!=0 or av==0),'Invalid carrying value');after=rounded(av/aq,4) if aq else D(0);stock[k]=(aq,av)
        if k not in balances:
            next_balance+=1;balances[k]=dict(inventory_balance_id=next_balance,product_id=k[0],warehouse_id=k[1],quantity_reserved=D(0),reorder_level=p['default_reorder_level'],reorder_quantity=p['default_reorder_quantity'],safety_stock_quantity=D(0))
        balances[k].update(quantity_on_hand=aq,inventory_value_gbp=av,average_unit_cost_gbp=after,last_movement_at=stamp)
        next_movement+=1; movements.append(dict(inventory_movement_id=next_movement,movement_reference=f'IM-OPS-{next_movement:09}',product_id=k[0],warehouse_id=k[1],movement_type=kind,movement_date=stamp,quantity_change=change,unit_cost_gbp=rounded(abs(value/change),4),total_cost_gbp=value,quantity_before=q,average_cost_before_gbp=before,average_cost_after_gbp=after,purchase_order_item_id=lid if kind=='PURCHASE_RECEIPT' else None,sales_order_item_id=lid if kind=='SALES_ISSUE' else None,performed_by_employee_id=e['performed_by_employee_id'],**provenance('SYNTHETIC',batch)))
        if value:postings.append(dict(posting_event_key=f'INVENTORY:{next_movement}',inventory_movement_id=next_movement,posting_date=stamp[:10],branch_id=wh['branch_id'],warehouse_id=k[1],product_id=k[0],debit_account_code=debit,credit_account_code=credit,amount_gbp=abs(value)))
    closing=sum((v for q,v in stock.values()),D(0)); units=sum((q for q,v in stock.values()),D(0));require(closing==totals['opening']+totals['receipts']-totals['cogs'] and units==qty['opening']+qty['receipts']-qty['issues'],'Ledger reconciliation failed')
    return movements,list(balances.values()),postings,dict(opening_gbp=str(totals['opening']),receipts_gbp=str(totals['receipts']),cogs_gbp=str(totals['cogs']),closing_gbp=str(closing),opening_units=str(qty['opening']),received_units=str(qty['receipts']),issued_units=str(qty['issues']),closing_units=str(units),value_difference_gbp='0.00',quantity_difference='0')
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'inventory'
    if out.exists():raise FileExistsError(out)
    m={};deps={};reports={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest');require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p);reports[folder]=a
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in ['products','warehouses','employees','inventory_balances','inventory_movements','purchase_orders','purchase_order_items','sales_orders','sales_order_items']:m[name]=read(f)
        for name in ['receipt_events','fulfilment_events']:
            if name+'_sha256' in a:
                f=p.parent/(name+'.csv');require(digest(f)==a[name+'_sha256'],'Event checksum mismatch');m[name]=read(f);require(len(m[name])==a[name],'Event count mismatch')
    moves,balances,postings,totals=build(cfg,m,m['receipt_events'],m['fulfilment_events']);require(D(totals['opening_gbp'])==D(reports['opening_balances']['opening_reconciliation']['inventory_gbp']) and D(totals['receipts_gbp'])==D(reports['procurement']['receipt_value_gbp']) and D(totals['issued_units'])==D(reports['sales']['fulfilled_units']),'Upstream totals mismatch')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'inventory';stage.mkdir();counts={};hashes={}
        for name,rows in [('inventory_movements',moves),('inventory_balances',balances)]:
            fields=list(dict.fromkeys(k for row in rows for k in row));f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,fields,({k:r.get(k) for k in fields} for r in rows));hashes[name]=digest(f)
        f=stage/'inventory_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=['posting_event_key','inventory_movement_id','posting_date','branch_id','warehouse_id','product_id','debit_account_code','credit_account_code','amount_gbp']);w.writeheader();w.writerows(postings)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,movement_counts=dict(Counter(x['movement_type'] for x in moves)),inventory_reconciliation=totals,inventory_accounting_events=len(postings),inventory_accounting_events_sha256=digest(f),supersedes_opening_inventory_files=True,inventory_balances_are_snapshots=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09e5_{profile}_inventory_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
