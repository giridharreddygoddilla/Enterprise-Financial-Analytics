"""Phase 09L6Z: Fund and rebuild the corrected GBP learning dataset.

In a fresh isolated workspace, apply Stage 117's opening capital adjustment,
rebuild stages 22–33, and independently reconcile all 60 AR/AP month ends
to the new GL. The original and Stage 117 workspaces are not modified.
"""
import argparse
import csv
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from decimal import Decimal as D
from pathlib import Path

ZERO = D(0)


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def write_csv(path, records):
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def rebase_opening(age, integrate, opening, funding, expected_old):
    """Change only opening bank cash and its paired capital contribution."""
    manifest_path = opening/'manifest.json'
    manifest = age.load(manifest_path)
    banks = list(age.rows(opening/'bank_accounts.csv'))
    lines = list(age.rows(opening/'journal_entry_lines.csv'))
    req = age.require
    req({b['bank_account_id'] for b in banks}==set(funding)==set(expected_old)
        and len(banks)==len(funding)==12, 'Bank coverage mismatch')
    req(sum(expected_old.values(), ZERO) == D(manifest['opening_reconciliation']['cash_gbp']),
        'Opening cash manifest mismatch')
    for bank in banks:
        k=bank['bank_account_id']
        old=D(bank['opening_balance'])
        new=funding[k]
        req(old==expected_old[k] and new>=old and new>=5000, 'Funding discrepancy '+k)
        debit=[x for x in lines if x['bank_account_id']==k and
               x['account_id']==bank['account_id'] and
               D(x['debit_amount_gbp'])==old and D(x['credit_amount_gbp'])==0]
        req(len(debit)==1, 'Opening debit mismatch '+k)
        pair=[x for x in lines if x['journal_entry_id']==debit[0]['journal_entry_id']]
        req(len(pair)==2, 'Opening journal pair mismatch '+k)
        credit=next(x for x in pair if x is not debit[0])
        req(D(credit['credit_amount_gbp'])==old and D(credit['debit_amount_gbp'])==0
            and credit['bank_account_id'] in ('',r'\N'), 'Opening credit mismatch '+k)
        if new==old:
            continue
        bank['opening_balance']=str(new)
        for row in pair:
            for field in ('debit_amount','credit_amount','debit_amount_gbp','credit_amount_gbp'):
                if D(row[field]):
                    req(D(row[field])==old, 'Opening currency amount mismatch')
                    row[field]=str(new)
    for name, records in [('bank_accounts',banks),('journal_entry_lines',lines)]:
        p=opening/(name+'.csv')
        write_csv(p,records)
        manifest['sha256'][name]=age.sha(p)
    cash=sum(funding.values(),ZERO)
    stock=D(manifest['opening_reconciliation']['inventory_gbp'])
    equity=cash+stock
    req(sum(D(x['debit_amount_gbp']) for x in lines)==
        sum(D(x['credit_amount_gbp']) for x in lines)==equity,
        'Rebased opening trial balance mismatch')
    manifest['opening_reconciliation'].update(cash_gbp=str(cash),equity_gbp=str(equity),
                                               debits_gbp=str(equity),credits_gbp=str(equity))
    integrate.write_json(manifest_path,manifest)
    return dict(opening_cash_gbp=cash,opening_inventory_gbp=stock,opening_equity_gbp=equity)


