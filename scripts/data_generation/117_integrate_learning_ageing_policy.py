"""Phase 09L6Y: Materialise the selected ageing policy in an isolated copy.

Regenerate stages 17–22, reproduce every selected monthly ageing snapshot,
and project the funding needed to retain the previous transfer/capital schedule.
Does not modify the Stage 114 checkpoint or the root generators/database.
"""
import argparse
import csv
import importlib.util
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from decimal import Decimal as D, ROUND_CEILING
from pathlib import Path

ZERO = D(0)
RESERVE = D(5000)


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def write_json(path, data):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, indent=2, default=str)
            f.write('\n')
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def equivalent(actual, expected):
    """Compare replay data recursively, allowing harmless decimal scale differences."""
    if isinstance(actual, D):
        return actual == D(expected)
    if isinstance(actual, dict):
        return isinstance(expected, dict) and actual.keys() == expected.keys() and all(
            equivalent(actual[k], expected[k]) for k in actual)
    if isinstance(actual, list):
        return isinstance(expected, list) and len(actual) == len(expected) and all(
            equivalent(x, y) for x, y in zip(actual, expected))
    return actual == expected


def patch_generator(path, side, probe):
    """Persist the same tested schedule function into a copied generator."""
    original = path.read_text(encoding='utf-8-sig')
    marker = '        if not terms:\n' if side == 'customer' else '        if u<.05:schedule=[]\n'
    tail = '        for dt,a in schedule:\n'
    if original.count(marker) != 1 or original.count(tail) != 1:
        raise ValueError(f'Unexpected schedule structure: {path}')
    start = original.index(marker)
    end = original.index(tail, start)
    rating = "c['credit_risk_rating']" if side == 'customer' else 'None'
    replacement = (f"        schedule=scenario_schedule(r,u,day,due,amt,"
                   f"int(h['payment_terms_days']),'{side}',{rating},"
                   f"cfg['assumptions']['learning_ageing_policy'])\n")
    source = original[:start] + replacement + original[end:]
    helper = inspect.getsource(probe.schedule).replace('def schedule(', 'def scenario_schedule(', 1)
    if source.count('def build(cfg,m):') != 1:
        raise ValueError(f'Unexpected build signature: {path}')
    source = source.replace('def build(cfg,m):',
        'from decimal import ROUND_HALF_UP\nZERO = D(0)\n\n' + helper + '\n\ndef build(cfg,m):',1)
    compile(source, str(path), 'exec')
    path.write_text(source, encoding='utf-8')


