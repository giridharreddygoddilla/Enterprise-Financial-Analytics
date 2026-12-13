"""Rebase opening capital in an isolated copy, then regenerate all financial stages."""
import argparse, csv, json, os, shutil, subprocess, sys, importlib.util
import time

def retry_replace(src, dst, *args, **kwargs):
    for attempt in range(10):
        try:
            return _original_replace(src, dst, *args, **kwargs)
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 9:
                raise
            time.sleep(min(0.5 * 2**attempt, 5))

_original_replace = os.replace

# Run each stage with bounded retries for transient Windows directory rename locks.
STAGE_BOOTSTRAP = """import os, sys, time, runpy
original = os.rename
def rename(src, dst, *args, **kwargs):
    for attempt in range(10):
        try:
            return original(src, dst, *args, **kwargs)
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 9 or os.path.exists(dst):
                raise
            print('Directory rename retry', attempt + 1, str(exc), flush=True)
            time.sleep(min(0.5 * 2**attempt, 5))
os.rename = rename
original_replace = os.replace
def replace(src, dst, *args, **kwargs):
    for attempt in range(10):
        try:
            return original_replace(src, dst, *args, **kwargs)
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 9:
                raise
            time.sleep(min(0.5 * 2**attempt, 5))
os.replace = replace
path = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(path))
runpy.run_path(path, run_name='__main__')
"""
from pathlib import Path
from decimal import Decimal as D
from datetime import datetime, timezone

def module(path):
    spec=importlib.util.spec_from_file_location('stage_'+path.stem,path)
    m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def preflight(source, scripts, amounts, reserve, read, load, digest, require):
    """Replay actual transfer generator and final cash ordering without writing files."""
    base=source/'data/generated/development'
    sys.path.insert(0,str(scripts))
    transfer=module(scripts/'23_generate_bank_transfers.py')
    cfg=load(source/'config/development.json'); cfg['profile']='development'
    def checked(folder,name):
        p=base/folder/(name+'.csv'); m=load(p.parent/'manifest.json')
        require(m['validation_pass'] and digest(p)==m['sha256'][name],'Preflight checksum '+name)
        return read(p)
    banks=checked('opening_balances','bank_accounts')
    external=checked('bank_transactions','bank_transactions')
    final=checked('integrated_bank_transactions','bank_transactions')
    original_transfers=checked('bank_transfers','bank_transactions')
    last=max(int(x['bank_transaction_id']) for x in original_transfers)
    additional=[x for x in final if int(x['bank_transaction_id'])>last]
    require(len(additional)+len(original_transfers)==len(final),'Unexpected integrated bank rows')
    masters=dict(accounts=checked('accounting_foundation','accounts'),employees=checked('organisation','employees'),bank_transactions=external)
    def replay(allocation):
        b=[dict(x,opening_balance=str(allocation[x['bank_account_id']])) for x in banks]
        closing=allocation.copy()
        for x in external: closing[x['bank_account_id']]+=D(x['amount'])
        prior=dict(closing_gbp=str(sum(closing.values())),accounts={k:dict(closing_gbp=str(v)) for k,v in closing.items()})
        tx,_,_,_=transfer.build(cfg,dict(masters,bank_accounts=b),prior)
        running=allocation.copy(); low=allocation.copy(); signature=[]
        for x in sorted(tx+additional,key=lambda x:(x['transaction_date'],int(x['bank_transaction_id']))):
            k=x['bank_account_id']; v=D(x['amount']); running[k]+=v; low[k]=min(low[k],running[k])
            signature.append((str(x['bank_transaction_id']),k,x['transaction_date'],v,running[k]))
        return low,signature
    original={x['bank_account_id']:D(x['opening_balance']) for x in banks}
    _,sig=replay(original)
    expected=[(x['bank_transaction_id'],x['bank_account_id'],x['transaction_date'],D(x['amount']),D(x['statement_balance'])) for x in sorted(final,key=lambda x:(x['transaction_date'],int(x['bank_transaction_id'])))]
    require(sig==expected,'Baseline transfer replay mismatch; refusing calibration')
    # A common buffer avoids chasing cash redistributed by the transfer policy.
    for buffer in range(0,50001,500):
        candidate={k:v+D(buffer) for k,v in amounts.items()}
        try: low,_=replay(candidate)
        except ValueError as exc:
            if str(exc) not in ('Insufficient liquidity for transfer','Negative historical balance'): raise
            continue
        if min(low.values())>=reserve:
            print('Preflight selected '+str(candidate)+'; minimum balances '+str(low),flush=True)
            return candidate,low
    raise ValueError('No feasible allocation within preflight search bound')

