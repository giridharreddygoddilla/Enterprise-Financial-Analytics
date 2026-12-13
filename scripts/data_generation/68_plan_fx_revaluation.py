"""Terminal-date FX valuation bridge, not journal entries or interim reporting."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def value(cur,amount,carrying,sign,day,rates):
    h.require(cur in ('EUR','USD') and amount>=0 and carrying>=0 and (amount!=0 or carrying==0),'Invalid monetary position')
    for age in range(8):
        effective=day-timedelta(days=age)
        if (cur,effective) in rates:break
    else:raise ValueError('Missing closing rate '+cur)
    rate=rates[cur,effective];closing=q(amount*rate)
    return dict(currency_code=cur,valuation_date=str(day),rate_date=str(effective),exchange_rate_to_gbp=str(rate),remaining_foreign=str(amount),historical_carrying_gbp=str(carrying),closing_value_gbp=str(closing),position_sign=sign,net_fx_gain_gbp=str(sign*(closing-carrying)))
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
        b,bp=gate('4d6_development_fx_bank_integration');r,rp=gate('4d9_development_fx_realised_bridge');h.require(r['bank_workspace']==b['plan_path'],'Bank dependency mismatch')
        cfg=w/'config/development.json';hashes[cfg]=h.digest(cfg);day=date.fromisoformat(h.load(cfg)['end_date']);rates={}
        for x in h.read(w/tables['exchange_rates']['path']):
            if x['rate_type']=='SPOT' and x['quote_currency_code']=='GBP' and x['base_currency_code'] in ('EUR','USD'):
                k=(x['base_currency_code'],date.fromisoformat(x['effective_date']));v=D(x['exchange_rate']);h.require(k not in rates and v.is_finite() and v>0,'Invalid rate');rates[k]=v
        rows=[];seen=set()
        for side in ('customer','supplier'):
            for x in h.read(rp/(side+'_open_carrying_values.csv')):
                typ=x['document_type'];key=(side,typ,x['document_id']);h.require(key not in seen and typ in ('invoice','payment','credit_note') and date.fromisoformat(x['document_date'])<=day,'Invalid document');seen.add(key)
                sign=(1 if typ=='invoice' else -1)*(1 if side=='customer' else -1)
                v=value(x['currency_code'],D(x['remaining_foreign']),D(x['remaining_carrying_gbp']),sign,day,rates)
                if D(v['remaining_foreign']):rows.append(dict(position_type=side+'_'+typ,position_id=x['document_id'],**v))
        totals=defaultdict(lambda:D(0));cash=defaultdict(lambda:D(0));ids=set()
        for x in h.read(bp/'bank_transactions.csv'):
            h.require(x['bank_transaction_id'] not in ids and date.fromisoformat(x['transaction_date'])<=day,'Invalid bank transaction');ids.add(x['bank_transaction_id']);k=x['bank_account_id'];h.require(x['currency_code']==b['bank_accounts'][k]['currency'],'Bank currency mismatch');a=D(x['amount']);cash[k]+=a;totals[k]+=q(a*D(x['exchange_rate_to_gbp']))
        for k,x in b['bank_accounts'].items():
            if x['currency']=='GBP':continue
            h.require(D(x['opening'])==0 and cash[k]==D(x['closing']) and totals[k]==D(x['net_transaction_value_gbp']),'Bank bridge mismatch')
            rows.append(dict(position_type='bank',position_id=k,**value(x['currency'],cash[k],totals[k],1,day,rates)))
        out=Path(tempfile.mkdtemp(prefix='fx_revaluation_bridge_',dir=cal));f=out/'closing_fx_valuation.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        sums=defaultdict(lambda:D(0));counts=defaultdict(int)
        for x in rows:sums[x['position_type']]+=D(x['net_fx_gain_gbp']);counts[x['position_type']]+=1
        h.require(all(h.digest(p)==v for p,v in hashes.items()),'Source changed')
        result=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],bank_workspace=b['plan_path'],realised_bridge=r['plan_path'],plan_path=str(out.relative_to(root)),valuation_date=str(day),position_counts=dict(counts),net_fx_gain_by_position_gbp={k:str(v) for k,v in sums.items()},net_terminal_fx_gain_gbp=str(sum(sums.values())),sha256={f.name:h.digest(f)},baseline_unchanged=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Terminal valuation only; bank difference includes cumulative disposal FX, not separately classified realised/unrealised; advances assumed monetary pending review; no interim revaluation or posting. Do not load.')
        h.save(out/'manifest.json',result);h.save(reports/'phase09l4d10_development_fx_revaluation.json',result);print(json.dumps(result,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
