"""Exact candidate invoice line repricing, preserving GBP inventory carrying values."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
from datetime import date,timedelta
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def reprice(kind,orders,plans,headers,items,rates):
    order='sales' if kind=='customer' else 'purchase';ok=order+'_order_id';lk=order+'_order_item_id';ik=kind+'_invoice_id';price='unit_price' if kind=='customer' else 'unit_cost'
    op={r[ok]:r for r in orders};lp={r[lk]:r for r in plans};selected={r[ik]:r for r in headers if r[ok] in op}; totals=defaultdict(lambda:[D(0)]*4);lines=[];out=[];seen=set()
    for x in items:
        k=x[ik]
        if k not in selected:continue
        p=lp[x[lk]];o=op[selected[k][ok]];c=o['currency_code'];h.require(p[ok]==o[ok] and p['currency_code']==c,'Order line mismatch');iid=x[kind+'_invoice_item_id'];h.require(iid not in seen,'Duplicate line');seen.add(iid)
        qty=D(x['quantity']);unit=D(p['unit_price_foreign']);gross=q(qty*unit);discount=min(gross,q(D(p['discount_foreign'])*qty/D(p['quantity_ordered'])));tax=q((gross-discount)*D(x['tax_rate_applied'])/100);h.require(qty>0 and gross>=discount>=0 and tax>=0,'Invalid line')
        old=q(qty*D(x[price]))-D(x['discount_amount']);totals[k]=[a+b for a,b in zip(totals[k],[gross,discount,tax,old])];lines.append({kind+'_invoice_item_id':iid,ik:k,lk:x[lk],'currency_code':c,'quantity':str(qty),price:str(unit),'gross_foreign':str(gross),'discount_amount':str(discount),'tax_amount':str(tax),'net_foreign':str(gross-discount),'original_net_gbp':str(old)})
    for k,x in selected.items():
        o=op[x[ok]];c=o['currency_code'];day=date.fromisoformat(x['invoice_date'][:10]);h.require(k in totals,'Missing invoice lines')
        for age in range(5):
            rd=day-timedelta(days=age)
            if (c,rd) in rates:break
        else:raise ValueError('Missing invoice rate')
        r=rates[c,rd];g,d,t,old=totals[k];h.require(old==D(x['subtotal_amount'])-D(x['discount_amount']),'Baseline net mismatch');ship=q(D(x['shipping_amount'])/D(o['exchange_rate_to_gbp']));net=g-d+ship;total=net+t;gbp=q(total*r);vat=q(t*r);h.require(total>0,'Zero invoice')
        out.append({ik:k,ok:x[ok],'currency_code':c,'invoice_date':x['invoice_date'],'rate_date':rd.isoformat(),'exchange_rate_to_gbp':str(r),'subtotal_amount':str(g),'discount_amount':str(d),'shipping_amount':str(ship),'tax_amount':str(t),'total_foreign':str(total),'total_gbp':str(gbp),'tax_gbp':str(vat),'net_gbp_balancing':str(gbp-vat),'original_net_gbp':str(old),'net_change_gbp':str(gbp-vat-old)})
    return out,lines

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();h.require(w.parent==cal and cap['validation_pass'] and cap==h.load(w/'reports/capital_integration_report.json'),'Capital gate');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        gates=[]
        for stage in ('4b_development_fx_pricing_plan','4c_development_fx_settlement_plan','4c2_development_fx_cashflow_plan','4c3_development_fx_bank_funding'):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Plan gate mismatch');gates.append(g)
            for n,v in g['sha256'].items():
                f=p/n;h.require(h.digest(f)==v,'Plan checksum');hashes[f]=v
        a,b,c,d=gates;h.require(b['pricing_plan_path']==a['plan_path'] and c['settlement_plan_path']==b['plan_path'] and d['cashflow_plan_path']==c['plan_path'],'Plan chain mismatch');p=root/a['plan_path']
        def table(n):return h.read(w/tables[n]['path'])
        rates={}
        for r in table('exchange_rates'):
            if r['rate_type']=='SPOT' and r['quote_currency_code']=='GBP':
                k=(r['base_currency_code'],date.fromisoformat(r['effective_date']));v=D(r['exchange_rate']);h.require(k not in rates and v.is_finite() and v>0,'Invalid rate');rates[k]=v
        out=Path(tempfile.mkdtemp(prefix='fx_invoice_line_plan_',dir=cal));files={};results={}
        for kind,order in [('customer','sales'),('supplier','purchase')]:
            heads,lines=reprice(kind,h.read(p/(order+'_order_plan.csv')),h.read(p/(order+'_item_plan.csv')),table(kind+'_invoices'),table(kind+'_invoice_items'),rates);h.require(len(heads)==b['results'][kind]['invoices'] and bool(lines),'Invoice count mismatch')
            for name,rows in [(kind+'_invoice_plan.csv',heads),(kind+'_invoice_item_plan.csv',lines)]:
                f=out/name
                with f.open('w',encoding='utf-8',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
                files[name]=h.digest(f)
            results[kind]=dict(invoices=len(heads),items=len(lines),net_change_gbp=str(sum((D(r['net_change_gbp']) for r in heads),D(0))),tax_gbp=str(sum((D(r['tax_gbp']) for r in heads),D(0))),total_gbp=str(sum((D(r['total_gbp']) for r in heads),D(0))))
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],pricing_plan_path=a['plan_path'],bank_funding_plan_path=d['plan_path'],plan_path=str(out.relative_to(root)),results=results,sha256=files,baseline_unchanged=True,fx_integration_complete=False,bank_funding_final=False,database_loaded=False,scope='Exact candidate invoice line pricing from order currency; GBP header total rounded once, VAT rounded separately, net residual; no inventory, credit note, payment or journal changes');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d1_development_fx_invoice_lines.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
