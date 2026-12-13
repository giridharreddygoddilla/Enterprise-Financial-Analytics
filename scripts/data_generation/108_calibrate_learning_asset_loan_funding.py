"""Probe asset and loan events and calculate combined GBP funding, without rebasing data."""
import argparse,csv,json,sys,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_CEILING
from collections import defaultdict

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve()
    def module(path):
        spec=importlib.util.spec_from_file_location(path.stem,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
    m=module(Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));req=m.require
    prior=root/'reports/phase09l6o_learning_capital_probe.json';r=m.load(prior);req(r['validation_pass'] and r['ebitda_target_pass'] and r['profile']=='learning','Capital probe not passed')
    parent=(root/r['workspace']).resolve();req(parent.parent==(root/'data/calibration/learning').resolve() and parent.name.startswith('capital_probe_learning_'),'Unsafe workspace')
    deps,counts,files,ms=m.inspect(parent/'data/generated/learning',m.FOLDERS+['expenses','bank_transactions']);req(deps==r['manifest_sha256'] and sum(counts.values())==r['total_rows'] and len(counts)==42,'Manifest mismatch')
    config=parent/'config/learning.json';req(m.sha(config)==r['configuration_sha256'],'Config mismatch');cfg=m.load(config);files[config]=m.sha(config);files[prior]=m.sha(prior)
    cfg['targets'].update(fixed_assets=60,fixed_asset_categories=5,loans=4)
    paths={f.stem:f for f in files if f.suffix=='.csv'}
    def read(name):
        with paths[name].open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    masters={k:read(k) for k in ('bank_accounts','employees','accounts','fiscal_periods')}; scripts=parent/'scripts/data_generation';sys.path.insert(0,str(scripts))
    outputs=[]
    for i in (25,26):
        matches=list(scripts.glob(f'{i}_*.py'));req(len(matches)==1,'Missing generator '+str(i));files[matches[0]]=m.sha(matches[0]);outputs.append(module(matches[0]).build(cfg,masters))
    assets,ae,ar=outputs[0];loans,le,lr=outputs[1];banks={x['bank_account_id']:D(x['opening_balance']) for x in masters['bank_accounts']}; flows=defaultdict(lambda:D(0)); gross=defaultdict(lambda:D(0));
    for x in read('bank_transactions'):flows[x['bank_account_id'],x['transaction_date']]+=D(x['amount']);gross[x['bank_account_id'],x['transaction_date']]+=min(D(0),D(x['amount']))
    for x in ae+le:
        if not x['bank_account_id']:continue
        k=str(x['bank_account_id']);day=str(x['posting_date']);kind=x['event_type'];req(k in banks and kind in ('ACQUISITION','DRAWDOWN','PRINCIPAL_REPAYMENT','INTEREST_PAYMENT'),'Invalid capital cash event');v=D(x['amount_gbp'])*(1 if kind=='DRAWDOWN' else -1);flows[k,day]+=v;gross[k,day]+=min(D(0),v)
    running=dict.fromkeys(banks,D(0));low=running.copy()
    for (k,day),v in sorted(flows.items(),key=lambda x:(x[0][1],x[0][0])):
        low[k]=min(low[k],running[k]+gross[k,day]);running[k]+=v
    req(sum(running.values())==D(r['bank_reconciliation']['closing_gbp'])-sum(banks.values())-D(ar['capex_gbp'])+D(lr['net_cash_gbp']),'Combined cash bridge mismatch')
    funding={k:((max(D(0),-low[k])+D(5000))/100).to_integral_value(rounding=ROUND_CEILING)*100 for k in banks};req(all(funding[k]+low[k]>=5000 for k in banks),'Funding buffer failure')
    req(all(m.sha(f)==h for f,h in files.items()),'Input changed')
    result=dict(validation_pass=True,profile='learning',workspace=r['workspace'],capital_probe_sha256=m.sha(prior),proposed_targets={k:cfg['targets'][k] for k in ('fixed_assets','fixed_asset_categories','loans')},projected_rows={k:len(v) for k,v in (assets|loans).items()},asset_reconciliation=ar,loan_reconciliation=lr,proposed_opening_cash_by_bank_gbp={k:str(v) for k,v in funding.items()},proposed_opening_cash_gbp=str(sum(funding.values())),projected_closing_cash_gbp=str(sum(funding.values())+sum(running.values())),conservative_minimum_by_bank_gbp={k:str(funding[k]+low[k]) for k in banks},capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='In-memory original asset and loan builders; conservative daily outflows before inflows, GBP5000 reserve rounded up to GBP100. Excludes internal transfers and FX; no CSV generation or opening rebase. Commercial payment realism remains unresolved.')
    dest=root/'reports/phase09l6p_learning_asset_loan_funding.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
