"""Project full foreign payment/refund cash flows, preserving baseline documents."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from collections import defaultdict
from decimal import Decimal as D
from datetime import date
spec=importlib.util.spec_from_file_location('settlement',Path(__file__).with_name('56_plan_fx_settlements.py'))
s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s);h=s.h

def project(kind,orders,invoices,allocations,payments,notes,refunds,rates):
    ik=kind+'_invoice_id';pk=kind+'_payment_id';ck=kind+'_credit_note_id';rk=kind+'_refund_id';ok=('sales' if kind=='customer' else 'purchase')+'_order_id'
    def index(rows,key):
        m={r[key]:r for r in rows};h.require(len(m)==len(rows),'Duplicate '+key);return m
    om=index(orders,ok);im=index(invoices,ik);pm=index(payments,pk);cm=index(notes,ck);index(refunds,rk)
    selected={k:om[r[ok]] for k,r in im.items() if r[ok] in om}; links=defaultdict(set)
    for a in allocations:
        h.require(a[ik] in im and a[pk] in pm,'Orphan allocation');links[a[pk]].add(a[ik])
    assigned={}
    for p,ids in links.items():
        if ids & selected.keys():
            h.require(len(ids)==1,'Mixed invoice payment requires split');assigned[p]=selected[next(iter(ids))]
    rows=[];sign=1 if kind=='customer' else -1
    def add(r,key,typ,day,o,direction):
        h.require(r['currency_code']=='GBP','Non-GBP baseline');c=o['currency_code'];v=s.q(D(r['amount'])/D(o['exchange_rate_to_gbp']));h.require(v>0,'Zero projected cash');rate=s.rate(rates,c,r[day]);rows.append(dict(source_type=kind+'_'+typ,source_id=r[key],currency_code=c,payment_date=r[day],original_bank_account_id=r['bank_account_id'],original_amount_gbp=str(D(r['amount'])*direction),signed_cash_foreign=str(v*direction),settlement_rate=str(rate),signed_cash_gbp=str(s.q(v*rate)*direction)))
    for p,o in assigned.items():add(pm[p],pk,'payment','payment_date',o,sign)
    for r in refunds:
        p=r.get(pk);c=r.get(ck);o=assigned.get(p)
        if c in cm:
            h.require(cm[c][ik] in im,'Orphan credit invoice');co=selected.get(cm[c][ik]);h.require(o is None or co is None or o==co,'Mixed refund');o=o or co
        if o:add(r,rk,'refund','refund_date',o,-sign)
    return rows

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cal=(root/'data/calibration/development').resolve();g=h.load(reports/'phase09l4c_development_fx_settlement_plan.json');p=h.load(reports/'phase09l4b_development_fx_pricing_plan.json');cap=h.load(reports/'phase09l3b_development_capital_integration.json');w=(root/g['workspace']).resolve();hashes={}
        for r,prefix in [(g,'fx_settlement_plan_'),(p,'fx_pricing_plan_')]:
            d=(root/r['plan_path']).resolve();h.require(d.parent==cal and d.name.startswith(prefix) and r['validation_pass'] and r==h.load(d/'manifest.json') and r['manifest_sha256']==cap['manifest_sha256'] and r['workspace']==cap['workspace'],'Invalid plan gate')
            for n,v in r['sha256'].items():
                f=(d/n).resolve();h.require(f.parent==d and h.digest(f)==v,'Plan checksum mismatch');hashes[f]=v
        h.require(w.parent==cal and w.name.startswith('capital_workspace_') and cap['validation_pass'] and cap==h.load(w/'reports/capital_integration_report.json') and g['pricing_plan_path']==p['plan_path'],'Invalid capital gate');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes[m]=h.digest(m);tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Source checksum mismatch');hashes[f]=t['sha256']
        def table(n):return h.read(w/tables[n]['path'])
        rates={}
        for r in table('exchange_rates'):
            if r['rate_type']=='SPOT' and r['quote_currency_code']=='GBP':
                k=(r['base_currency_code'],date.fromisoformat(r['effective_date']));v=D(r['exchange_rate']);h.require(k not in rates and v.is_finite() and v>0,'Invalid rate');rates[k]=v
        rows=[]
        for kind,order in [('customer','sales'),('supplier','purchase')]:
            rows+=project(kind,h.read(root/p['plan_path']/(order+'_order_plan.csv')),table(kind+'_invoices'),table(kind+'_payment_allocations'),table(kind+'_payments'),table(kind+'_credit_notes'),table(kind+'_refunds'),rates)
        h.require(bool(rows),'Empty cash projection');fund=s.funding(rows);out=Path(tempfile.mkdtemp(prefix='fx_cashflow_plan_',dir=cal));f=out/'foreign_cashflows.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        from collections import Counter
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=g['workspace'],manifest_sha256=g['manifest_sha256'],settlement_plan_path=g['plan_path'],plan_path=str(out.relative_to(root)),cashflow_counts=dict(Counter(x['source_type'] for x in rows)),funding={c:{'minimum_opening_projected_foreign':v['minimum_opening_foreign_allocated_only'],'net_cash_foreign':v['net_cash_foreign']} for c,v in fund.items()},sha256={f.name:h.digest(f)},baseline_unchanged=True,bank_funding_final=False,fx_integration_complete=False,database_loaded=False,scope='Full payment amounts for linked invoices and associated refunds; unlinked advances remain GBP; indicative order-rate conversion, not final invoice-line or bank valuation evidence');h.save(out/'manifest.json',r);h.save(reports/'phase09l4c2_development_fx_cashflow_plan.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