def project_funding(age, parent_base, base, banks):
    """Compute conservative all-outflows-first daily reserves; keep economic schedule."""
    opening = {r['bank_account_id']: D(r['opening_balance']) for r in banks}
    movement = defaultdict(lambda: ZERO)
    outflows = defaultdict(lambda: ZERO)

    def add(bank, day, value):
        age.require(bank in opening, 'Unknown bank in projection')
        movement[bank, day] += value
        outflows[bank, day] += min(ZERO, value)

    for r in age.rows(base/'bank_transactions/bank_transactions.csv'):
        add(r['bank_account_id'], r['transaction_date'], D(r['amount']))
    transfers = sorted(age.rows(parent_base/'bank_transfers/bank_transfers.csv'),
                       key=lambda r: int(r['bank_transfer_id']))
    frozen = []
    for r in transfers:
        day, src, dst, value = (r['transfer_date'], r['from_bank_account_id'],
                                r['to_bank_account_id'], D(r['amount_sent']))
        age.require(src != dst and value > 0 and D(r['amount_received']) == value
                    and D(r['transfer_fee']) == 0 and r['from_currency_code'] ==
                    r['to_currency_code'] == 'GBP', 'Non-conserving transfer')
        add(src, day, -value)
        add(dst, day, value)
        frozen.append(dict(transfer_date=day, from_bank_account_id=src,
                           to_bank_account_id=dst, amount_gbp=str(value)))
    age.require(len(frozen) == 20, 'Unexpected transfer count')

    for folder, filename in [('fixed_assets','fixed_asset_accounting_events.csv'),
                              ('loans','loan_accounting_events.csv')]:
        for r in age.rows(parent_base/folder/filename):
            if r['bank_account_id'] in ('', r'\N'):
                continue
            age.require(r['event_type'] in ('ACQUISITION','DRAWDOWN','PRINCIPAL_REPAYMENT',
                                           'INTEREST_PAYMENT'), 'Unexpected capital cash event')
            value = D(r['amount_gbp'])
            age.require(value > 0, 'Invalid capital cash event')
            add(r['bank_account_id'], r['posting_date'],
                value if r['event_type'] == 'DRAWDOWN' else -value)

    running, minimum = opening.copy(), opening.copy()
    for (bank, day), value in sorted(movement.items(), key=lambda x: (x[0][1], x[0][0])):
        minimum[bank] = min(minimum[bank], running[bank] + outflows[bank, day])
        running[bank] += value
    extra = {k: (max(ZERO, RESERVE - minimum[k])/100).to_integral_value(rounding=ROUND_CEILING)*100
             for k in opening}
    funding = {k: opening[k] + extra[k] for k in opening}
    funded_minimum = {k: minimum[k] + extra[k] for k in opening}
    age.require(all(v >= RESERVE for v in funded_minimum.values()), 'Funding calculation failed')
    return dict(existing_opening_cash_by_bank_gbp=opening,
                existing_opening_cash_gbp=sum(opening.values(),ZERO),
                projected_unfunded_minimum_gbp=minimum,
                projected_unfunded_closing_by_bank_gbp=running,
                projected_unfunded_closing_cash_gbp=sum(running.values(),ZERO),
                additional_funding_by_bank_gbp=extra,
                additional_funding_gbp=sum(extra.values(),ZERO),
                proposed_opening_cash_by_bank_gbp=funding,
                proposed_opening_cash_gbp=sum(funding.values(),ZERO),
                projected_funded_minimum_gbp=funded_minimum,
                projected_funded_closing_cash_gbp=sum(running.values(),ZERO)+sum(extra.values(),ZERO),
                frozen_transfer_economic_schedule=frozen,
                reserve_target_gbp=RESERVE, funding_projection_pass=True)


