"""Recompute cash flows from repriced subledger, and replay bank funding."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal as D
from collections import Counter

def module(name):
    s=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+'.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
b=module('58_plan_fx_bank_funding');h=b.h
from decimal import ROUND_HALF_UP

def q(v):return v.quantize(D('.01'),rounding=ROUND_HALF_UP)

def revalue(rows,old,rates):
    lookup={(r['source_type'],r['source_id']):r for r in old};h.require(len(lookup)==len(old),'Duplicate prior cash source');out=[];seen=set()
    for r in rows:
        if r['source_type'] not in ('customer_payment','supplier_payment','customer_refund','supplier_refund'):continue
        k=(r['source_type'],r['source_id']);h.require(k in lookup and k not in seen,'Unexpected cash source');seen.add(k);x=lookup[k].copy();c=r['currency_code'];h.require(c==x['currency_code'] and D(r['original_gbp'])==abs(D(x['original_amount_gbp'])),'Cash identity mismatch');day=date.fromisoformat(x['payment_date']);amount=D(r['amount_foreign']);h.require(amount>0,'Zero cash amount requires explicit handling')
        for age in range(5):
            rd=day-timedelta(days=age)
            if (c,rd) in rates:break
        else:raise ValueError('Missing settlement rate')
        rate=rates[c,rd];h.require(rate==D(x['settlement_rate']),'Prior settlement rate mismatch');signed=amount if D(x['original_amount_gbp'])>0 else -amount;x.update(signed_cash_foreign=str(signed),signed_cash_gbp=str(q(signed*rate)),rate_date=rd.isoformat());out.append(x)
    h.require(seen==set(lookup),'Missing cash source');return out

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
        s,sp=gate('4d2_development_fx_subledger_plan');i,ip=gate('4d1_development_fx_invoice_lines');f,fp=gate('4c3_development_fx_bank_funding');c,cp=gate('4c2_development_fx_cashflow_plan');h.require(s['invoice_plan_path']==i['plan_path'] and i['bank_funding_plan_path']==f['plan_path'] and f['cashflow_plan_path']==c['plan_path'],'Dependency mismatch')
        def table(n):return h.read(w/tables[n]['path'])
        rates={}
        for r in table('exchange_rates'):
            if r['rate_type']=='SPOT' and r['quote_currency_code']=='GBP':
                k=(r['base_currency_code'],date.fromisoformat(r['effective_date']));v=D(r['exchange_rate']);h.require(k not in rates and v.is_finite() and v>0,'Invalid rate');rates[k]=v
        rows=revalue(h.read(sp/'customer_subledger_plan.csv')+h.read(sp/'supplier_subledger_plan.csv'),h.read(cp/'foreign_cashflows.csv'),rates);gbp,fx,rerouted=b.replay(table('bank_accounts'),table('bank_transactions'),rows);h.require(len(rows)==f['matched_cashflows'],'Cash count mismatch')
        for k,v in gbp.items():
            h.require(v==f['gbp_accounts'][k],'GBP rerouting changed unexpectedly');v['adjusted_minimum_gbp']=str(D(v['projected_minimum_gbp'])+D(v['additional_opening_gbp']))
        out=Path(tempfile.mkdtemp(prefix='fx_revalued_cashflow_plan_',dir=cal));files={}
        for name,data in [('foreign_cashflows.csv',rows),('rerouted_cashflows.csv',rerouted)]:
            p=out/name
            with p.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(data[0]));writer.writeheader();writer.writerows(data)
            files[name]=h.digest(p)
        h.require(all(h.digest(p)==v for p,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],subledger_plan_path=s['plan_path'],plan_path=str(out.relative_to(root)),cashflow_counts=dict(Counter(x['source_type'] for x in rows)),gbp_accounts=gbp,foreign_accounts=fx,adjusted_gbp_reserve_pass=all(D(v['adjusted_minimum_gbp'])>=10000 for v in gbp.values()),sha256=files,baseline_unchanged=True,bank_funding_final=False,fx_integration_complete=False,database_loaded=False,scope='Repriced candidate cash amounts at historical settlement rates; fixed transfers; no credit tax split, bank creation or posting');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d3_development_fx_revalued_cashflows.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
