"""Materialise FX order and invoice CSVs in an isolated, non-loadable workspace."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import Counter
s=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(s);s.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def patch(rows,plan,key,mapping,extra=None):
    lookup={r[key]:r for r in plan};h.require(len(lookup)==len(plan),'Duplicate plan keys');seen=set();out=[]
    for original in rows:
        r=original.copy();k=r[key];h.require(k not in seen,'Duplicate baseline key');seen.add(k)
        if k in lookup:
            p=lookup[k]
            for dst,src in mapping.items():
                h.require(dst in r,'Missing CSV field '+dst);r[dst]=p[src]
            if extra:extra(r,p)
        out.append(r)
    h.require(set(lookup)<=seen,'Unmatched plan keys');return out

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();h.require(w.parent==cal and cap['validation_pass'] and cap==h.load(w/'reports/capital_integration_report.json'),'Capital gate');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Plan gate')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'Plan checksum');hashes[f]=v
            return g,p
        a,ap=gate('4b_development_fx_pricing_plan');i,ip=gate('4d1_development_fx_invoice_lines');s,sp=gate('4d2_development_fx_subledger_plan');c,cp=gate('4d3_development_fx_revalued_cashflows');h.require(i['pricing_plan_path']==a['plan_path'] and s['invoice_plan_path']==i['plan_path'] and c['subledger_plan_path']==s['plan_path'] and c['adjusted_gbp_reserve_pass'],'Dependency mismatch')
        def table(n):return h.read(w/tables[n]['path'])
        rates={(r['base_currency_code'],r['effective_date']):r for r in table('exchange_rates') if r['rate_type']=='SPOT' and r['quote_currency_code']=='GBP'}
        def header(r,p):
            rate=rates[p['currency_code'],p['rate_date']];h.require(D(rate['exchange_rate'])==D(p['exchange_rate_to_gbp']),'Rate mismatch');r['exchange_rate_id']=rate['exchange_rate_id']
        def supplier(r,p):r['recoverable_tax_amount']=p['tax_amount']
        out=Path(tempfile.mkdtemp(prefix='fx_commercial_workspace_',dir=cal));files={};results={}
        hm={k:k for k in ('currency_code','exchange_rate_to_gbp','subtotal_amount','discount_amount','shipping_amount','tax_amount')}
        for kind,side in [('sales','customer'),('purchase','supplier')]:
            for prefix,folder,hfile,lfile,price in [(kind+'_order',ap,kind+'_order_plan.csv',kind+'_item_plan.csv','unit_price' if kind=='sales' else 'unit_cost'),(side+'_invoice',ip,side+'_invoice_plan.csv',side+'_invoice_item_plan.csv','unit_price' if side=='customer' else 'unit_cost')]:
                hp=h.read(folder/hfile);lp=h.read(folder/lfile);isorder=prefix.endswith('_order');heads=patch(table(prefix+'s'),hp,prefix+'_id',hm,header);lines=patch(table(prefix+'_items'),lp,prefix+'_item_id',{price:'unit_price_foreign' if isorder else price,'discount_amount':'discount_foreign' if isorder else 'discount_amount','tax_amount':'tax_foreign' if isorder else 'tax_amount'},supplier if prefix=='supplier_invoice' else None)
                for name,rows in [(prefix+'s',heads),(prefix+'_items',lines)]:
                    f=out/(name+'.csv');fields=list(rows[0]);fields+=sorted(set().union(*(r.keys() for r in rows))-set(fields))
                    with f.open('w',encoding='utf-8',newline='') as stream:
                        writer=csv.DictWriter(stream,fieldnames=fields,restval=r'\N');writer.writeheader();writer.writerows(rows)
                    files[f.name]=h.digest(f)
                results[prefix]={'headers':len(heads),'items':len(lines),'foreign_headers':len(hp),'foreign_items':len(lp),'currency_counts':dict(Counter(r['currency_code'] for r in heads))}
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],plan_path=str(out.relative_to(root)),results=results,sha256=files,baseline_unchanged=True,commercial_csv_integration_complete=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Eight physically repriced order and invoice CSVs only; inventory, subledgers, journals and canonical manifest not integrated. Do not load.');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d4_development_fx_commercial_integration.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
