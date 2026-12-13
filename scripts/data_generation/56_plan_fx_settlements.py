"""Indicative allocated invoice settlement replay; does not post or mutate source data."""
import argparse, csv, json, os, tempfile, importlib.util
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
spec=importlib.util.spec_from_file_location('readiness',Path(__file__).with_name('54_validate_fx_readiness.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def rate(rates,c,day):
    d=date.fromisoformat(day[:10])
    for age in range(5):
        if (c,d-timedelta(days=age)) in rates:return rates[c,d-timedelta(days=age)]
    raise ValueError('Missing rate '+c+' '+day)
def project(kind,orders,invoices,allocations,payments,rates):
    orderkey=('sales' if kind=='customer' else 'purchase')+'_order_id'
    ik=kind+'_invoice_id';pk=kind+'_payment_id';ak=kind+'_payment_allocation_id'
    plan={r[orderkey]:r for r in orders}; inv={r[ik]:r for r in invoices};pay={r[pk]:r for r in payments}
    h.require(len(inv)==len(invoices) and len(pay)==len(payments),'Duplicate document ID')
    selected={k:r for k,r in inv.items() if r[orderkey] in plan}; rows=[]; balances={}; recognised={}; invoice_rows=[]
    for k,r in selected.items():
        o=plan[r[orderkey]];c=o['currency_code'];orate=D(o['exchange_rate_to_gbp']);ir=rate(rates,c,r['invoice_date']);total=sum(D(r[f]) for f in ('subtotal_amount','shipping_amount','tax_amount'))-D(r['discount_amount']);f=q(total/orate);h.require(f>0,'Zero invoice');balances[k]=f;recognised[k]=q(f*ir);invoice_rows.append({ik:k,'currency_code':c,'invoice_date':r['invoice_date'],'indicative_amount_foreign':str(f),'invoice_rate':str(ir),'carrying_gbp':str(recognised[k])})
    seen=set();used=defaultdict(lambda:D(0));payment_invoice={}
    for a in sorted(allocations,key=lambda r:(r['allocation_date'],int(r[ak]))):
        k=a[ik];p=a[pk];h.require(k in inv and p in pay and a[ak] not in seen,'Invalid allocation reference');seen.add(a[ak]);
        if k not in selected:continue
        r=selected[k];o=plan[r[orderkey]];c=o['currency_code'];pr=pay[p];h.require(a['allocation_type']=='APPLICATION' and a['currency_code']==pr['currency_code']==r['currency_code']=='GBP','Unexpected allocation type/currency');h.require(pr['payment_date']>=r['invoice_date'] and a['allocation_date']>=pr['payment_date'],'Invalid dates');h.require(payment_invoice.setdefault(p,k)==k,'Multiple invoices per payment');v=D(a['allocated_amount']);used[p]+=v;h.require(v>0 and used[p]<=D(pr['amount']),'Payment overallocation');f=min(balances[k],q(v/D(o['exchange_rate_to_gbp'])));ir=rate(rates,c,r['invoice_date']);sr=rate(rates,c,pr['payment_date']);carrying=recognised[k] if f==balances[k] else q(f*ir);cash=q(f*sr);balances[k]-=f;recognised[k]-=carrying;gain=(cash-carrying)*(1 if kind=='customer' else -1);rows.append({ak:a[ak],ik:k,pk:p,'currency_code':c,'payment_date':pr['payment_date'],'allocated_foreign':str(f),'settlement_rate':str(sr),'carrying_gbp':str(carrying),'settlement_gbp':str(cash),'indicative_fx_gain_gbp':str(gain),'signed_cash_foreign':str(f if kind=='customer' else -f)})
    return invoice_rows,rows

def funding(rows):
    result={}
    for c in ('EUR','USD'):
        daily=defaultdict(lambda:D(0))
        for r in rows:
            if r['currency_code']==c:daily[r['payment_date']]+=D(r['signed_cash_foreign'])
        running=low=D(0)
        # Conservative: all outgoing amounts before incoming amounts on a day.
        for day in sorted(daily):
            out=sum((D(r['signed_cash_foreign']) for r in rows if r['currency_code']==c and r['payment_date']==day and D(r['signed_cash_foreign'])<0),D(0));low=min(low,running+out);running+=daily[day]
        result[c]={'minimum_opening_foreign_allocated_only':str(-low),'net_cash_foreign':str(running)}
    return result

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        g=h.load(reports/'phase09l4b_development_fx_pricing_plan.json');cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/g['workspace']).resolve();p=(root/g['plan_path']).resolve();h.require(w.parent==p.parent==cal and w.name.startswith('capital_workspace_') and p.name.startswith('fx_pricing_plan_'),'Invalid paths');h.require(g['validation_pass'] and cap['validation_pass'] and cap['workspace']==g['workspace'] and cap['manifest_sha256']==g['manifest_sha256'] and g==h.load(p/'manifest.json') and cap==h.load(w/'reports/capital_integration_report.json'),'Invalid gates');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==g['manifest_sha256'],'Manifest mismatch');tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count');hashes={m:h.digest(m)}
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Source checksum mismatch');hashes[f]=t['sha256']
        for n,v in g['sha256'].items():
            f=p/n;h.require(h.digest(f)==v,'Plan checksum mismatch');hashes[f]=v
        def table(n):return h.read(w/tables[n]['path'])
        rates={}
        for r in table('exchange_rates'):
            if r['rate_type']=='SPOT' and r['quote_currency_code']=='GBP':
                k=(r['base_currency_code'],date.fromisoformat(r['effective_date']));v=D(r['exchange_rate']);h.require(k not in rates and v.is_finite() and v>0,'Invalid rate');rates[k]=v
        out=Path(tempfile.mkdtemp(prefix='fx_settlement_plan_',dir=cal));files={};results={};allrows=[]
        for kind,order in [('customer','sales'),('supplier','purchase')]:
            a,b=project(kind,h.read(p/(order+'_order_plan.csv')),table(kind+'_invoices'),table(kind+'_payment_allocations'),table(kind+'_payments'),rates);allrows+=b
            for name,rows in [(kind+'_invoice_projection.csv',a),(kind+'_allocation_projection.csv',b)]:
                h.require(bool(rows),'Empty projection');f=out/name
                with f.open('w',encoding='utf-8',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
                files[name]=h.digest(f)
            results[kind]={'invoices':len(a),'allocations':len(b),'indicative_fx_gain_gbp':str(sum((D(r['indicative_fx_gain_gbp']) for r in b),D(0)))}
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=g['workspace'],manifest_sha256=g['manifest_sha256'],pricing_plan_path=g['plan_path'],plan_path=str(out.relative_to(root)),results=results,funding=funding(allrows),sha256=files,baseline_unchanged=True,fx_integration_complete=False,bank_funding_final=False,database_loaded=False,calibration_applied=False,scope='Indicative header-level invoice conversion and allocated payments only; excludes unallocated advances, refunds, credit notes, line repricing and bank revaluation; not final funding or posting evidence');h.save(out/'manifest.json',r);h.save(reports/'phase09l4c_development_fx_settlement_plan.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
