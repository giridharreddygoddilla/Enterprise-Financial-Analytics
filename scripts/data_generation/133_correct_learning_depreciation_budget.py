"""Phase 09L8D/E: correct first-year depreciation planning and re-review.

Only 2021 account 6800 future-plan amounts change. The proposed synthetic
start-up acquisition plan is independent of realised assets or depreciation:
GBP 15,000, five-year straight-line life, zero residual and half-year
convention. All actuals, later years, IDs, other policies and source data
remain unchanged. Approval requires explicit execution with the new review hash.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import shutil
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path

OLD_BUDGET = 'phase09l8a_learning_budget_recalibration.json'
OLD_REVIEW = 'phase09l8b_learning_business_readiness_review.json'
APPROVAL = 'phase09l8c_learning_business_approval.json'
NEW_BUDGET = 'phase09l8d_learning_depreciation_budget_correction.json'
NEW_REVIEW = 'phase09l8e_learning_corrected_business_readiness_review.json'
FINAL = 'phase09l7l_learning_final_fx_financial_validation.json'
CAPEX = D('15000')
LIFE = D('5')
TIMING = D('0.5')
ANNUAL = CAPEX / LIFE * TIMING
YEAR = 2021
CUT = {'ORIGINAL': 0, 'REVISED': 6, 'FORECAST': 9}
ZERO = D(0)


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def module(filename, name):
    p = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(name, p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def verify_fingerprints(root, fingerprints):
    require(bool(fingerprints), 'No reviewed source fingerprints')
    for name, digest in fingerprints.items():
        p = (root / name).resolve()
        require(p.is_relative_to(root) and p.is_file() and sha(p) == digest,
                'Reviewed source changed: ' + name)


def verify_workspace(root, report, prefix):
    p = (root / report['plan_path']).resolve()
    cal = (root / 'data/calibration/learning').resolve()
    require(p.parent == cal and p.name.startswith(prefix) and
            report == load(p / 'manifest.json'), 'Candidate manifest mismatch: ' + str(p))
    for name, h in report['sha256'].items():
        f = (p / name).resolve()
        require(f.parent == p and sha(f) == h, 'Evidence checksum mismatch: ' + name)
    return p


def add_fingerprint(root, files, path):
    key = str(path.relative_to(root))
    h = sha(path)
    require(key not in files or files[key] == h, 'Fingerprint conflict: ' + key)
    files[key] = h


def calc(b, actual, month, cut, branches):
    """Access only the months available at the specified information cutoff."""
    seed = ANNUAL / D(branches) / 12
    if month <= cut:
        return b.q(actual[month]), 'ACTUAL_TO_DATE'
    if not cut:
        return b.q(seed), 'SEED_PLAN'
    ytd = sum((actual[m] for m in range(1, cut + 1)), ZERO)
    return b.q((seed + ytd / cut) / 2), 'BLENDED_RUN_RATE'


def serialized(data):
    return [{k: str(v) if v is not None else '' for k,v in r.items()} for r in data]


def checked_write(b, path, data):
    b.write_csv(path, data)
    require(rows(path) == serialized(data), 'CSV readback mismatch: ' + path.name)


def correction(b, budgets, grain, versions, account_map):
    by_id = b.index(budgets, 'budget_id')
    vmap = b.index(versions, 'budget_version_id')
    require(len(grain) == len(by_id) == 22320 and len(vmap) == 15 and
            len(b.index(grain, 'budget_id')) == len(by_id), 'Budget coverage mismatch')
    actuals = {}
    seen = set()
    dep = set()
    for g in grain:
        r = by_id[g['budget_id']]
        v = vmap[g['budget_version_id']]
        year, month = int(g['fiscal_year']), int(g['period_number'])
        key = (year, month, g['account_code'], g['branch_id'], g['department_id'])
        vid = g['budget_version_id']
        require((vid,key) not in seen and 1 <= month <= 12 and
                v['budget_status'] == 'DRAFT' and int(v['fiscal_year']) == year and
                v['budget_version_code'] == g['budget_version_code'] and
                r['budget_version_id'] == vid and r['fiscal_period_id'] == g['fiscal_period_id'] and
                r['branch_id'] == g['branch_id'] and r['department_id'] == g['department_id'] and
                account_map[r['account_id']] == g['account_code'] and
                r['planning_method'] == g['planning_method'] and
                g['information_cutoff'] in r['assumption_notes'] and
                D(r['budget_amount_gbp']) == D(g['recalibrated_budget_amount_gbp']),
                'Prior grain/row mismatch ' + g['budget_id'])
        seen.add((vid,key))
        val = D(g['actual_amount_gbp'])
        require(key not in actuals or actuals[key] == val, 'Actual differs by budget version')
        actuals[key] = val
        if year == YEAR and g['account_code'] == '6800':
            require(g['department_id'] in ('',r'\N'), 'Unexpected depreciation department grain')
            dep.add((g['branch_id'],g['department_id']))
    require(len(dep) == 4 and len(actuals) == 7440 and len(seen) == 22320,
            'Expected four depreciation branch grains and 7440 unique actual grains')
    changed, proof = [], []
    actual_checked = future_checked = 0
    initial_original = final_original = ZERO
    for g in grain:
        r = by_id[g['budget_id']]
        year, month = int(g['fiscal_year']), int(g['period_number'])
        kind = g['budget_version_code'].split('-',1)[1]
        cut = CUT[kind]
        expected_cutoff = f'{year-1}-12-31' if cut == 0 else f'{year}-06-30' if cut == 6 else f'{year}-09-30'
        old = D(g['recalibrated_budget_amount_gbp']); act = D(g['actual_amount_gbp'])
        require(g['information_cutoff'] == expected_cutoff and
                (g['planning_method'] == 'ACTUAL_TO_DATE') == (month <= cut) and
                (g['actual_to_date'].lower() == 'true') == (month <= cut),
                'Information cutoff mismatch')
        fav = act-old if g['account_code'] in b.CREDIT_SIGN else old-act
        require(D(g['favourable_variance_gbp']) == fav and
                D(g['budget_change_gbp']) == old-D(g['previous_budget_amount_gbp']),
                'Prior variance mismatch')
        if month <= cut:
            require(old == act, 'Prior actual-to-date not actual')
            actual_checked += 1
        if year != YEAR or g['account_code'] != '6800':
            continue
        values = {m:actuals[year,m,'6800',g['branch_id'],g['department_id']] for m in range(1,13)}
        amount, method = calc(b, values, month, cut, len(dep))
        require(method == g['planning_method'], 'Depreciation method changed')
        if month <= cut:
            require(amount == old, 'Actual-to-date correction must preserve amount')
        else:
            masked = {m:x if m <= cut else D('987654321.99') for m,x in values.items()}
            require(calc(b, masked, month, cut, len(dep)) == (amount,method),
                    'Future actual leakage detected')
            future_checked += 1
        if kind == 'ORIGINAL':
            initial_original += old
            final_original += amount
        if amount == old:
            continue
        require(month > cut, 'Attempt to edit actual amount')
        r['budget_amount_gbp'] = str(amount)
        g['recalibrated_budget_amount_gbp'] = str(amount)
        g['budget_change_gbp'] = str(amount-D(g['previous_budget_amount_gbp']))
        g['favourable_variance_gbp'] = str(amount-act)
        changed.append(g['budget_id'])
        proof.append(dict(budget_id=g['budget_id'],budget_version_code=g['budget_version_code'],
                          period_number=month,branch_id=g['branch_id'],information_cutoff=expected_cutoff,
                          planning_method=method,prior_stage131_budget_gbp=old,corrected_budget_gbp=amount,
                          correction_gbp=amount-old,actual_gbp_for_review_only=act))
    require(initial_original == D('60000') and final_original == ANNUAL and
            future_checked == 84 and actual_checked == 9300 and len(changed) == 84,
            'Unexpected correction scope or first-year depreciation seed')
    return proof, dict(old_first_year_original_depreciation_gbp=str(initial_original),
                      corrected_first_year_original_depreciation_gbp=str(final_original),
                      corrected_rows=len(changed),actual_to_date_rows_preserved=actual_checked,
                      corrected_future_rows_cutoff_invariance_checked=future_checked)


def reaggregate(b, grain, old_monthly, old_annual):
    bm, am = defaultdict(Counter), defaultdict(Counter)
    for g in grain:
        key = (g['budget_version_id'],g['fiscal_period_id'])
        code = g['account_code']
        bm[key][code] += D(g['recalibrated_budget_amount_gbp'])
        am[key][code] += D(g['actual_amount_gbp'])
    monthly, annual = [], []
    ba, aa, fx = defaultdict(Counter), defaultdict(Counter), Counter()
    def compare(old, new):
        require(set(old) == set(new), 'Variance evidence column mismatch')
        delta = D(new['budget_depreciation_gbp']) - D(old['budget_depreciation_gbp'])
        for k, v in new.items():
            if k == 'budget_depreciation_gbp' or k == 'favourable_depreciation_variance_gbp':
                require(D(v) == D(old[k])+delta, 'Depreciation change mismatch')
            elif k in ('budget_ebit_gbp','budget_profit_before_fx_gbp'):
                require(D(v) == D(old[k])-delta, 'Profit change mismatch')
            elif k in ('favourable_ebit_variance_gbp','favourable_profit_before_fx_variance_gbp'):
                require(D(v) == D(old[k])+delta, 'Profit variance mismatch')
            elif k.startswith(('budget_','actual_','favourable_')) and k.endswith('_gbp'):
                require(D(v) == D(old[k]), 'Unrelated financial amount changed: '+k)
            else:
                require(str(v) == old[k], 'Unrelated metadata changed: '+k)
        if int(old['fiscal_year']) != YEAR or old.get('period_basis') == 'ACTUAL_TO_DATE':
            require(delta == ZERO, 'Later year or actual period changed')
    for old in old_monthly:
        vid,pid=old['budget_version_id'],old['fiscal_period_id']
        key=vid,pid
        meta={k:old[k] for k in ('budget_version_id','budget_version_code','fiscal_year','period_number',
                 'fiscal_period_id','period_start','period_end','information_cutoff','period_basis')}
        f=D(old['actual_net_fx_gain_gbp'])
        new=b.variance_row(meta,bm[key],am[key],f)
        compare(old,new)
        monthly.append(new)
        ba[vid].update(bm[key]);aa[vid].update(am[key]);fx[vid]+=f
    for old in old_annual:
        vid=old['budget_version_id']
        meta={k:old[k] for k in ('budget_version_id','budget_version_code','fiscal_year','version_kind',
                  'information_cutoff','actual_to_date_months','planned_months')}
        new=b.variance_row(meta,ba[vid],aa[vid],fx[vid])
        compare(old,new)
        annual.append(new)
    require(len(monthly)==180 and len(annual)==15 and len(bm)==180, 'Variance coverage mismatch')
    return monthly,annual


def run(root, approve=None):
    b=module('131_recalibrate_learning_financial_budgets.py','stage131')
    r=module('132_review_learning_business_readiness.py','stage132')
    reports=root/'reports'
    op=reports/OLD_REVIEW; bp=reports/OLD_BUDGET; fp=reports/FINAL
    old=load(op); oldb=load(bp); final=load(fp)
    require(old['validation_pass'] and old['business_screen_pass'] and old['approval_eligible'] and
            old['review_status']=='REVIEW_REQUIRED' and not old['database_loaded'] and
            not old['business_approval_complete'] and old['budget_recalibration_sha256']==sha(bp) and
            old['final_fx_financial_validation_sha256']==sha(fp)==oldb['final_fx_financial_validation_sha256'] and
            old['canonical_manifest_sha256']==oldb['canonical_manifest_sha256']==final['canonical_manifest_sha256'] and
            oldb['budget_status']=='DRAFT' and oldb['actual_to_date_pass'] and oldb['no_future_actual_leakage_pass'] and
            final['fx_integration_complete'], 'Original review dependency mismatch')
    require(not (reports/APPROVAL).exists(), 'An approval already exists. Do not silently replace it.')
    print('Verifying original readiness review and every reviewed source fingerprint...',flush=True)
    verify_fingerprints(root,old['source_fingerprints'])
    od=verify_workspace(root,old,'learning_readiness_review_')
    bd=verify_workspace(root,oldb,'learning_budget_recalibration_')
    fd=verify_workspace(root,final,'fx_learning_final_financials_')
    files=dict(old['source_fingerprints'])
    for p in (op,bp,fp,od/'manifest.json',bd/'manifest.json',fd/'manifest.json'):
        add_fingerprint(root,files,p)
    for n in old['sha256']:
        add_fingerprint(root,files,od/n)
    if approve is not None:
        np=reports/NEW_REVIEW; cbp=reports/NEW_BUDGET
        require(sha(np)==approve,'New review SHA256 does not match')
        review=load(np); budget=load(cbp)
        require(review['validation_pass'] and review['business_screen_pass'] and review['approval_eligible'] and
                review['review_status']=='REVIEW_REQUIRED' and review['original_business_review_sha256']==sha(op) and
                review['budget_recalibration_sha256']==sha(cbp) and review['budget_workspace']==budget['plan_path'] and
                budget['original_budget_recalibration_sha256']==sha(bp) and
                budget['depreciation_correction_complete'] and not review['database_loaded'],
                'Corrected review not eligible')
        verify_workspace(root,review,'learning_readiness_corrected_')
        verify_workspace(root,budget,'learning_budget_depreciation_corrected_')
        verify_fingerprints(root,review['source_fingerprints'])
        result={k:review[k] for k in ('profile','workspace','canonical_manifest_sha256','configuration_sha256',
            'final_fx_financial_validation_sha256','monthly_fx_journal_integration_sha256','budget_recalibration_sha256',
            'budget_workspace','monthly_gl_workspace','final_financials_workspace','commercial_workspace','bank_workspace',
            'reconciliation_workspace','inventory_workspace','source_fingerprints')}
        result.update(validation_pass=True,business_review_sha256=approve,review_workspace=review['plan_path'],
            budget_report=NEW_BUDGET,business_review_report=NEW_REVIEW,approved_policies=review['policies_requiring_owner_acceptance'],
            review_diagnostics_acknowledged=review['review_diagnostics'],approval_method='Explicit project owner execution with corrected review SHA256',
            business_approval_complete=True,ageing_realism_approved=True,capital_calibrated=True,budget_approved=True,
            budget_approval_scope='Synthetic planning policy and amounts only; budget_versions remain DRAFT for SQL workflow.',
            budget_status='DRAFT',interim_revaluation_complete=True,fx_integration_complete=True,canonical_assembly_ready=True,
            learning_generation_ready=False,database_loaded=False,scope='Owner acceptance only; canonical assembly and PostgreSQL certification pending.')
        r.atomic_json(reports/APPROVAL,result)
        print(json.dumps({k:v for k,v in result.items() if k!='source_fingerprints'},indent=2))
        print('Report:',reports/APPROVAL);return

    # Account IDs are taken from the reviewed commercial master, not hardcoded.
    ad=(root/old['commercial_workspace']/'accounts.csv').resolve()
    require(str(ad.relative_to(root)) in files and sha(ad)==files[str(ad.relative_to(root))],'Account master not bound to review')
    accounts={x['account_id']:x['account_code'] for x in rows(ad)}
    budgets=rows(bd/'budgets.csv'); grain=rows(bd/'budget_grain_variance.csv'); versions=rows(bd/'budget_versions.csv')
    old_budgets=[x.copy() for x in budgets]; old_grain=[x.copy() for x in grain]
    print('Correcting only first-year future depreciation plans...',flush=True)
    proof, stats=correction(b,budgets,grain,versions,accounts)
    changed_ids={x['budget_id'] for x in proof}
    require(all(a==z if a['budget_id'] not in changed_ids else
                all(a[k]==z[k] for k in a if k!='budget_amount_gbp') for a,z in zip(old_budgets,budgets)),
                'Budget ID, grain, or unrelated row changed')
    mutable={'recalibrated_budget_amount_gbp','budget_change_gbp','favourable_variance_gbp'}
    require(all(a==z if a['budget_id'] not in changed_ids else
                all(a[k]==z[k] for k in a if k not in mutable) for a,z in zip(old_grain,grain)),
                'Unrelated budget evidence changed')
    oldmonthly=rows(bd/'monthly_budget_actual_variance.csv'); oldannual=rows(bd/'annual_budget_actual_variance.csv')
    monthly, annual=reaggregate(b,grain,oldmonthly,oldannual)
    oldannualmap=b.index(oldannual,'budget_version_id')
    annualactual=b.index(rows(fd/'annual_financial_statements.csv'),'fiscal_year')
    reviewrows=[];diagnostics=[];comparison=[]
    for x in annual:
        vid=x['budget_version_id']; year=x['fiscal_year']; act=annualactual[year]; prev=oldannualmap[vid]
        require(all(D(x['actual_'+k+'_gbp'])==D(act[k]) for k in ('net_revenue','depreciation','net_fx_gain','profit_before_tax')),
                'Actual differs from final financial statement')
        br=D(x['budget_net_revenue_gbp']); ar=D(x['actual_net_revenue_gbp']); bp_=D(x['budget_profit_before_fx_gbp'])
        ap=D(x['actual_profit_before_fx_gbp']); dep=D(x['budget_depreciation_gbp']); real=D(x['actual_depreciation_gbp'])
        row=dict(fiscal_year=year,budget_version_code=x['budget_version_code'],version_kind=x['version_kind'],
             information_cutoff=x['information_cutoff'],actual_to_date_months=x['actual_to_date_months'],
             budget_net_revenue_gbp=br,actual_net_revenue_gbp=ar,revenue_variance_pct=r.percent(ar-br,br),
             budget_ebitda_gbp=D(x['budget_ebitda_gbp']),actual_ebitda_gbp=D(x['actual_ebitda_gbp']),
             budget_ebitda_margin_pct=r.percent(D(x['budget_ebitda_gbp']),br),actual_ebitda_margin_pct=r.percent(D(x['actual_ebitda_gbp']),ar),
             budget_depreciation_gbp=dep,actual_depreciation_gbp=real,budget_profit_before_fx_gbp=bp_,
             actual_profit_before_fx_gbp=ap,favourable_profit_variance_gbp=ap-bp_,actual_net_fx_gain_gbp=D(x['actual_net_fx_gain_gbp']),
             actual_profit_before_tax_gbp=D(x['actual_profit_before_tax_gbp']))
        reviewrows.append(row)
        if int(year)==YEAR:
            comparison.append(dict(version=x['budget_version_code'],prior_depreciation_gbp=prev['budget_depreciation_gbp'],
                corrected_depreciation_gbp=dep,actual_depreciation_gbp=real,prior_planned_pre_fx_profit_gbp=prev['budget_profit_before_fx_gbp'],
                corrected_planned_pre_fx_profit_gbp=bp_,actual_pre_fx_profit_gbp=ap))
        if bp_<0:diagnostics.append(f"{x['budget_version_code']}: planned pre-FX loss GBP {bp_:.2f}.")
        if D(x['actual_to_date_months'])==0 and real>0 and dep>2*real:
            diagnostics.append(f"{x['budget_version_code']}: planned depreciation exceeds twice the subsequent realised amount; review, not a leakage failure.")
    diagnostics.extend(x for x in old['review_diagnostics'] if not x.startswith(tuple(v['budget_version_code']+':' for v in reviewrows)))
    diagnostics.append('The GBP 15,000 planned acquisition envelope, five-year life, zero residual and half-year convention are proposed synthetic assumptions, not inferred from actuals or an externally approved capital budget.')
    policy=('First-year account 6800 only: proposed GBP 15000 acquisition envelope, five-year straight-line life, zero residual and half-year convention; '
            'GBP 1500 annual depreciation equally assigned across four branches and 12 months. June/September future months blend the seed with allowed YTD average. '
            'Later years and every other account retain original Stage 28 policy.')
    cal=(root/'data/calibration/learning').resolve()
    out=Path(tempfile.mkdtemp(prefix='learning_budget_depreciation_corrected_',dir=cal))
    outputs={'budgets.csv':budgets,'budget_versions.csv':versions,'budget_grain_variance.csv':grain,
             'monthly_budget_actual_variance.csv':monthly,'annual_budget_actual_variance.csv':annual,'depreciation_correction_evidence.csv':proof}
    for name,data in outputs.items():
        if name=='budget_versions.csv':
            shutil.copyfile(bd/name,out/name);require(rows(out/name)==versions,'Version readback mismatch')
        else:checked_write(b,out/name,data)
    corrected=dict(oldb)
    # Recompute all amount-dependent summary fields; preserve original validation provenance.
    summaries=[]; counts=Counter(); version_counts=Counter()
    for g in grain:
        if D(g['budget_change_gbp']):
            counts[g['budget_version_code'].split('-',1)[1]]+=1;version_counts[g['budget_version_id']]+=1
    newannualmap=b.index(annual,'budget_version_id')
    for s in oldb['budget_version_summary']:
        s=dict(s); vid=s['budget_version_id']; a=newannualmap[vid]
        s.update(changed_rows=version_counts[vid],new_budget_net_revenue_gbp=a['budget_net_revenue_gbp'],
            new_budget_profit_before_fx_gbp=a['budget_profit_before_fx_gbp'])
        summaries.append(s)
    corrected.update(plan_path=str(out.relative_to(root)),evidence_file_count=4,row_counts={Path(n).stem:len(d) for n,d in outputs.items()},
        sha256={n:sha(out/n) for n in outputs},original_budget_recalibration_sha256=sha(bp),
        original_budget_workspace=oldb['plan_path'],depreciation_correction_complete=True,first_year_depreciation_policy=policy,
        original_budget_policy=oldb['budget_policy'],budget_policy=policy,changed_budget_rows=sum(counts.values()),
        changed_budget_rows_by_version_kind=dict(counts),budget_version_summary=summaries,correction_checks=stats,
        original_budget_reproduction_scope='Stage 131 immutable source budget was reproduced before this separate policy correction.',
        scope='Isolated DRAFT correction to 2021 depreciation future plans only. Prior Stage 131 output preserved. Synthetic policy awaits explicit approval; do not load.')
    r.atomic_json(out/'manifest.json',corrected)
    r.atomic_json(reports/NEW_BUDGET,corrected)
    for p in [reports/NEW_BUDGET,out/'manifest.json']+[out/n for n in outputs]:
        add_fingerprint(root,files,p)
    rd=Path(tempfile.mkdtemp(prefix='learning_readiness_corrected_',dir=cal))
    for n in ('monthly_fx_ageing_review.csv','bank_liquidity_review.csv'):
        shutil.copyfile(od/n,rd/n)
        require(sha(rd/n)==old['sha256'][n],'Unchanged review evidence differs')
    checked_write(b,rd/'annual_budget_review.csv',reviewrows)
    review=dict(old)
    policies=dict(old['policies_requiring_owner_acceptance'])
    policies['budgeting']=policy+' '+oldb['budget_policy']+' (with the stated 2021 depreciation exception). '+oldb['fx_budget_policy']
    review.update(plan_path=str(rd.relative_to(root)),budget_workspace=corrected['plan_path'],budget_recalibration_sha256=sha(reports/NEW_BUDGET),
        original_business_review_sha256=sha(op),original_budget_recalibration_sha256=sha(bp),
        budget_report=NEW_BUDGET,source_fingerprints=files,budget_review=reviewrows,review_diagnostics=diagnostics,
        policies_requiring_owner_acceptance=policies,sha256={n:sha(rd/n) for n in old['sha256']},
        depreciation_correction_complete=True,depreciation_correction=stats,first_year_budget_comparison=comparison,
        scope='Corrected budget readiness review. Original operational, ageing and funding checks retained only after all original source fingerprints were verified; all 15 budget versions and 180 variance months recomputed. Await explicit owner approval.')
    verify_fingerprints(root,files)
    r.atomic_json(rd/'manifest.json',review);r.atomic_json(reports/NEW_REVIEW,review)
    print(json.dumps(dict(validation_pass=True,profile='learning',**stats,first_year_budget_comparison=comparison,
        years_checked=5,budget_versions_checked=15,budget_months_checked=180,budget_rows_checked=22320,
        actual_financials_unchanged=True,non_depreciation_rows_unchanged=True,later_years_unchanged=True,
        no_future_actual_leakage_pass=True,budget_workspace=corrected['plan_path'],review_workspace=review['plan_path'],
        business_target_checks=review['business_target_checks'],business_screen_pass=review['business_screen_pass'],
        approval_eligible=review['approval_eligible'],review_diagnostics=diagnostics,
        budget_status='DRAFT',business_approval_complete=False,canonical_assembly_ready=False,
        learning_generation_ready=False,database_loaded=False),indent=2,default=str))
    print('Budget report:',reports/NEW_BUDGET)
    print('Review report:',reports/NEW_REVIEW)
    print('Review SHA256:',sha(reports/NEW_REVIEW))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--approve-review',help='Explicitly approve the corrected review using its exact SHA256')
    a=p.parse_args()
    run(a.root.resolve(),a.approve_review)


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:
        raise SystemExit('BLOCKED: '+str(e))
