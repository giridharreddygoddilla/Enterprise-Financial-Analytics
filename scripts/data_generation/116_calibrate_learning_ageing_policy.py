"""Phase 09L6X: In-memory candidate payment/ageing calibration.

Reproduce the Stage 115 checkpoint, then probe alternative settlement
schedules using the isolated Stage 17, 19 and 20 builders. No CSV or SQL
writes and no changes to generator files. Proposed tail preferences are
diagnostics, not approved business thresholds.
"""
import argparse
import importlib.util
import json
import os
import sys
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

# Mutually exclusive credit settlement cohorts: a small unresolved tail,
# late partial/full settlement, rare long-delay settlement, otherwise on time.
# Percentages are proposed synthetic scenario parameters, not industry facts.
POLICIES = {
    'lower_tail': dict(unresolved_customer=.002, unresolved_supplier=.001,
                       late=.12, long_delay=.003, zero_term_delay=.002),
    'balanced': dict(unresolved_customer=.004, unresolved_supplier=.002,
                     late=.145, long_delay=.005, zero_term_delay=.003),
    'higher_tail': dict(unresolved_customer=.008, unresolved_supplier=.004,
                        late=.17, long_delay=.008, zero_term_delay=.005),
}
ZERO = D(0)


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def schedule(r, u, day, due, amount, terms, side, rating, policy):
    """Choose a complete lifecycle at invoice creation; no future data used."""
    if terms == 0:
        if u < policy['zero_term_delay']:
            return [(day + timedelta(days=r.randint(1, 7)), amount)]
        return [(day, amount)]
    risk_factor = {'LOW': .5, 'MEDIUM': 1, 'HIGH': 2}.get(rating, 1)
    unresolved = (policy['unresolved_customer'] * risk_factor if side == 'customer'
                  else policy['unresolved_supplier'])
    half = (amount / 2).quantize(D('.01'), rounding=ROUND_HALF_UP)
    if u < unresolved:
        # Rare unresolved items: half never paid, half have partial settlement.
        return [(due, half)] if u < unresolved / 2 and ZERO < half < amount else []
    if u < unresolved + policy['long_delay']:
        return [(due + timedelta(days=r.randint(181, 270)), amount)]
    if u < unresolved + policy['long_delay'] + policy['late']:
        # One third of the late cohort makes a partial payment on time.
        delay = timedelta(days=r.randint(1, 90))
        if u < unresolved + policy['long_delay'] + policy['late'] / 3 and ZERO < half < amount:
            return [(due, half), (due + delay, amount-half)]
        return [(due + delay, amount)]
    return [(max(day, due - timedelta(days=r.randint(0, 10))), amount)]


def candidate_builder(path, side, policy):
    """Use the existing generator machinery; replace only the schedule branch."""
    original = path.read_text(encoding='utf-8-sig')
    marker = '        if not terms:\n' if side == 'customer' else '        if u<.05:schedule=[]\n'
    end_marker = '        for dt,a in schedule:\n'
    if original.count(marker) != 1 or original.count(end_marker) != 1:
        raise ValueError(f'Unexpected payment generator structure: {path}')
    start = original.index(marker)
    end = original.index(end_marker, start)
    rating = "c['credit_risk_rating']" if side == 'customer' else 'None'
    replacement = (f"        schedule=scenario_schedule(r,u,day,due,amt,"
                   f"int(h['payment_terms_days']),'{side}',{rating},scenario_policy)\n")
    patched = original[:start] + replacement + original[end:]
    namespace = dict(__name__='isolated_ageing_probe', __file__=str(path),
                     scenario_schedule=schedule, scenario_policy=policy)
    exec(compile(patched, str(path), 'exec'), namespace)
    return namespace['build']


def csv_records(records):
    """Match Schema.write_csv then csv.DictReader, without touching disk."""
    return [{k: (r"\N" if v is None else str(v)) for k,v in row.items()} for row in records]


def amount(r):
    return D(r['subtotal_amount']) - D(r['discount_amount']) + D(r['shipping_amount']) + D(r['tax_amount'])