def run(root):
    scripts_root = Path(__file__).resolve().parent
    age = module(scripts_root/'115_validate_learning_ageing_realism.py','stage115')
    probe = module(scripts_root/'116_calibrate_learning_ageing_policy.py','stage116')
    shared = module(scripts_root/'105_generate_learning_commercial_subledgers.py','stage105')
    req = age.require
    reports = root/'reports'
    policy_path = reports/'phase09l6x_learning_ageing_policy_calibration.json'
    audit_path = reports/'phase09l6w_learning_ageing_realism.json'
    prior_path = reports/'phase09l6v_learning_financial_integration.json'
    hashes = {p:age.sha(p) for p in (policy_path,audit_path,prior_path,
                scripts_root/'115_validate_learning_ageing_realism.py',
                scripts_root/'116_calibrate_learning_ageing_policy.py')}
    selected_report, audit, prior = map(age.load, (policy_path,audit_path,prior_path))
    selected = selected_report['proposed_policy']
    req(selected_report['validation_pass'] and selected_report['baseline_reproduced']
        and selected_report['proposed_screen_pass'] and selected in probe.POLICIES
        and selected_report['profile']==audit['profile']==prior['profile']=='learning'
        and selected_report['candidate_policies'][selected] == probe.POLICIES[selected]
        and selected_report['ageing_audit_sha256'] == hashes[audit_path]
        and audit['financial_integration_sha256'] == hashes[prior_path]
        and audit['validation_pass'] and audit['control_reconciliation_pass']
        and selected_report['workspace'] == audit['workspace'] == prior['workspace'],
        'Selected scenario evidence mismatch')
    req(all(selected_report['results'][s][selected]['screen_pass'] for s in ('customer','supplier')),
        'Selected scenario failed screen')

    parent = (root/prior['workspace']).resolve()
    req(parent.parent == (root/'data/calibration/learning').resolve()
        and parent.name.startswith('financial_learning_'), 'Unsafe parent workspace')
    parent_base = parent/'data/generated/learning'
    config_path = parent/'config/learning.json'
    manifest_path = parent_base/'canonical_dataset_manifest.json'
    hashes.update({config_path:age.sha(config_path),manifest_path:age.sha(manifest_path)})
    req(hashes[config_path] == audit['configuration_sha256'] and
        hashes[manifest_path] == prior['canonical_manifest_sha256'] ==
        audit['canonical_manifest_sha256'] == selected_report['canonical_manifest_sha256'],
        'Parent checkpoint changed')
    manifest = age.load(manifest_path)
    cfg = age.load(config_path)
    req(manifest['validation_pass'] and manifest['profile']==cfg['profile']=='learning'
        and manifest['table_count']==len(manifest['tables'])==53
        and manifest['total_rows']==prior['total_rows'], 'Canonical coverage mismatch')
    for table in manifest['tables']:
        p=(parent/table['path']).resolve()
        req(p.is_relative_to(parent_base) and age.sha(p)==table['sha256'],
            'Parent canonical file changed: '+table['table'])
        hashes[p]=table['sha256']
    upstream = manifest['upstream_manifest_sha256']
    for name,digest in upstream.items():
        p=(parent_base/name/'manifest.json').resolve()
        req(p.is_relative_to(parent_base) and age.sha(p)==digest, 'Parent manifest changed: '+name)
        hashes[p]=digest

    core_folders = shared.FOLDERS + ['expenses','bank_transactions']
    old_folders = core_folders + ['bank_transfers','bank_reconciliations','fixed_assets','loans']
    olddeps, oldcounts, oldfiles, oldms = shared.inspect(parent_base,old_folders)
    req(all(olddeps[k]==upstream[k] for k in olddeps), 'Upstream evidence mismatch')
    hashes.update(oldfiles)
    oldscripts=parent/'scripts/data_generation'
    runner=module(oldscripts/'34_run_generation_pipeline.py','stage_runner')
    req([int(n.split('_')[0]) for n,_ in runner.STAGES[9:15]]==list(range(17,23)),
        'Runner stage mapping changed')
    for p in list(oldscripts.glob('*.py'))+list((oldscripts/'generators').glob('*.py')):
        hashes[p]=age.sha(p)

    # Copy the checkpoint but omit outputs that are to be rebuilt. No deletion in parent.
    preserve=set(core_folders[:9])
    def ignore(directory,names):
        if Path(directory).resolve()==parent_base.resolve():
            return [n for n in names if n not in preserve]
        if Path(directory).resolve()==(parent/'reports').resolve():
            obsolete={t.format(profile='learning') for _,t in runner.STAGES[9:]}
            return [n for n in names if n in obsolete]
        return ['__pycache__'] if '__pycache__' in names else []
    work=Path(tempfile.mkdtemp(prefix='ageing_learning_',dir=parent.parent))
    print('Workspace:',work,flush=True)
    shutil.copytree(parent,work,dirs_exist_ok=True,ignore=ignore)
    base=work/'data/generated/learning'
    scripts=work/'scripts/data_generation'
    for p,h in oldfiles.items():
        if p.parent.name in preserve:
            req(age.sha(work/p.relative_to(parent))==h,'Preserved input copy mismatch: '+str(p))
    cfg['assumptions']['learning_ageing_policy']=probe.POLICIES[selected].copy()
    # Legacy late probability is not the full cohort rate; retain its original value.
    write_json(work/'config/learning.json',cfg)
    for side,i in [('customer',17),('supplier',19)]:
        name=runner.STAGES[i-8][0]
        patched=scripts/name
        req(age.sha(patched)==hashes[oldscripts/name], 'Generator copy mismatch')
        patch_generator(patched,side,probe)

    passed=[]
    for stage in range(17,23):
        name,template=runner.STAGES[stage-8]
        log=work/'reports'/f'ageing_stage_{stage}.log'
        dest=work/'reports'/template.format(profile='learning')
        req(not dest.exists(), 'Stale report: '+str(dest))
        print('Running stage',stage,flush=True)
        with log.open('w',encoding='utf-8') as f:
            proc=subprocess.run([sys.executable,str(scripts/name),'--profile','learning'],
                                cwd=work,stdout=f,stderr=subprocess.STDOUT,timeout=3600)
        req(proc.returncode==0,f'Stage {stage} failed; inspect {log}')
        report=age.load(dest)
        req(report['validation_pass'] and report['profile']=='learning','Stage report failed')
        passed.append(stage)
    deps,counts,files,ms=shared.inspect(base,core_folders)
    req(len(counts)==42 and all(deps[k]==olddeps[k] for k in preserve),'Preserved input or coverage changed')
    # Stage 18 must reproduce supplier invoice CSVs and accounting event exactly.
    for p,h in oldfiles.items():
        if p.parent.name in preserve or (p.parent.name=='supplier_invoices' and p.suffix=='.csv'):
            req(age.sha(work/p.relative_to(parent))==h,'Preserved invoice/operational input changed: '+str(p))
    paths={p.stem:p for p in files if p.suffix=='.csv'}

    summaries={}
    for side in ('customer','supplier'):
        print('Replaying selected',side,'scenario across all month ends...',flush=True)
        rs=lambda n:list(age.rows(paths[n]))
        adjusted={side+'_'+t:rs(side+'_'+t) for t in ('credit_notes','credit_note_allocations','refunds')}
        actual=probe.validate_and_measure(age,side,rs(side+'_invoices'),rs(side+'_payments'),
                                         rs(side+'_payment_allocations'),adjusted,cfg,
                                         audit['conditional_late_payment_target_pct'])
        expected=selected_report['results'][side][selected]
        # The report stored by 116 includes full monthly arrays, unlike its console summary.
        req(all(k in expected and equivalent(v,expected[k]) for k,v in actual.items()),
            'Materialised scenario does not reproduce Stage 116: '+side)
        req(actual['conditional_late_target_pass'] and
            actual['closing']['ageing_gbp']['181+']*2 <= actual['closing']['outstanding_gbp'],
            'Selected scenario failed after materialisation')
        summaries[side]={k:v for k,v in actual.items() if k!='monthly'}

    actual_delta=(summaries['customer']['net_payment_cash_gbp']
                  -D(selected_report['results']['customer']['baseline']['net_payment_cash_gbp'])
                  -summaries['supplier']['net_payment_cash_gbp']
                  +D(selected_report['results']['supplier']['baseline']['net_payment_cash_gbp']))
    req(actual_delta==D(selected_report['projected_net_cash_change_gbp']),'Payment cash projection mismatch')
    expense_delta=D(oldms['expenses']['expense_reconciliation']['paid_gbp'])-D(ms['expenses']['expense_reconciliation']['paid_gbp'])
    funding=project_funding(age,parent_base,base,list(age.rows(paths['bank_accounts'])))
    req(funding['projected_unfunded_closing_cash_gbp']==
        D(prior['financial_statements_gbp']['closing_cash'])+actual_delta+expense_delta,
        'Full unfunded cash bridge mismatch')
    req(all(age.sha(p)==h for p,h in hashes.items()),'Parent or evidence mutated')

    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),
        parent_workspace=prior['workspace'],ageing_policy_calibration_sha256=hashes[policy_path],
        original_canonical_manifest_sha256=hashes[manifest_path],selected_policy=selected,
        policy_parameters=probe.POLICIES[selected],configuration_sha256=age.sha(work/'config/learning.json'),
        stages_passed=passed,table_count=len(counts),total_rows=sum(counts.values()),
        manifest_sha256=deps,modified_generator_sha256={runner.STAGES[i-8][0]:
            age.sha(scripts/runner.STAGES[i-8][0]) for i in (17,19)},
        selected_monthly_scenario_reproduced=True,commercial_generation_complete=True,
        payment_cash_change_gbp=actual_delta,expense_cash_change_gbp=expense_delta,
        bank_reconciliation=ms['bank_transactions']['bank_reconciliation'],
        results=summaries,funding_projection=funding,
        ageing_realism_approved=False,capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope=('Isolated GBP stages 17–22, monthly commercial replay and funding projection. '
               'Original opening funds, 20 economic transfer instructions and capital cash events '
               'are used in the projection; funding is not applied. Stages 23–33, integrated GL '
               'ageing reconciliation, FX, budget approval and SQL loading remain pending.'))
    dest=reports/'phase09l6y_learning_ageing_policy_integration.json'
    write_json(dest,result)
    print(json.dumps(result,indent=2,default=str))
    print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