def main(root, override=None):
    scripts=root/'scripts/data_generation'; helper=module(scripts/'50_regenerate_calibrated_financials.py'); capital=module(scripts/'52_calibrate_opening_capital.py')
    load,digest,require,snapshot,save=helper.load,helper.digest,helper.require,helper.snapshot,helper.save
    reports=root/'reports'; lock=reports/'.generation_development.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    try:
        gate=load(reports/'phase09l2c3_development_financial_regeneration.json'); proposal=load(reports/'phase09l3a_development_opening_capital.json'); op=load(reports/'phase09l2c2_development_operational_integration.json')
        cal=root/'data/calibration/development'; source=(root/gate['workspace']).resolve(); operational=(root/op['workspace']).resolve(); base=root/'data/generated/development'
        require(source.parent==operational.parent==cal.resolve() and source.name.startswith('financial_workspace_') and operational.name.startswith('operational_workspace_'),'Invalid workspace')
        require(gate['validation_pass'] and proposal['validation_pass'] and op['validation_pass'] and proposal['workspace']==gate['workspace'] and proposal['manifest_sha256']==gate['manifest_sha256'],'Invalid gates')
        require(gate==load(source/'reports/financial_regeneration_report.json') and op==load(operational/'reports/integration_report.json'),'Evidence mismatch')
        mp=source/'data/generated/development/canonical_dataset_manifest.json'; require(digest(mp)==gate['manifest_sha256'],'Stale manifest')
        tables={t['table']:t for t in load(mp)['tables']}; require(len(tables)==53,'Table count')
        for t in tables.values(): require(digest(source/t['path'])==t['sha256'],'Checksum mismatch '+t['table'])
        def read(p):
            with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
        selected=proposal['selected']; reserve=D(selected['reserve_per_account_gbp']); rows,opening,closing=capital.analyse(read(source/tables['bank_accounts']['path']),read(source/tables['bank_transactions']['path']),reserve)
        require(rows==selected['accounts'] and opening==D(proposal['original_opening_cash_gbp']) and closing==D(proposal['original_closing_cash_gbp']),'Capital replay mismatch')
        amounts={r['bank_account_id']:D(r['proposed_opening']) for r in rows}; total=sum(amounts.values()); require(total==D(selected['opening_cash_gbp']),'Capital total mismatch')
        amounts,predicted=preflight(source,scripts,amounts,reserve,read,load,digest,require)
        total=sum(amounts.values())
        originals={p:snapshot(p) for p in (base,source,operational)}
        work=cal/('capital_workspace_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')); shutil.copytree(operational,work); shutil.copytree(scripts,work/'scripts/data_generation',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc')); logs=work/'logs'; logs.mkdir(exist_ok=True)
        target=work/'data/generated/development'; out=reports/'phase09l3b_development_capital_integration.json'; r=dict(validation_pass=False,profile='development',workspace=str(work.relative_to(root)),stages=[],calibration_applied=False,database_loaded=False)
        try:
            # Rebase the opening CSVs using exact decimal arithmetic; preserve stock and dimensions.
            folder=target/'opening_balances'; m=load(folder/'manifest.json'); old=read(folder/'bank_accounts.csv'); lines=read(folder/'journal_entry_lines.csv'); seen=set()
            for b in old:
                k=b['bank_account_id']; previous=D(b['opening_balance']); b['opening_balance']=str(amounts[k])
                debit=[x for x in lines if x['bank_account_id']==k and x['account_id']==b['account_id'] and D(x['debit_amount_gbp'])==previous and D(x['credit_amount_gbp'])==0]
                require(len(debit)==1,'Expected exactly one opening bank debit for '+k)
                pair=[x for x in lines if x['journal_entry_id']==debit[0]['journal_entry_id']]
                require(len(pair)==2,'Unexpected opening journal pair for '+k)
                credit=[x for x in pair if x is not debit[0]]
                require(len(credit)==1 and credit[0]['bank_account_id'] in ('',r'\N') and D(credit[0]['credit_amount_gbp'])==previous and D(credit[0]['debit_amount_gbp'])==0,'Unexpected opening equity credit for '+k)
                for x in pair:
                    for field in ('debit_amount','credit_amount','debit_amount_gbp','credit_amount_gbp'):
                        if D(x[field])!=0: require(D(x[field])==previous,'Unexpected opening amount'); x[field]=str(amounts[k])
                seen.add(k)
            require(seen==set(amounts),'Account coverage mismatch')
            for name,data in [('bank_accounts',old),('journal_entry_lines',lines)]:
                p=folder/(name+'.csv')
                with p.open('w',encoding='utf-8',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=list(data[0])); writer.writeheader(); writer.writerows(data)
                m['sha256'][name]=digest(p)
            stock=D(m['opening_reconciliation']['inventory_gbp']); equity=total+stock
            require(sum(D(x['debit_amount_gbp']) for x in lines)==sum(D(x['credit_amount_gbp']) for x in lines)==equity,'Opening journal imbalance')
            m['opening_reconciliation'].update(cash_gbp=str(total),equity_gbp=str(equity),debits_gbp=str(equity),credits_gbp=str(equity)); save(folder/'manifest.json',m)
            runner=module(scripts/'34_run_generation_pipeline.py'); stages=runner.STAGES
            save(work/'reports'/stages[4][1].format(profile='development'),m)
            # Operational data are unchanged; refresh only upstream dependency hashes.
            for idx,name in [(5,'procurement'),(6,'sales'),(7,'inventory')]:
                p=target/name/'manifest.json'; a=load(p)
                for dep in a['upstream_manifest_sha256']:a['upstream_manifest_sha256'][dep]=digest(target/dep/'manifest.json')
                save(p,a); save(work/'reports'/stages[idx][1].format(profile='development'),a)
            for name,template in stages[8:]:
                expected=work/'reports'/template.format(profile='development'); require(not expected.exists(),'Stale report '+name); log=logs/(name+'.log'); item=dict(script=name,status='RUNNING',log=str(log.relative_to(root))); r['stages'].append(item); save(out,r); print('Running '+name,flush=True)
                with log.open('wb') as f: result=subprocess.run([sys.executable,'-c',STAGE_BOOTSTRAP,str(work/'scripts/data_generation'/name),'--profile','development'],cwd=work,stdout=f,stderr=subprocess.STDOUT)
                item.update(returncode=result.returncode,status='FAIL'); require(result.returncode==0,'Stage failed: '+str(log)); require(load(expected)['validation_pass'] is True,'Stage validation failed'); item.update(status='PASS',report_sha256=digest(expected)); save(out,r)
            final=load(work/'reports'/stages[-1][1].format(profile='development')); fs=final['financial_statements_gbp']; manifest=target/'canonical_dataset_manifest.json'; require(digest(manifest)==final['manifest_sha256'],'Final manifest mismatch')
            paths={t['table']:t for t in load(manifest)['tables']}; require(len(paths)==53,'Table coverage')
            for t in paths.values():require(digest(work/t['path'])==t['sha256'],'Final checksum mismatch')
            actual,opcash,clcash=capital.analyse(read(work/paths['bank_accounts']['path']),read(work/paths['bank_transactions']['path']),D(0)); require(opcash==total==D(fs['opening_cash']) and clcash==D(fs['closing_cash']),'Cash replay mismatch'); r.update(minimum_bank_balances_gbp={x['bank_account_id']:x['original_minimum'] for x in actual}, opening_cash_gbp=str(total), retry_amounts={x['bank_account_id']:str(D(x['original_opening'])+capital.ceil100(max(D(0),reserve-D(x['original_minimum'])))) for x in actual}); require({x['bank_account_id']:D(x['original_minimum']) for x in actual}==predicted,'Preflight and regenerated liquidity differ'); require(all(D(x['original_minimum'])>=reserve for x in actual),'Reserve breached after regeneration')
            require(all(D(fs[k])==0 for k in ('balance_sheet_difference','cash_flow_difference')) and D(fs['closing_trial_balance_debit'])==D(fs['closing_trial_balance_credit']),'Financial imbalance')
            require(load(target/'inventory/manifest.json')['inventory_reconciliation']==op['inventory_reconciliation'],'Inventory changed')
            require(all(snapshot(p)==h for p,h in originals.items()),'Source changed')
            r.update(validation_pass=True,capital_integration_complete=True,financial_regeneration_complete=True,manifest_sha256=digest(manifest),table_count=53,total_rows=final['total_rows'],opening_cash_gbp=str(total),opening_equity_gbp=str(equity),minimum_bank_balances_gbp={x['bank_account_id']:x['original_minimum'] for x in actual},financial_statements_gbp=fs)
        except Exception as e:r['error']=str(e);raise
        finally:
            r['active_inputs_unchanged']=all(snapshot(p)==h for p,h in originals.items());save(work/'reports/capital_integration_report.json',r);save(out,r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.parse_args()
    os.replace=retry_replace
    main(Path(__file__).resolve().parents[2])