def validate_and_measure(age, side, invoices, payments, allocations, adjustments, cfg, target):
    """In-memory chronological invoice/source replay, including credits and refunds."""
    start, cutoff = (date.fromisoformat(cfg[k]) for k in ('start_date', 'end_date'))
    ends = age.month_ends(start, cutoff)
    party_key = side + '_id'
    documents, events = {}, []
    sums = defaultdict(lambda: ZERO)
    opening = {}
    credit_paid, late_paid = set(), set()
    for typ, records in [('invoice', invoices), ('payment', payments),
                         ('credit_note', adjustments[side+'_credit_notes'])]:
        for r in records:
            k = (typ, str(r[side+'_'+typ+'_id']))
            day = date.fromisoformat(str(r[typ+'_date']))
            amt = D(r['amount']) if typ == 'payment' else amount(r)
            age.require(k not in documents and start <= day <= cutoff and amt > 0 and
                        r['currency_code'] == 'GBP' and D(r['exchange_rate_to_gbp']) == 1,
                        f'Bad document {side} {k}')
            documents[k] = (day, str(r[party_key]), r, amt)
            events.append((day, 0, typ, k[1], k, None, amt))
            sums[typ] += amt
            if typ == 'invoice':
                opening[k] = amt
    for typ, records in [('payment_allocation', allocations),
                         ('credit_note_allocation', adjustments[side+'_credit_note_allocations']),
                         ('refund', adjustments[side+'_refunds'])]:
        seen = set()
        for r in records:
            key = str(r[side+'_'+typ+'_id'])
            day = date.fromisoformat(str(r['refund_date' if typ == 'refund' else 'allocation_date']))
            age.require(key not in seen and start <= day <= cutoff and r['currency_code'] == 'GBP',
                        f'Bad event {side} {typ} {key}')
            seen.add(key)
            if typ == 'refund':
                refs = [(t, str(r.get(side+'_'+t+'_id'))) for t in ('payment', 'credit_note')
                        if r.get(side+'_'+t+'_id') not in (None, '', r'\N')]
                age.require(len(refs) == 1, 'Bad refund source')
                source, dest, priority = refs[0], None, 2
                amt = D(r['amount'])
            else:
                t = typ.removesuffix('_allocation')
                age.require(r['allocation_type'] == 'APPLICATION', 'Unsupported reversal')
                source = (t, str(r[side+'_'+t+'_id']))
                dest = ('invoice', str(r[side+'_invoice_id']))
                amt, priority = D(r['allocated_amount']), 1
            age.require(source in documents and amt > 0 and documents[source][0] <= day and
                        documents[source][1] == str(r[party_key]), 'Invalid source date/party')
            if dest is not None:
                age.require(dest in documents and documents[dest][0] <= day and
                            documents[dest][1] == documents[source][1], 'Invalid invoice date/party')
                h = documents[dest][2]
                if typ == 'payment_allocation' and int(h['payment_terms_days']) > 0:
                    credit_paid.add(dest)
                    if day > date.fromisoformat(str(h['due_date'])):
                        late_paid.add(dest)
            events.append((day, priority, typ, key, source, dest, amt))
            sums[typ] += amt

    events.sort(key=lambda x: x[:4])
    cursor, balances, monthly = 0, {}, []
    for end in ends:
        while cursor < len(events) and events[cursor][0] <= end:
            _, priority, typ, key, source, dest, amt = events[cursor]
            cursor += 1
            if priority == 0:
                balances[source] = amt
                continue
            age.require(source in balances and balances[source] >= amt, f'Overallocated source: {side} {source}')
            balances[source] -= amt
            if dest:
                age.require(dest in balances and balances[dest] >= amt, f'Overallocated invoice: {side} {dest}')
                balances[dest] -= amt
        ageing = dict.fromkeys(age.BUCKETS, ZERO)
        counts = dict.fromkeys(age.BUCKETS, 0)
        unapplied, zero_term_old = ZERO, ZERO
        old_unpaid, old_partial = ZERO, ZERO
        old_unpaid_n = old_partial_n = 0
        for key, value in balances.items():
            if key[0] != 'invoice':
                unapplied += value
                continue
            if value == ZERO:
                continue
            h = documents[key][2]
            days = (end - date.fromisoformat(str(h['due_date']))).days
            b = age.bucket(days)
            ageing[b] += value
            counts[b] += 1
            if b == '181+':
                if value == opening[key]:
                    old_unpaid += value
                    old_unpaid_n += 1
                else:
                    old_partial += value
                    old_partial_n += 1
                if int(h['payment_terms_days']) == 0:
                    zero_term_old += value
        outstanding = sum(ageing.values(), ZERO)
        monthly.append(dict(as_of=end.isoformat(), outstanding_gbp=outstanding,
                            advance_gbp=unapplied, ageing_gbp=ageing, open_counts=counts,
                            aged_181_plus_pct=age.pct(ageing['181+'], outstanding),
                            old_fully_unpaid_gbp=old_unpaid, old_partially_reduced_gbp=old_partial,
                            old_fully_unpaid_count=old_unpaid_n, old_partially_reduced_count=old_partial_n,
                            old_zero_term_gbp=zero_term_old))
    age.require(cursor == len(events), 'Unreplayed events')
    closing = monthly[-1]
    age.require(closing['outstanding_gbp'] == sums['invoice'] - sums['payment_allocation']
                - sums['credit_note_allocation'], 'Invoice control mismatch')
    age.require(closing['advance_gbp'] == sums['payment'] + sums['credit_note']
                - sums['payment_allocation'] - sums['credit_note_allocation'] - sums['refund'],
                'Advance control mismatch')
    late_pct = age.pct(len(late_paid), len(credit_paid))
    passed = bool(credit_paid) and D(target[0])*len(credit_paid) <= 100*len(late_paid) <= D(target[1])*len(credit_paid)
    return dict(closing=closing, monthly=monthly, documents=len(documents),
                payment_count=len(payments), payment_allocation_count=len(allocations),
                paid_credit_invoices=len(credit_paid), late_credit_invoices=len(late_paid),
                conditional_late_pct=late_pct, conditional_late_target_pass=passed,
                months_181_plus_majority=sum(x['ageing_gbp']['181+']*2 > x['outstanding_gbp'] for x in monthly),
                net_payment_cash_gbp=sums['payment']-sums['refund'],
                event_totals_gbp=dict(sums))


