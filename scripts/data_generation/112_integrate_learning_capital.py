"""Rebase learning opening capital and generate banking, asset and loan tables."""
import argparse,csv,json,importlib.util,shutil,subprocess,sys,tempfile
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve();reports=root/'reports'
    spec=importlib.util.spec_from_file_location('stage105',Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);req=m.require
    prior=reports/'phase09l6s_learning_revised_funding.json';payment=reports/'phase09l6r_learning_payment_integration.json';g=m.load(prior);q=m.load(payment)
    req(g['validation_pass'] and g['independent_subledger_replay_complete'] and g['conditional_late_payment_target_pass'] and q['validation_pass'] and g['profile']==q['profile']=='learning' and g['payment_integration_sha256']==m.sha(payment) and g['workspace']==q['workspace'],'Evidence mismatch')
    parent=(root/g['workspace']).resolve();req(parent.parent==(root/'data/calibration/learning').resolve() and parent.name.startswith('payment_learning_'),'Unsafe workspace')
    folders=m.FOLDERS+['expenses','bank_transactions'];deps,counts,files,ms=m.inspect(parent/'data/generated/learning',folders);req(deps==q['manifest_sha256'] and sum(counts.values())==q['total_rows'],'Manifest mismatch')
    config=parent/'config/learning.json';req(m.sha(config)==q['configuration_sha256'],'Config mismatch');files.update({config:m.sha(config),prior:m.sha(prior),payment:m.sha(payment)})
    funding={k:D(v) for k,v in g['proposed_opening_cash_by_bank_gbp'].items()};total=sum(funding.values());req(total==D(g['proposed_opening_cash_gbp']) and all(v>=5000 for v in funding.values()),'Funding mismatch')
    work=Path(tempfile.mkdtemp(prefix='capital_learning_',dir=parent.parent));shutil.copytree(parent,work,dirs_exist_ok=True);print('Workspace:',work,flush=True)
    for f,h in files.items():
        if f.is_relative_to(parent):req(m.sha(work/f.relative_to(parent))==h,'Copy mismatch')
    base=work/'data/generated/learning';scripts=work/'scripts/data_generation';cfg=m.load(config);cfg['targets'].update(fixed_assets=60,fixed_asset_categories=5,loans=4,bank_transfers=20,bank_reconciliations=720)
    def save(p,x):p.write_text(json.dumps(x,indent=2),encoding='utf-8')
    save(work/'config/learning.json',cfg)
    def read(p):
        with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    def write(p,rows):
        with p.open('w',encoding='utf-8',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    opening=base/'opening_balances';manifest=m.load(opening/'manifest.json');banks=read(opening/'bank_accounts.csv');lines=read(opening/'journal_entry_lines.csv');req(set(funding)=={b['bank_account_id'] for b in banks},'Bank coverage mismatch')
    for b in banks:
        k=b['bank_account_id'];old=D(b['opening_balance']);b['opening_balance']=str(funding[k]);debit=[x for x in lines if x['bank_account_id']==k and x['account_id']==b['account_id'] and D(x['debit_amount_gbp'])==old and D(x['credit_amount_gbp'])==0];req(len(debit)==1,'Opening debit mismatch');pair=[x for x in lines if x['journal_entry_id']==debit[0]['journal_entry_id']];req(len(pair)==2,'Opening journal pair mismatch');credit=next(x for x in pair if x is not debit[0]);req(D(credit['credit_amount_gbp'])==old and D(credit['debit_amount_gbp'])==0 and credit['bank_account_id'] in ('',r'\N'),'Opening credit mismatch')
        for x in pair:
            for field in ('debit_amount','credit_amount','debit_amount_gbp','credit_amount_gbp'):
                if D(x[field]):req(D(x[field])==old,'Opening amount mismatch');x[field]=str(funding[k])
    for name,rows in [('bank_accounts',banks),('journal_entry_lines',lines)]:
        path=opening/(name+'.csv');write(path,rows);manifest['sha256'][name]=m.sha(path)
    stock=D(manifest['opening_reconciliation']['inventory_gbp']);equity=total+stock;req(sum(D(x['debit_amount_gbp']) for x in lines)==sum(D(x['credit_amount_gbp']) for x in lines)==equity,'Opening trial balance mismatch');manifest['opening_reconciliation'].update(cash_gbp=str(total),equity_gbp=str(equity),debits_gbp=str(equity),credits_gbp=str(equity));save(opening/'manifest.json',manifest)
    # Refresh dependency metadata only; preserve all operational and commercial CSVs.
    for folder in folders[5:-1]:
        path=base/folder/'manifest.json';x=m.load(path)
        if 'upstream_manifest_sha256' in x:x['upstream_manifest_sha256']={k:m.sha(base/k/'manifest.json') for k in x['upstream_manifest_sha256']}
        save(path,x)
    runner_path=next(scripts.glob('34_*.py'));spec=importlib.util.spec_from_file_location('runner',runner_path);runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
    for i,folder in enumerate(folders[:-1]):save(work/'reports'/runner.STAGES[i][1].format(profile='learning'),m.load(base/folder/'manifest.json'))
    shutil.rmtree(base/'bank_transactions')
    # Use a lower transfer reserve consistent with the new funding policy.
    transfer=next(scripts.glob('23_*.py'));source=transfer.read_text(encoding='utf-8-sig');req(source.count('balances[src]-D(10000)')==1,'Unexpected transfer policy');transfer.write_text(source.replace('balances[src]-D(10000)','balances[src]-D(5000)'),encoding='utf-8')
    allfolders=folders+['bank_transfers','bank_reconciliations','fixed_assets','loans']
    for stage in range(22,27):
        name,template=runner.STAGES[stage-8];log=work/'reports'/f'capital_stage_{stage}.log';print('Running stage',stage,flush=True)
        with log.open('w',encoding='utf-8') as f:proc=subprocess.run([sys.executable,str(scripts/name),'--profile','learning'],cwd=work,stdout=f,stderr=subprocess.STDOUT,timeout=1800)
        req(proc.returncode==0,f'Stage {stage} failed: {log}');m.inspect(base,allfolders[:stage-7])
    d,c,ff,mm=m.inspect(base,allfolders);req(len(c)==51,'Unexpected table coverage');req(all(c[k]==v for k,v in g['projected_rows'].items()),'Capital row projection mismatch');req(mm['fixed_assets']['asset_reconciliation']==g['asset_reconciliation'] and mm['loans']['loan_reconciliation']==g['loan_reconciliation'],'Capital projection mismatch')
    for f,h in files.items():
        if f.is_relative_to(parent) and f.suffix=='.csv' and f.parent.name!='bank_transactions' and f.name not in ('bank_accounts.csv','journal_entry_lines.csv'):req(m.sha(work/f.relative_to(parent))==h,'Preserved CSV changed: '+str(f))
    flows=defaultdict(lambda:D(0));outflows=defaultdict(lambda:D(0))
    def add(k,day,v):flows[k,day]+=v;outflows[k,day]+=min(D(0),v)
    for r in read(base/'bank_transfers/bank_transactions.csv'):add(r['bank_account_id'],r['transaction_date'],D(r['amount']))
    for folder,name in [('fixed_assets','fixed_asset_accounting_events'),('loans','loan_accounting_events')]:
        for r in read(base/folder/(name+'.csv')):
            if r['bank_account_id']:add(r['bank_account_id'],r['posting_date'],D(r['amount_gbp'])*(1 if r['event_type']=='DRAWDOWN' else -1))
    running=funding.copy();low=funding.copy()
    for (k,day),v in sorted(flows.items(),key=lambda x:(x[0][1],x[0][0])):low[k]=min(low[k],running[k]+outflows[k,day]);running[k]+=v
    req(sum(running.values())==D(g['projected_closing_cash_gbp']),'Combined cash bridge mismatch');req(all(m.sha(f)==h for f,h in files.items()),'Parent changed')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=g['workspace'],revised_funding_sha256=m.sha(prior),stages_passed=list(range(22,27)),table_count=len(c),total_rows=sum(c.values()),manifest_sha256=d,configuration_sha256=m.sha(work/'config/learning.json'),opening_cash_gbp=str(total),opening_inventory_gbp=str(stock),opening_equity_gbp=str(equity),projected_closing_cash_gbp=str(sum(running.values())),conservative_minimum_by_bank_gbp={k:str(v) for k,v in low.items()},reserve_target_pass=all(v>=5000 for v in low.values()),negative_balance_projection=any(v<0 for v in low.values()),capital_rebase_complete=True,capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='Opening rebase and stages 22–26; 20 internal transfers with GBP5000 donor reserve; combined cash projection only, GL and integrated bank statements pending. Reserve shortfalls require review before GL integration.')
    dest=reports/'phase09l6t_learning_capital_integration.json';save(dest,result);print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as e:raise SystemExit('BLOCKED: '+str(e))
