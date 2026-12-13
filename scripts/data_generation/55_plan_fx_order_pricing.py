"""Deterministic FX order assignment and indicative pricing; no source mutation."""
import argparse, importlib.util, csv, hashlib, os, tempfile
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from collections import Counter
spec=importlib.util.spec_from_file_location('fx_readiness',Path(__file__).with_name('54_validate_fx_readiness.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

def q(x,places='0.01'): return x.quantize(D(places),rounding=ROUND_HALF_UP)
def plan(orders,items,kind,count,rates,seed):
    key=kind+'_order_id'; price='unit_price' if kind=='sales' else 'unit_cost'
    by={x[key]:x for x in orders};h.require(len(by)==len(orders),'Duplicate orders')
    h.require(0<count<=len(by),'Invalid target')
    selected=sorted(by,key=lambda k:hashlib.sha256(f'{seed}:{kind}:{k}'.encode()).hexdigest())[:count]
    assignment={k:('EUR' if i%2==0 else 'USD') for i,k in enumerate(selected)}
    headers=[];lines=[]; totals={k:[D(0)]*3 for k in selected}; lookup={}
    for k in selected:
        x=by[k];d=date.fromisoformat(x['order_date'][:10]);c=assignment[k]
        for age in range(8):
            rd=d-timedelta(days=age)
            if (c,rd) in rates:break
        else:raise ValueError('Missing rate '+str(d))
        rate=D(rates[c,rd]['exchange_rate']);h.require(rate.is_finite() and rate>0,'Invalid rate');lookup[k]=(c,rd,rate)
    for x in items:
        k=x[key];h.require(k in by,'Orphan item')
        if k not in assignment:continue
        c,rd,r=lookup[k];qty=D(x['quantity_ordered']);p=q(D(x[price])/r,'0.0001');gross=q(qty*p);disc=q(D(x['discount_amount'])/r);tax=q((gross-disc)*D(x['tax_rate_applied'])/100)
        h.require(qty>0 and p>=0 and 0<=disc<=gross and tax>=0,'Invalid pricing')
        totals[k]=[a+b for a,b in zip(totals[k],[gross,disc,tax])]
        lines.append({key:k,kind+'_order_item_id':x[kind+'_order_item_id'],'currency_code':c,'quantity_ordered':str(qty),'unit_price_foreign':str(p),'gross_foreign':str(gross),'discount_foreign':str(disc),'tax_foreign':str(tax),'original_unit_price_gbp':x[price],'net_roundtrip_difference_gbp':str(q((gross-disc)*r)-q(qty*D(x[price])-D(x['discount_amount'])))})
    for k in selected:
        x=by[k];c,rd,r=lookup[k];gross,disc,tax=totals[k];h.require(gross>0,'Missing priced lines');ship=q(D(x['shipping_amount'])/r)
        headers.append({key:k,'currency_code':c,'order_date':x['order_date'],'rate_date':rd.isoformat(),'exchange_rate_to_gbp':str(r),'subtotal_amount':str(gross),'discount_amount':str(disc),'shipping_amount':str(ship),'tax_amount':str(tax),'total_foreign':str(gross-disc+ship+tax)})
    return headers,lines

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        gate=h.load(reports/'phase09l4a_development_fx_readiness.json');cap=h.load(reports/'phase09l3b_development_capital_integration.json');w=(root/gate['workspace']).resolve();cal=(root/'data/calibration/development').resolve()
        h.require(w.parent==cal and w.name.startswith('capital_workspace_'),'Invalid workspace');h.require(gate['validation_pass'] and cap['validation_pass'] and cap['workspace']==gate['workspace'] and cap['manifest_sha256']==gate['manifest_sha256'] and cap==h.load(w/'reports/capital_integration_report.json'),'Invalid gates')
        m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==gate['manifest_sha256'],'Manifest mismatch');tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        hashes={m:h.digest(m)}
        for n,t in tables.items():
            p=(w/t['path']).resolve();h.require(p.is_relative_to(w) and h.digest(p)==t['sha256'],'Checksum mismatch '+n);hashes[p]=t['sha256']
        def table(n):return h.read(w/tables[n]['path'])
        rates={}
        for x in table('exchange_rates'):
            if x['rate_type']=='SPOT' and x['quote_currency_code']=='GBP':
                k=(x['base_currency_code'],date.fromisoformat(x['effective_date']));h.require(k not in rates,'Duplicate rate');rates[k]=x
        cfg=h.load(w/'config/development.json');out=Path(tempfile.mkdtemp(prefix='fx_pricing_plan_',dir=cal));result={};files={}
        for kind in ('sales','purchase'):
            orders=table(kind+'_orders');items=table(kind+'_order_items');h.require(all(x['currency_code']=='GBP' for x in orders),'Non-GBP baseline');count=gate['proposed_order_counts'][kind+'_orders'];a,b=plan(orders,items,kind,count,rates,cfg['seed']);h.require(len(a)==count,'Assignment count');share=D(count)*100/len(orders);h.require(10<=share<=15,'Target share')
            for name,rows in [(kind+'_order_plan.csv',a),(kind+'_item_plan.csv',b)]:
                p=out/name
                with p.open('w',encoding='utf-8',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
                files[name]=h.digest(p)
            result[kind]={'orders':len(orders),'foreign_orders':len(a),'foreign_items':len(b),'currency_counts':dict(Counter(x['currency_code'] for x in a)),'foreign_share_pct':str(q(share)),'max_absolute_line_roundtrip_difference_gbp':str(max(abs(D(x['net_roundtrip_difference_gbp'])) for x in b))}
        h.require(all(h.digest(p)==v for p,v in hashes.items()),'Baseline changed');r=dict(validation_pass=True,profile='development',workspace=gate['workspace'],manifest_sha256=gate['manifest_sha256'],plan_path=str(out.relative_to(root)),results=result,sha256=files,baseline_unchanged=True,fx_integration_complete=False,calibration_applied=False,database_loaded=False,scope='Indicative order-date pricing only; no invoice, settlement, inventory or GL changes');h.save(out/'manifest.json',r);h.save(reports/'phase09l4b_development_fx_pricing_plan.json',r);print(__import__('json').dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
