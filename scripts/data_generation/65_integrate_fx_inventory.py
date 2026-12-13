"""Revalue receipt costs and replay inventory in GBP; isolated output only."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import Counter
s=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(s);s.loader.exec_module(h)
def q(x,n=2):return x.quantize(D(1).scaleb(-n),rounding=ROUND_HALF_UP)
def replay(moves,balances,items,heads):
    stock={}; totals=Counter(); units=Counter(); postings=[]; changed=0
    for r in sorted(moves,key=lambda r:int(r['inventory_movement_id'])):
        k=r['product_id'],r['warehouse_id']; a,v=stock.get(k,(D(0),D(0))); z=D(r['quantity_change']); kind=r['movement_type']; old=D(r['total_cost_gbp']);h.require(a==D(r['quantity_before']),'Quantity replay mismatch')
        if kind=='OPENING_BALANCE':
            h.require(k not in stock and z>0 and old>=0,'Invalid opening'); value=old; bucket='opening'
        elif kind=='PURCHASE_RECEIPT':
            l=items[r['purchase_order_item_id']]; p=heads[l['purchase_order_id']];h.require(z>0 and l['product_id']==k[0],'Receipt linkage'); cost=q(D(l['unit_cost'])*D(p['exchange_rate_to_gbp']),4);value=q(z*cost);bucket='receipts'
        elif kind=='SALES_ISSUE':
            h.require(z<0 and -z<=a,'Negative stock');value=-(v if -z==a else q(v*(-z)/a));bucket='cogs'
        else:raise ValueError('Unsupported movement '+kind)
        b,w=a+z,v+value;h.require(b>=0 and w>=0 and (b!=0 or w==0),'Invalid carrying value');stock[k]=(b,w);totals[bucket]+=abs(value);units[bucket]+=abs(z);changed+=value!=old
        r.update(total_cost_gbp=str(value),unit_cost_gbp=str(q(abs(value/z),4)),average_cost_before_gbp=str(q(v/a,4) if a else D(0)),average_cost_after_gbp=str(q(w/b,4) if b else D(0)))
    seen=set()
    for r in balances:
        k=r['product_id'],r['warehouse_id'];h.require(k not in seen,'Duplicate balance');seen.add(k);a,v=stock[k];h.require(a==D(r['quantity_on_hand']),'Closing quantity changed');r.update(inventory_value_gbp=str(v),average_unit_cost_gbp=str(q(v/a,4) if a else D(0)))
    h.require(seen==set(stock),'Missing balances');closing=sum(v for a,v in stock.values());qty=sum(a for a,v in stock.values());h.require(closing==totals['opening']+totals['receipts']-totals['cogs'] and qty==units['opening']+units['receipts']-units['cogs'],'Inventory reconciliation')
    return dict(opening_gbp=str(totals['opening']),receipts_gbp=str(totals['receipts']),cogs_gbp=str(totals['cogs']),closing_gbp=str(closing),opening_units=str(units['opening']),received_units=str(units['receipts']),issued_units=str(units['cogs']),closing_units=str(qty),value_difference_gbp='0.00',quantity_difference='0',changed_movements=changed)
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');w=(root/cap['workspace']).resolve();cal=(root/'data/calibration/development').resolve();h.require(w.parent==cal and cap['validation_pass'],'Capital gate');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']}
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(name):
            g=h.load(reports/('phase09l'+name+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        c,cp=gate('4d4_development_fx_commercial_integration');s,sp=gate('4d5_development_fx_subledger_integration');b,bp=gate('4d6_development_fx_bank_integration');h.require(s['commercial_workspace']==c['plan_path'] and b['subledger_workspace']==s['plan_path'] and b['bank_cash_replay_pass'],'Dependency mismatch')
        def table(n):return h.read(w/tables[n]['path'])
        moves=table('inventory_movements');balances=table('inventory_balances');items={r['purchase_order_item_id']:r for r in h.read(cp/'purchase_order_items.csv')};heads={r['purchase_order_id']:r for r in h.read(cp/'purchase_orders.csv')};result=replay(moves,balances,items,heads)
        # Reprice original receipt events to the same order-date GBP unit cost.
        folder=w/'data/generated/development/procurement';manifest=h.load(folder/'manifest.json');f=folder/'receipt_events.csv';h.require(h.digest(f)==manifest['receipt_events_sha256'],'Receipt checksum');hashes[f]=h.digest(f);receipts=h.read(f)
        for r in receipts:
            l=items[r['purchase_order_item_id']];p=heads[l['purchase_order_id']];cost=q(D(l['unit_cost'])*D(p['exchange_rate_to_gbp']),4);r.update(unit_cost_gbp=str(cost),receipt_value_gbp=str(q(D(r['quantity'])*cost)))
        h.require(sum(D(r['receipt_value_gbp']) for r in receipts)==D(result['receipts_gbp']),'Receipt value mismatch')
        out=Path(tempfile.mkdtemp(prefix='fx_inventory_workspace_',dir=cal));files={}
        for name,rows in [('inventory_movements',moves),('inventory_balances',balances),('receipt_events',receipts)]:
            f=out/(name+'.csv')
            with f.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
            files[f.name]=h.digest(f)
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],commercial_workspace=c['plan_path'],bank_workspace=b['plan_path'],plan_path=str(out.relative_to(root)),movement_count=len(moves),balance_count=len(balances),receipt_count=len(receipts),inventory_reconciliation=result,sha256=files,baseline_unchanged=True,inventory_csv_integration_complete=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Order-date GBP receipt valuation and WAC replay only; GRNI, purchase variance, inventory accounting events and GL regeneration pending. Do not load.');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d7_development_fx_inventory_integration.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