def run(root):
    script_dir = Path(__file__).resolve().parent
    age = module(script_dir/'115_validate_learning_ageing_realism.py', 'stage115')
    req = age.require
    reports = root/'reports'
    audit_path = reports/'phase09l6w_learning_ageing_realism.json'
    prior_path = reports/'phase09l6v_learning_financial_integration.json'
    hashes = {p: age.sha(p) for p in (audit_path, prior_path, script_dir/'115_validate_learning_ageing_realism.py')}
    audit, prior = age.load(audit_path), age.load(prior_path)
    req(audit['profile'] == prior['profile'] == 'learning' and audit['validation_pass']
        and audit['control_reconciliation_pass'] and audit['ageing_diagnostic_review_required']
        and audit['ageing_realism_status'] == 'REVIEW_REQUIRED'
        and audit['financial_integration_sha256'] == hashes[prior_path]
        and not audit['ageing_realism_approved'], 'Stage 115 gate not satisfied')
    work = (root/audit['workspace']).resolve()
    req(work.parent == (root/'data/calibration/learning').resolve()
        and work.name.startswith('financial_learning_'), 'Unsafe workspace')
    base, scripts = work/'data/generated/learning', work/'scripts/data_generation'
    manifest_path, config_path = base/'canonical_dataset_manifest.json', work/'config/learning.json'
    hashes.update({manifest_path: age.sha(manifest_path), config_path: age.sha(config_path)})
    req(hashes[manifest_path] == audit['canonical_manifest_sha256'] == prior['canonical_manifest_sha256']
        and hashes[config_path] == audit['configuration_sha256'], 'Checkpoint evidence changed')
    manifest, cfg = age.load(manifest_path), age.load(config_path)
    req(manifest['validation_pass'] and manifest['profile'] == cfg['profile'] == 'learning'
        and cfg['base_currency'] == 'GBP' and manifest['table_count'] == len(manifest['tables']) == 53
        and manifest['total_rows'] == prior['total_rows'], 'Coverage/profile mismatch')
    paths = {}
    for t in manifest['tables']:
        path = (work/t['path']).resolve()
        req(path.is_relative_to(base) and t['table'] not in paths and age.sha(path) == t['sha256'],
            'Canonical table changed: '+t['table'])
        paths[t['table']] = path
        hashes[path] = t['sha256']
    for name, digest in manifest['upstream_manifest_sha256'].items():
        p = (base/name/'manifest.json').resolve()
        req(p.is_relative_to(base) and age.sha(p) == digest, 'Upstream manifest changed: '+name)
        hashes[p] = digest

    sys.path.insert(0, str(scripts))
    generator_paths = {}
    for side, i in [('customer',17),('supplier',19),('adjustments',20)]:
        matches = list(scripts.glob(f'{i}_*.py'))
        req(len(matches)==1, f'Missing or duplicate generator stage {i}')
        generator_paths[side]=matches[0]
    for p in list(generator_paths.values()) + list((scripts/'generators').glob('*.py')):
        hashes[p] = age.sha(p)
    adjustments_builder = module(generator_paths['adjustments'],'ageing_adjustment_builder').build
    shared = {k:list(age.rows(paths[k])) for k in ('accounts','bank_accounts','payment_methods')}
    target = audit['conditional_late_payment_target_pct']
    results = {}
    for side in ('customer','supplier'):
        print('Reproducing checkpoint and probing policies:',side,flush=True)
        masters = dict(shared)
        for n in (side+'s',side+'_invoices',side+'_invoice_items'):
            masters[n] = list(age.rows(paths[n]))
        original = module(generator_paths[side], 'ageing_original_'+side).build
        scenarios = {}
        for name, policy in [('baseline',None),*POLICIES.items()]:
            build = original if name == 'baseline' else candidate_builder(generator_paths[side],side,policy)
            payments, allocations, _, _ = build(cfg, masters)
            payments, allocations = csv_records(payments), csv_records(allocations)
            data = dict(masters, **{side+'_payments':payments,side+'_payment_allocations':allocations})
            adjusted, _, _ = adjustments_builder(cfg,data,side)
            measured = validate_and_measure(age,side,masters[side+'_invoices'],payments,allocations,adjusted,cfg,target)
            closing = measured['closing']
            if name == 'baseline':
                expected = audit['results'][side]
                req(measured['paid_credit_invoices'] == expected['paid_credit_invoices']
                    and measured['late_credit_invoices'] == expected['late_credit_invoices']
                    and closing['outstanding_gbp'] == D(expected['closing']['invoice_outstanding_gbp'])
                    and closing['advance_gbp'] == D(expected['closing']['unapplied_advances_and_credits_gbp'])
                    and all(v == D(expected['closing']['ageing_gbp'][k]) for k,v in closing['ageing_gbp'].items())
                    and measured['months_181_plus_majority'] == expected['months_181_plus_majority']
                    and measured['event_totals_gbp'] == {k:D(v) for k,v in expected['total_by_event_type_gbp'].items()},
                    f'Original generator failed to reproduce Stage 115: {side}')
            else:
                baseline = scenarios['baseline']
                measured['net_cash_change_vs_baseline_gbp'] = measured['net_payment_cash_gbp'] - baseline['net_payment_cash_gbp']
                measured['old_balance_reduction_vs_baseline_gbp'] = baseline['closing']['ageing_gbp']['181+'] - closing['ageing_gbp']['181+']
                measured['screen_pass'] = (measured['conditional_late_target_pass']
                    and measured['old_balance_reduction_vs_baseline_gbp'] > 0
                    and closing['ageing_gbp']['181+'] * 2 <= closing['outstanding_gbp'])
            measured['policy'] = policy
            scenarios[name] = measured
            print(' ',name,'late %:',measured['conditional_late_pct'],
                  '181+ %:',closing['aged_181_plus_pct'],flush=True)
        results[side] = scenarios
    # Prefer one coherent policy across both sides, not separate opportunistic winners.
    candidates = [n for n in POLICIES if all(results[s][n]['screen_pass'] for s in results)]
    selected = min(candidates,key=lambda n: (
        sum(abs(results[s][n]['conditional_late_pct']-D(15)) for s in results),
        sum(results[s][n]['closing']['ageing_gbp']['181+'] for s in results))) if candidates else None
    net_cash_delta = None if not selected else (
        results['customer'][selected]['net_cash_change_vs_baseline_gbp']
        - results['supplier'][selected]['net_cash_change_vs_baseline_gbp'])
    req(all(age.sha(p)==h for p,h in hashes.items()), 'Inputs mutated')
    result = dict(validation_pass=True, profile='learning', workspace=str(work.relative_to(root)),
        canonical_manifest_sha256=hashes[manifest_path], ageing_audit_sha256=hashes[audit_path],
        baseline_reproduced=True, candidate_policies=POLICIES, proposed_policy=selected,
        proposed_screen_pass=bool(selected), projected_net_cash_change_gbp=net_cash_delta,
        ageing_realism_approved=False, capital_calibrated=False, learning_generation_ready=False,
        database_loaded=False, results=results,
        scope=('In-memory regenerated receipts, allocations, price adjustments and refunds; '
               'late target 10–20% conditional on observed allocations. Non-majority 181+ '
               'is a proposed screening diagnostic only. Cash delta excludes new bank '
               'funding/reconciliation, full GL and capital replay. No CSV, generator or SQL writes.'))
    dest = reports/'phase09l6x_learning_ageing_policy_calibration.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name)
        try:
            json.dump(result,f,indent=2,default=str)
            f.write('\n')
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp,dest)
    finally:
        tmp.unlink(missing_ok=True)
    summary={k:v for k,v in result.items() if k!='results'}
    summary['results']={s:{n:{k:v for k,v in r.items() if k!='monthly'} for n,r in scenarios.items()}
                        for s,scenarios in results.items()}
    print(json.dumps(summary,indent=2,default=str))
    print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,StopIteration) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
