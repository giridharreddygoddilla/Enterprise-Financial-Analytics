"""Foreign cash carrying value bridge, not journal entries or interim reporting."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def replay(rows,currency):
    units=carrying=realised=net=D(0);events=[];seen=set()
    for x in rows:
        ident=x['bank_transaction_id'];a=D(x['amount']);rate=D(x['exchange_rate_to_gbp'])
        h.require(ident not in seen and x['currency_code']==currency and a.is_finite() and rate.is_finite() and rate>0 and a!=0,'Invalid cash event');seen.add(ident)
        spot=q(a*rate);net+=spot;gain=D(0);released=D(0)
        if a>0:carrying+=spot
        else:
            h.require(-a<=units,'Negative cash '+ident)
            released=carrying if -a==units else q(carrying*(-a)/units)
            carrying-=released;gain=-spot-released;realised+=gain
        units+=a
        h.require(carrying>=0 and (units!=0 or carrying==0),'Invalid carrying balance')
        events.append(dict(bank_transaction_id=ident,bank_account_id=x['bank_account_id'],transaction_date=x['transaction_date'],currency_code=currency,amount_foreign=str(a),spot_signed_gbp=str(spot),released_carrying_gbp=str(released),realised_gain_gbp=str(gain),closing_foreign=str(units),closing_carrying_gbp=str(carrying)))
    h.require(carrying==net+realised,'Carrying identity failed')
    return events,units,carrying,realised,net
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(w.parent==cal and cap['validation_pass'] and h.digest(m)==cap['manifest_sha256'],'Capital gate');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']}
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        b,bp=gate('4d6_development_fx_bank_integration');v,vp=gate('4d10_development_fx_revaluation');h.require(v['bank_workspace']==b['plan_path'],'Bank dependency mismatch')
        positions={x['position_id']:x for x in h.read(vp/'closing_fx_valuation.csv') if x['position_type']=='bank'}
        tx=h.read(bp/'bank_transactions.csv');rows=[];summary={}
        for k,position in positions.items():
            bank=b['bank_accounts'][k];h.require(D(bank['opening'])==0,'Nonzero opening unsupported')
            selected=sorted((x for x in tx if x['bank_account_id']==k),key=lambda x:(x['transaction_date'],int(x['bank_transaction_id'])))
            events,units,carrying,realised,net=replay(selected,bank['currency']);rows.extend(events)
            closing=D(position['closing_value_gbp']);unrealised=closing-carrying
            h.require(units==D(bank['closing'])==D(position['remaining_foreign']) and net==D(position['historical_carrying_gbp'])==D(bank['net_transaction_value_gbp']),'Bank closing mismatch')
            h.require(realised+unrealised==D(position['net_fx_gain_gbp']),'FX decomposition mismatch')
            summary[k]=dict(currency=bank['currency'],closing_foreign=str(units),carrying_gbp=str(carrying),closing_gbp=str(closing),realised_gain_gbp=str(realised),unrealised_gain_gbp=str(unrealised),combined_gain_gbp=str(realised+unrealised))
        h.require(set(positions)=={k for k,x in b['bank_accounts'].items() if x['currency']!='GBP'},'Missing bank position')
        out=Path(tempfile.mkdtemp(prefix='fx_bank_carrying_bridge_',dir=cal));f=out/'bank_fx_carrying_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        h.require(all(h.digest(p)==v for p,v in hashes.items()),'Source changed')
        result=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],bank_workspace=b['plan_path'],revaluation_bridge=v['plan_path'],plan_path=str(out.relative_to(root)),event_count=len(rows),bank_accounts=summary,net_realised_bank_gain_gbp=str(sum(D(x['realised_gain_gbp']) for x in summary.values())),net_unrealised_bank_gain_gbp=str(sum(D(x['unrealised_gain_gbp']) for x in summary.values())),sha256={f.name:h.digest(f)},baseline_unchanged=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Historical weighted average foreign cash carrying value; terminal revaluation only, no interim valuation or posting. Do not load.')
        h.save(out/'manifest.json',result);h.save(reports/'phase09l4d11_development_fx_bank_carrying.json',result);print(json.dumps(result,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
