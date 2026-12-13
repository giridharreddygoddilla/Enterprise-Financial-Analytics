"""Generate and validate the complete GBP learning dataset in an isolated copy."""
import argparse, importlib.util, json, shutil, subprocess, sys, tempfile
from pathlib import Path
from decimal import Decimal as D

def module(path):
    spec=importlib.util.spec_from_file_location('helper_'+path.stem,path)
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve();reports=root/'reports'
    m=module(Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));req=m.require
    prior=reports/'phase09l6u_learning_liquidity_correction.json';g=m.load(prior)
    req(g['validation_pass'] and g['profile']=='learning' and g['reserve_target_pass'] and g['transfer_schedule_preserved'] and not g['negative_balance_projection'],'Liquidity gate failed')
    parent=(root/g['workspace']).resolve();req(parent.parent==(root/'data/calibration/learning').resolve() and parent.name.startswith('liquidity_learning_'),'Unsafe workspace')
    folders=m.FOLDERS+['expenses','bank_transactions','bank_transfers','bank_reconciliations','fixed_assets','loans'];new=['general_ledger','budgets','integrated_bank_transactions','integrated_bank_reconciliations'];source=parent/'data/generated/learning'
    deps,counts,files,ms=m.inspect(source,folders);req(deps==g['manifest_sha256'] and len(counts)==51 and sum(counts.values())==g['total_rows'],'Source manifest mismatch')
    config=parent/'config/learning.json';req(m.sha(config)==g['configuration_sha256'],'Configuration mismatch');files.update({config:m.sha(config),prior:m.sha(prior)})
    runner=module(parent/'scripts/data_generation/34_run_generation_pipeline.py');stages=runner.STAGES[19:26];req(len(stages)==7,'Stage mapping mismatch')
    for name,_ in stages:
        f=parent/'scripts/data_generation'/name;files[f]=m.sha(f)
    req(not any((source/f).exists() for f in new+['canonical_dataset_manifest.json']),'Unexpected downstream output')
    work=Path(tempfile.mkdtemp(prefix='financial_learning_',dir=parent.parent));shutil.copytree(parent,work,dirs_exist_ok=True);print('Workspace:',work,flush=True)
    for f,h in files.items():
        if f.is_relative_to(parent):req(m.sha(work/f.relative_to(parent))==h,'Copy mismatch '+str(f))
    base=work/'data/generated/learning';scripts=work/'scripts/data_generation';passed=[]
    for stage,(name,template) in enumerate(stages,27):
        report=work/'reports'/template.format(profile='learning');req(not report.exists(),'Stale report '+str(report));log=work/'reports'/f'financial_stage_{stage}.log';print('Running stage',stage,flush=True)
        with log.open('w',encoding='utf-8') as stream:
            proc=subprocess.run([sys.executable,str(scripts/name),'--profile','learning'],cwd=work,stdout=stream,stderr=subprocess.STDOUT,timeout=3600)
        req(proc.returncode==0,f'Stage {stage} failed; see {log}');r=m.load(report);req(r['validation_pass'] and r['profile']=='learning','Stage report failed '+str(stage));passed.append(stage)
        if stage<=30:m.inspect(base,folders+new[:stage-26])
    final=m.load(work/'reports'/stages[-1][1].format(profile='learning'));mp=base/'canonical_dataset_manifest.json';manifest=m.load(mp)
    req(m.sha(mp)==final['manifest_sha256'] and manifest['table_count']==final['table_count']==53 and manifest['total_rows']==final['total_rows'],'Canonical coverage mismatch')
    req(len({t['table'] for t in manifest['tables']})==53,'Duplicate canonical table')
    for t in manifest['tables']:
        f=(work/t['path']).resolve();req(f.is_relative_to(base) and m.sha(f)==t['sha256'],'Canonical file mismatch '+t['table'])
    fs=final['financial_statements_gbp'];req(D(fs['opening_cash'])==D(g['opening_cash_gbp']) and D(fs['closing_cash'])==D(g['projected_closing_cash_gbp']),'Cash projection mismatch');req(D(fs['balance_sheet_difference'])==D(fs['cash_flow_difference'])==0 and D(fs['closing_trial_balance_debit'])==D(fs['closing_trial_balance_credit']),'Financial statements mismatch')
    bank=m.load(base/'integrated_bank_transactions/manifest.json')['bank_reconciliation'];minimum={k:v['minimum_gbp'] for k,v in bank['accounts'].items()};req(set(minimum)==set(g['conservative_minimum_by_bank_gbp']) and all(D(v)>=5000 for v in minimum.values()),'Integrated liquidity failed')
    req(all(m.sha(f)==h for f,h in files.items()),'Parent changed');req(all(m.sha(work/f.relative_to(parent))==h for f,h in files.items() if f.is_relative_to(parent)),'Copied upstream changed')
    gross=D(fs['gross_profit'])/D(fs['net_revenue'])*100;ebitda=D(fs['ebitda'])/D(fs['net_revenue'])*100
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=g['workspace'],liquidity_report_sha256=m.sha(prior),stages_passed=passed,table_count=53,total_rows=final['total_rows'],canonical_manifest_sha256=m.sha(mp),financial_statements_gbp=fs,minimum_bank_balances_gbp=minimum,gross_margin_pct=str(gross),ebitda_margin_pct=str(ebitda),profitability_target_pass=30<=gross<=45 and 5<=ebitda<=15,gbp_financial_integration_complete=True,budget_status='DRAFT',capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='GBP CSV integration and original stages 27–33 validation; FX, budget approval, ageing realism and PostgreSQL loading pending.')
    dest=reports/'phase09l6v_learning_financial_integration.json';tmp=dest.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2),encoding='utf-8');tmp.replace(dest);print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as e:raise SystemExit('BLOCKED: '+str(e))
