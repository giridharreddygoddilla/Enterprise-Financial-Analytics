"""Replay GBP liquidity after indicative FX cash rerouting; no posting or mutation."""
import argparse, csv, json, os, tempfile, importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_CEILING
from collections import Counter
spec=importlib.util.spec_from_file_location('readiness',Path(__file__).with_name('54_validate_fx_readiness.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

def replay(banks,tx,flows,reserve=D(10000)):
    opening={r['bank_account_id']:D(r['opening_balance']) for r in banks}
    h.require(len(opening)==len(banks) and all(r['currency_code']=='GBP' for r in banks),'Invalid banks')
    original=opening.copy(); projected=opening.copy(); low=opening.copy(); oldlow=opening.copy(); seen=set(); matched=set()
    lookup={r['source_type'].upper()+':'+r['source_id']:r for r in flows}
    h.require(len(lookup)==len(flows),'Duplicate projected cash source')
    foreign={c:D(0) for c in ('EUR','USD')}; foreign_low=foreign.copy(); rows=[]
    for r in sorted(tx,key=lambda r:(r['transaction_date'],int(r['bank_transaction_id']))):
        k=r['bank_account_id']; i=r['bank_transaction_id']; v=D(r['amount']); ref=r['transaction_reference']
        h.require(i not in seen and k in opening and r['currency_code']=='GBP' and D(r['exchange_rate_to_gbp'])==1,'Invalid baseline transaction');seen.add(i)
        original[k]+=v;oldlow[k]=min(oldlow[k],original[k]);h.require(original[k]==D(r['statement_balance']),'Baseline statement mismatch')
        if ref in lookup:
            f=lookup[ref];c=f['currency_code'];a=D(f['signed_cash_foreign']);h.require(ref not in matched and f['original_bank_account_id']==k and f['payment_date']==r['transaction_date'] and D(f['original_amount_gbp'])==v and c in foreign and a*v>0,'Cash source mismatch '+ref);matched.add(ref)
            foreign[c]+=a;foreign_low[c]=min(foreign_low[c],foreign[c]);rows.append(dict(transaction_reference=ref,transaction_date=r['transaction_date'],original_bank_account_id=k,currency_code=c,signed_cash_foreign=str(a),projected_foreign_balance=str(foreign[c])))
        else: projected[k]+=v;low[k]=min(low[k],projected[k])
    h.require(matched==set(lookup),'Unmatched projected cash sources')
    gbp={k:dict(opening_gbp=str(opening[k]),baseline_minimum_gbp=str(oldlow[k]),projected_minimum_gbp=str(low[k]),projected_closing_gbp=str(projected[k]),additional_opening_gbp=str((max(D(0),reserve-low[k])/100).to_integral_value(rounding=ROUND_CEILING)*100)) for k in opening}
    fx={c:dict(minimum_opening_foreign=str(-foreign_low[c]),net_cash_foreign=str(foreign[c])) for c in foreign}
    return gbp,fx,rows

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');g=h.load(reports/'phase09l4c2_development_fx_cashflow_plan.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();p=(root/g['plan_path']).resolve()
        h.require(w.parent==p.parent==cal and w.name.startswith('capital_workspace_') and p.name.startswith('fx_cashflow_plan_'),'Invalid paths')
        h.require(cap['validation_pass'] and cap['capital_integration_complete'] and g['validation_pass'] and g['baseline_unchanged'] and cap['workspace']==g['workspace'] and cap['manifest_sha256']==g['manifest_sha256'] and cap==h.load(w/'reports/capital_integration_report.json') and g==h.load(p/'manifest.json'),'Invalid evidence')
        m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Source checksum mismatch');hashes[f]=t['sha256']
        f=p/'foreign_cashflows.csv';h.require(h.digest(f)==g['sha256'][f.name],'Cash plan checksum mismatch');hashes[f]=h.digest(f);flows=h.read(f);h.require(dict(Counter(r['source_type'] for r in flows))==g['cashflow_counts'],'Cash flow counts mismatch')
        gbp,fx,rows=replay(h.read(w/tables['bank_accounts']['path']),h.read(w/tables['bank_transactions']['path']),flows)
        h.require(all(D(v['baseline_minimum_gbp'])==D(cap['minimum_bank_balances_gbp'][k]) for k,v in gbp.items()),'Capital evidence mismatch')
        h.require(all(D(v['net_cash_foreign'])==D(g['funding'][c]['net_cash_foreign']) for c,v in fx.items()),'Foreign cash mismatch')
        out=Path(tempfile.mkdtemp(prefix='fx_bank_funding_plan_',dir=cal));f=out/'rerouted_cashflows.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed')
        r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],cashflow_plan_path=g['plan_path'],plan_path=str(out.relative_to(root)),matched_cashflows=len(rows),gbp_accounts=gbp,foreign_accounts=fx,projected_gbp_reserve_pass=all(D(v['additional_opening_gbp'])==0 for v in gbp.values()),sha256={f.name:h.digest(f)},baseline_unchanged=True,bank_funding_final=False,fx_integration_complete=False,database_loaded=False,scope='Fixed historical GBP transfer schedule; indicative cash rerouting only; no bank creation, repricing, dynamic transfers or posting')
        h.save(out/'manifest.json',r);h.save(reports/'phase09l4c3_development_fx_bank_funding.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