def run(root):
    scripts_root=Path(__file__).resolve().parent
    age=module(scripts_root/'115_validate_learning_ageing_realism.py','stage115')
    integrate=module(scripts_root/'117_integrate_learning_ageing_policy.py','stage117')
    shared=module(scripts_root/'105_generate_learning_commercial_subledgers.py','stage105')
    req=age.require
    reports=root/'reports'
    integration_path=reports/'phase09l6y_learning_ageing_policy_integration.json'
    policy_path=reports/'phase09l6x_learning_ageing_policy_calibration.json'
    prior_path=reports/'phase09l6v_learning_financial_integration.json'
    audit_path=reports/'phase09l6w_learning_ageing_realism.json'
    hashes={p:age.sha(p) for p in (integration_path,policy_path,prior_path,audit_path,
                scripts_root/'115_validate_learning_ageing_realism.py',
                scripts_root/'117_integrate_learning_ageing_policy.py')}
    integration,policy,prior,audit=map(age.load,(integration_path,policy_path,prior_path,audit_path))
    selected=integration['selected_policy']
    req(integration['validation_pass'] and integration['selected_monthly_scenario_reproduced']
        and integration['commercial_generation_complete']
        and integration['funding_projection']['funding_projection_pass']
        and integration['ageing_policy_calibration_sha256']==hashes[policy_path]
        and policy['ageing_audit_sha256']==hashes[audit_path]
        and audit['financial_integration_sha256']==hashes[prior_path]
        and selected==policy['proposed_policy'] and policy['proposed_screen_pass']
        and integration['profile']==policy['profile']==prior['profile']==audit['profile']=='learning'
        and integration['parent_workspace']==prior['workspace']==policy['workspace']
        and integration['original_canonical_manifest_sha256']==prior['canonical_manifest_sha256']
        and not integration['database_loaded'], 'Stage 117 evidence mismatch')
    parent=(root/integration['workspace']).resolve()
    original=(root/prior['workspace']).resolve()
    calibration=(root/'data/calibration/learning').resolve()
    req(parent.parent==original.parent==calibration and parent.name.startswith('ageing_learning_')
        and original.name.startswith('financial_learning_') and parent!=original,'Unsafe parent workspace')
    parent_base=parent/'data/generated/learning'
    original_base=original/'data/generated/learning'
    config=parent/'config/learning.json'
    original_manifest=original_base/'canonical_dataset_manifest.json'
    hashes.update({config:age.sha(config),original_manifest:age.sha(original_manifest)})
    req(hashes[config]==integration['configuration_sha256']
        and hashes[original_manifest]==prior['canonical_manifest_sha256'],'Checkpoint changed')
    cfg=age.load(config)
    req(cfg['assumptions']['learning_ageing_policy']==integration['policy_parameters']
        and integration['policy_parameters']==policy['candidate_policies'][selected]
        and cfg['base_currency']=='GBP','Policy/config mismatch')

    folders=shared.FOLDERS+['expenses','bank_transactions']
    capital_folders=folders+['bank_transfers','bank_reconciliations','fixed_assets','loans']
    deps,counts,files,ms=shared.inspect(parent_base,folders)
    req(deps==integration['manifest_sha256'] and len(counts)==integration['table_count']==42
        and sum(counts.values())==integration['total_rows'],'Isolated commercial evidence mismatch')
    hashes.update(files)
    olddeps,oldcounts,oldfiles,oldms=shared.inspect(original_base,capital_folders)
    old_manifest=age.load(original_manifest)
    req(all(old_manifest['upstream_manifest_sha256'][k]==h for k,h in olddeps.items()),
        'Original capital evidence mismatch')
    hashes.update(oldfiles)
    oldscripts=parent/'scripts/data_generation'
    runner=module(oldscripts/'34_run_generation_pipeline.py','runner118')
    req([int(n.split('_')[0]) for n,_ in runner.STAGES[14:26]]==list(range(22,34)),
        'Unexpected stage mapping')
    for p in list(oldscripts.glob('*.py'))+list((oldscripts/'generators').glob('*.py')):
        hashes[p]=age.sha(p)
    req(all(hashes[oldscripts/n]==h for n,h in integration['modified_generator_sha256'].items()),
        'Ageing generator changed')
    schema_path=parent/'data/data_dictionary/schema_contract.json'
    hashes[schema_path]=age.sha(schema_path)
    req(hashes[schema_path]==old_manifest['schema_sha256'],'Schema changed')

    funding=integration['funding_projection']
    previous={k:D(v) for k,v in funding['existing_opening_cash_by_bank_gbp'].items()}
    proposed={k:D(v) for k,v in funding['proposed_opening_cash_by_bank_gbp'].items()}
    extra={k:D(v) for k,v in funding['additional_funding_by_bank_gbp'].items()}
    req(set(previous)==set(proposed)==set(extra) and len(previous)==12
        and all(extra[k]>=0 and proposed[k]==previous[k]+extra[k] for k in previous)
        and sum(extra.values(),ZERO)==D(funding['additional_funding_gbp'])
        and sum(proposed.values(),ZERO)==D(funding['proposed_opening_cash_gbp'])
        and all(D(v)>=5000 for v in funding['projected_funded_minimum_gbp'].values()),
        'Funding proposal arithmetic mismatch')
    # Independently reproduce Stage 117 projection before changing anything.
    projected=integrate.project_funding(age,original_base,parent_base,
                          list(age.rows(parent_base/'opening_balances/bank_accounts.csv')))
    req(integrate.equivalent(projected,funding),'Funding projection no longer reproduces')

    cut=set(folders[:-1])
    def ignore(directory,names):
        if Path(directory).resolve()==parent_base.resolve():
            return [n for n in names if n not in cut]
        if Path(directory).resolve()==(parent/'reports').resolve():
            obsolete={t.format(profile='learning') for _,t in runner.STAGES[14:]}
            return [n for n in names if n in obsolete]
        return ['__pycache__'] if '__pycache__' in names else []
    work=Path(tempfile.mkdtemp(prefix='ageing_financial_learning_',dir=calibration))
    print('Workspace:',work,flush=True)
    shutil.copytree(parent,work,dirs_exist_ok=True,ignore=ignore)
    base=work/'data/generated/learning'
    scripts=work/'scripts/data_generation'
    for p,h in files.items():
        if p.parent.name in cut:
            req(age.sha(work/p.relative_to(parent))==h,'Preserved copy mismatch: '+str(p))
    for p,h in hashes.items():
        if p.is_relative_to(oldscripts) or p in (config,schema_path):
            req(age.sha(work/p.relative_to(parent))==h,'Copied prerequisite mismatch: '+str(p))

    opening_summary=rebase_opening(age,integrate,base/'opening_balances',proposed,previous)
    # Opening cash changes dependency SHA values, not the downstream source transactions.
    for folder in folders[5:-1]:
        path=base/folder/'manifest.json'
        m=age.load(path)
        if 'upstream_manifest_sha256' in m:
            m['upstream_manifest_sha256']={k:age.sha(base/k/'manifest.json')
                                          for k in m['upstream_manifest_sha256']}
        integrate.write_json(path,m)
    for index,folder in enumerate(folders[:-1]):
        report=work/'reports'/runner.STAGES[index][1].format(profile='learning')
        integrate.write_json(report,age.load(base/folder/'manifest.json'))
    shared.inspect(base,folders[:-1])

    passed=[]
    for stage in range(22,34):
        name,template=runner.STAGES[stage-8]
        report=work/'reports'/template.format(profile='learning')
        req(not report.exists(),'Stale report: '+str(report))
        log=work/'reports'/f'ageing_financial_stage_{stage}.log'
        print('Running stage',stage,flush=True)
        with log.open('w',encoding='utf-8') as stream:
            proc=subprocess.run([sys.executable,str(scripts/name),'--profile','learning'],
                                cwd=work,stdout=stream,stderr=subprocess.STDOUT,timeout=3600)
        req(proc.returncode==0,f'Stage {stage} failed; inspect {log}')
        status=age.load(report)
        req(status['validation_pass'] and status['profile']=='learning','Stage report failed')
        passed.append(stage)

    # Exact retained source CSV integrity; only opening bank cash/GL pair may differ.
    for p,h in files.items():
        if p.parent.name in cut and p.suffix=='.csv' and not (
                p.parent.name=='opening_balances' and p.name in ('bank_accounts.csv','journal_entry_lines.csv')):
            req(age.sha(work/p.relative_to(parent))==h,'Commercial/operational source changed: '+str(p))
    for p,h in oldfiles.items():
        if p.parent.name in ('fixed_assets','loans') and p.suffix=='.csv':
            req(age.sha(base/p.parent.name/p.name)==h,'Capital source changed: '+str(p))
    transfers=sorted(age.rows(base/'bank_transfers/bank_transfers.csv'),key=lambda r:int(r['bank_transfer_id']))
    economic=[dict(transfer_date=r['transfer_date'],from_bank_account_id=r['from_bank_account_id'],
                   to_bank_account_id=r['to_bank_account_id'],amount_gbp=D(r['amount_sent'])) for r in transfers]
    req(integrate.equivalent(economic,funding['frozen_transfer_economic_schedule']),
        'Frozen transfer economic schedule changed')
    req(len(transfers)==20,'Transfer coverage changed')

    mp=base/'canonical_dataset_manifest.json'
    final=age.load(work/'reports'/runner.STAGES[25][1].format(profile='learning'))
    manifest=age.load(mp)
    req(manifest['validation_pass'] and manifest['profile']=='learning'
        and age.sha(mp)==final['manifest_sha256'] and
        manifest['table_count']==final['table_count']==len(manifest['tables'])==53
        and manifest['total_rows']==final['total_rows']==final['primary_keys_checked']
        and final['foreign_key_constraints']==308,'Canonical coverage mismatch')
    paths={}
    for t in manifest['tables']:
        p=(work/t['path']).resolve()
        req(p.is_relative_to(base) and t['table'] not in paths and age.sha(p)==t['sha256'],
            'Canonical checksum mismatch '+t['table'])
        paths[t['table']]=p
    for folder,h in manifest['upstream_manifest_sha256'].items():
        req(age.sha(base/folder/'manifest.json')==h,'Stale upstream: '+folder)
    fs=final['financial_statements_gbp']
    req(D(fs['opening_cash'])==sum(proposed.values(),ZERO)
        and D(fs['closing_cash'])==D(funding['projected_funded_closing_cash_gbp'])
        and D(fs['balance_sheet_difference'])==D(fs['cash_flow_difference'])==0
        and D(fs['closing_trial_balance_debit'])==D(fs['closing_trial_balance_credit']),
        'Financial statements / cash projection mismatch')
    bank=age.load(base/'integrated_bank_transactions/manifest.json')['bank_reconciliation']
    minima={k:D(v['minimum_gbp']) for k,v in bank['accounts'].items()}
    req(bank['daily_gl_reconciliation'] and set(minima)==set(proposed)
        and all(minima[k]>=D(funding['projected_funded_minimum_gbp'][k])>=5000 for k in minima)
        and all(D(bank['accounts'][k]['closing_gbp'])==
                D(funding['projected_unfunded_closing_by_bank_gbp'][k])+extra[k] for k in minima),
        'Bank reserve or closing balance projection mismatch')

    start,cutoff=(date.fromisoformat(cfg[k]) for k in ('start_date','end_date'))
    ends=age.month_ends(start,cutoff)
    req(len(ends)==60,'Historical period changed')
    print('Independently replaying all 240 monthly GL control checks...',flush=True)
    gl=age.ledger(paths,start,cutoff,ends)
    results={}
    for side in ('customer','supplier'):
        actual=age.replay(paths,side,start,cutoff,ends,gl,audit['conditional_late_payment_target_pct'])
        expected=policy['results'][side][selected]
        req(actual['monthly_gl_pass'] and actual['conditional_late_payment_target_pass']
            and not actual['closing_181_plus_majority']
            and actual['months_181_plus_majority']==expected['months_181_plus_majority']==0
            and actual['paid_credit_invoices']==expected['paid_credit_invoices']
            and actual['late_credit_invoices']==expected['late_credit_invoices'],
            'Integrated ageing gate failed: '+side)
        req(len(actual['monthly_snapshots'])==len(expected['monthly'])==60,'Month coverage mismatch')
        for a,e in zip(actual['monthly_snapshots'],expected['monthly']):
            req(a['as_of']==e['as_of'] and
                a['invoice_outstanding_gbp']==D(e['outstanding_gbp']) and
                a['unapplied_advances_and_credits_gbp']==D(e['advance_gbp']) and
                integrate.equivalent(a['ageing_gbp'],e['ageing_gbp']) and
                a['open_invoice_counts']==e['open_counts'], 'Integrated monthly scenario differs: '+side+' '+a['as_of'])
        results[side]=actual

    revenue=D(fs['net_revenue'])
    gross=D(fs['gross_profit'])/revenue*100
    ebitda=D(fs['ebitda'])/revenue*100
    profitability=30<=gross<=45 and 5<=ebitda<=15
    req(profitability,'Learning profitability target failed')
    req(all(age.sha(p)==h for p,h in hashes.items()),'Parent inputs or evidence changed')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),
        parent_workspace=integration['workspace'],original_workspace=prior['workspace'],
        ageing_integration_sha256=hashes[integration_path],canonical_manifest_sha256=age.sha(mp),
        configuration_sha256=age.sha(work/'config/learning.json'),
        selected_policy=selected,stages_passed=passed,table_count=53,total_rows=final['total_rows'],
        primary_keys_checked=final['primary_keys_checked'],foreign_key_constraints=final['foreign_key_constraints'],
        foreign_key_values_checked=final['foreign_key_values_checked'],accounts_reconciled=final['accounts_reconciled'],
        matched_bank_transactions=final['matched_bank_transactions'],
        monthly_control_balance_checks=240,monthly_control_reconciliation_pass=True,
        selected_monthly_scenario_reproduced=True,ageing_correction_complete=True,
        ageing_realism_screen_pass=True,ageing_realism_approved=False,
        additional_opening_funding_gbp=sum(extra.values(),ZERO),opening_summary=opening_summary,
        frozen_transfer_economic_schedule_preserved=True,minimum_bank_balances_gbp=minima,reserve_target_pass=True,
        financial_statements_gbp=fs,gross_margin_pct=gross,ebitda_margin_pct=ebitda,
        profitability_target_pass=profitability,gbp_financial_integration_complete=True,
        results=results,budget_status='DRAFT',capital_calibrated=False,learning_generation_ready=False,
        database_loaded=False,
        scope=('Rebuilt GBP stages 22–33 and 240 independent monthly AR/AP GL checks, '
               'including the additional opening equity and the frozen economic transfer schedule. '
               'Commercial ageing screen passes; formal approval, FX, budget approval and '
               'PostgreSQL certification remain pending. No parent or SQL changes.'))
    dest=reports/'phase09l6z_learning_ageing_financial_integration.json'
    integrate.write_json(dest,result)
    summary=dict(result)
    summary['results']={s:{k:v for k,v in r.items() if k!='monthly_snapshots'} for s,r in results.items()}
    print(json.dumps(summary,indent=2,default=str))
    print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--profile',choices=['learning'],default='learning')
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
