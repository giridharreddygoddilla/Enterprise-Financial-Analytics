"""Phase 09L6W: Independent monthly GBP AR/AP ageing and control reconciliation.

Read-only against the Script 114 CSV checkpoint. Writes one JSON audit report.
The 181+ majority flag is diagnostic, not an approved business target.
"""
import argparse
import calendar
import csv
import hashlib
import json
import os
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

ZERO = D(0)
BUCKETS = ('CURRENT', '1-30', '31-60', '61-90', '91-180', '181+')
NULLS = (None, '', r'\N')
CONTROL = {'customer': ('1200', '2400', D(1)),
           'supplier': ('2100', '1510', D(-1))}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream)


def money(value):
    amount = D(value)
    require(amount.is_finite() and amount == amount.quantize(D('.01')),
            f'Invalid GBP amount: {value}')
    return amount


def pct(n, d):
    return (D(n) * 100 / D(d)).quantize(D('.0001')) if d else None


def bucket(days):
    return ('CURRENT' if days <= 0 else '1-30' if days <= 30 else
            '31-60' if days <= 60 else '61-90' if days <= 90 else
            '91-180' if days <= 180 else '181+')


def month_ends(start, end):
    current = start
    dates = []
    while current <= end:
        last = date(current.year, current.month,
                    calendar.monthrange(current.year, current.month)[1])
        dates.append(min(last, end))
        current = last + timedelta(days=1)
    return dates


def ledger(paths, start, cutoff, ends):
    """Aggregate the draft-model GL control balances by journal entry date."""
    wanted = {code for pair in CONTROL.values() for code in pair[:2]}
    codes = {}
    for r in rows(paths['accounts']):
        require(r['account_id'] not in codes, 'Duplicate account ID')
        codes[r['account_id']] = r['account_code']
    require(wanted <= set(codes.values()), 'Missing GL control accounts')
    require(all(list(codes.values()).count(c) == 1 for c in wanted),
            'Duplicate GL control code')

    dates = {}
    for r in rows(paths['journal_entries']):
        key = r['journal_entry_id']
        day = date.fromisoformat(r['entry_date'])
        require(key not in dates and start <= day <= cutoff,
                f'Invalid journal date or ID: {key}')
        dates[key] = day
    movement = defaultdict(lambda: ZERO)
    for r in rows(paths['journal_entry_lines']):
        code = codes[r['account_id']]
        day = dates[r['journal_entry_id']]
        if code in wanted:
            debit = money(r['debit_amount_gbp'])
            credit = money(r['credit_amount_gbp'])
            require(debit >= 0 and credit >= 0 and (debit > 0) != (credit > 0),
                    'Invalid control journal line')
            movement[day, code] += debit - credit

    ordered = sorted(movement.items())
    running = dict.fromkeys(sorted(wanted), ZERO)
    result = {}
    cursor = 0
    for end in ends:
        while cursor < len(ordered) and ordered[cursor][0][0] <= end:
            (_, code), amount = ordered[cursor]
            running[code] += amount
            cursor += 1
        result[end] = running.copy()
    return result


def replay(paths, side, start, cutoff, ends, gl, late_range):
    """Replay document creation and applications as of each month end."""
    docs, events, paid_credit, late_credit = {}, [], set(), set()
    settled, cash_only = {}, set()
    payment_totals = defaultdict(lambda: ZERO)
    amounts = defaultdict(lambda: ZERO)
    control, advance, sign = CONTROL[side]

    for typ in ('invoice', 'payment', 'credit_note'):
        for r in rows(paths[f'{side}_{typ}s']):
            key = (typ, r[f'{side}_{typ}_id'])
            day = date.fromisoformat(r[f'{typ}_date'])
            require(key not in docs and start <= day <= cutoff,
                    f'Invalid document: {side} {key}')
            require(date.fromisoformat(r['accounting_date']) == day,
                    f'Accounting date differs from document date: {side} {key}')
            require(r['currency_code'] == 'GBP' and D(r['exchange_rate_to_gbp']) == 1,
                    f'Non-GBP document: {side} {key}')
            amount = (money(r['amount']) if typ == 'payment' else
                      money(r['subtotal_amount']) - money(r['discount_amount'])
                      + money(r['shipping_amount']) + money(r['tax_amount']))
            require(amount > 0 and r[f'{side}_id'] not in NULLS,
                    f'Invalid amount or party: {side} {key}')
            due, terms = None, None
            if typ == 'invoice':
                due = date.fromisoformat(r['due_date'])
                terms = int(r['payment_terms_days'])
                require(terms >= 0 and due == day + timedelta(days=terms),
                        f'Invalid credit terms: {side} {key}')
            docs[key] = dict(day=day, due=due, terms=terms,
                             party=r[f'{side}_id'], original=amount)
            events.append((day, 0, typ, key[1], key, None, amount))
            amounts[typ] += amount

    for typ in ('payment_allocation', 'credit_note_allocation', 'refund'):
        seen = set()
        for r in rows(paths[f'{side}_{typ}s']):
            ident = r[f'{side}_{typ}_id']
            day = date.fromisoformat(r['refund_date' if typ == 'refund'
                                     else 'allocation_date'])
            require(ident not in seen and start <= day <= cutoff,
                    f'Invalid event: {side} {typ} {ident}')
            seen.add(ident)
            require(r['currency_code'] == 'GBP', 'Non-GBP event')
            if typ == 'refund':
                require(date.fromisoformat(r['accounting_date']) == day and
                        D(r['exchange_rate_to_gbp']) == 1, 'Invalid refund date/rate')
                refs = [(t, r[f'{side}_{t}_id']) for t in ('payment', 'credit_note')
                        if r[f'{side}_{t}_id'] not in NULLS]
                require(len(refs) == 1, 'Invalid refund source')
                source, target = refs[0], None
                amount = money(r['amount'])
                priority = 2
            else:
                require(r['allocation_type'] == 'APPLICATION', 'Unsupported reversal')
                source_type = typ.removesuffix('_allocation')
                source = (source_type, r[f'{side}_{source_type}_id'])
                target = ('invoice', r[f'{side}_invoice_id'])
                amount = money(r['allocated_amount'])
                priority = 1
            require(source in docs and amount > 0, f'Invalid event source: {source}')
            party = docs[source]['party']
            require(day >= docs[source]['day'] and r[f'{side}_id'] == party,
                    f'Event date or party mismatch: {side} {typ} {ident}')
            if target:
                require(target in docs and docs[target]['party'] == party and
                        day >= docs[target]['day'], f'Invalid target: {target}')
            events.append((day, priority, typ, ident, source, target, amount))
            amounts[typ] += amount

    events.sort(key=lambda e: e[:4])
    balances = {}
    snapshots = []
    cursor = 0
    for end in ends:
        while cursor < len(events) and events[cursor][0] <= end:
            day, priority, typ, ident, source, target, amount = events[cursor]
            cursor += 1
            if priority == 0:
                require(source not in balances, 'Duplicate creation')
                balances[source] = amount
                continue
            require(source in balances and balances[source] >= amount,
                    f'Negative source residual: {side} {typ} {ident}')
            balances[source] -= amount
            if target:
                require(target in balances and balances[target] >= amount,
                        f'Negative invoice residual: {side} {typ} {ident}')
                balances[target] -= amount
                if typ == 'payment_allocation':
                    payment_totals[target] += amount
                    if docs[target]['terms'] > 0:
                        paid_credit.add(target)
                        if day > docs[target]['due']:
                            late_credit.add(target)
                if balances[target] == ZERO:
                    settled[target] = day
                    if payment_totals[target] == docs[target]['original']:
                        cash_only.add(target)

        ageing = dict.fromkeys(BUCKETS, ZERO)
        counts = dict.fromkeys(BUCKETS, 0)
        invoice_total, advance_total = ZERO, ZERO
        old_by_party = defaultdict(lambda: ZERO)
        oldest = None
        overdue_zero_term = ZERO
        for key, balance in balances.items():
            if key[0] != 'invoice':
                advance_total += balance
                continue
            invoice_total += balance
            if not balance:
                continue
            d = docs[key]
            days = (end - d['due']).days
            b = bucket(days)
            ageing[b] += balance
            counts[b] += 1
            if days > 0:
                oldest = days if oldest is None else max(oldest, days)
                if d['terms'] == 0:
                    overdue_zero_term += balance
            if b == '181+':
                old_by_party[d['party']] += balance

        expected = {control: sign * invoice_total, advance: -sign * advance_total}
        checks = {code: dict(expected_signed_gbp=expected[code],
                              actual_signed_gbp=gl[end][code],
                              difference_gbp=gl[end][code] - expected[code])
                  for code in expected}
        require(sum(ageing.values(), ZERO) == invoice_total, 'Ageing total mismatch')
        overdue = invoice_total - ageing['CURRENT']
        snapshots.append(dict(as_of=end.isoformat(), invoice_outstanding_gbp=invoice_total,
                              unapplied_advances_and_credits_gbp=advance_total,
                              ageing_gbp=ageing, open_invoice_counts=counts,
                              overdue_gbp=overdue, overdue_pct=pct(overdue, invoice_total),
                              aged_181_plus_pct=pct(ageing['181+'], invoice_total),
                              oldest_overdue_days=oldest,
                              overdue_zero_term_gbp=overdue_zero_term,
                              parties_with_181_plus=len(old_by_party),
                              top_181_plus_party_share_pct=pct(max(old_by_party.values(), default=ZERO),
                                                              ageing['181+']),
                              gl_reconciliation=checks,
                              gl_pass=all(c['difference_gbp'] == ZERO for c in checks.values())))

    require(cursor == len(events), 'Unreplayed events remain')
    closing = snapshots[-1]
    late_pct = pct(len(late_credit), len(paid_credit))
    fully_cash_paid_credit = {k for k in cash_only if docs[k]['terms'] > 0}
    fully_cash_paid_late = {k for k in fully_cash_paid_credit
                            if settled[k] > docs[k]['due']}
    months_majority = sum(s['ageing_gbp']['181+'] * 2 > s['invoice_outstanding_gbp']
                          for s in snapshots)
    return dict(documents=len(docs), allocation_and_refund_events=len(events) - len(docs),
                paid_credit_invoices=len(paid_credit), late_credit_invoices=len(late_credit),
                late_credit_invoice_pct=late_pct,
                conditional_late_payment_target_pass=bool(paid_credit) and
                    D(late_range[0]) * len(paid_credit) <= 100 * len(late_credit)
                    <= D(late_range[1]) * len(paid_credit),
                fully_cash_settled_credit_invoices=len(fully_cash_paid_credit),
                fully_cash_settled_late_invoices=len(fully_cash_paid_late),
                fully_cash_settled_late_pct=pct(len(fully_cash_paid_late),
                                               len(fully_cash_paid_credit)),
                total_by_event_type_gbp=dict(amounts),
                monthly_gl_pass=all(s['gl_pass'] for s in snapshots),
                months_181_plus_majority=months_majority,
                closing_181_plus_majority=closing['ageing_gbp']['181+'] * 2 >
                    closing['invoice_outstanding_gbp'],
                closing=closing, monthly_snapshots=snapshots)


def run(root):
    reports = root / 'reports'
    previous = reports / 'phase09l6v_learning_financial_integration.json'
    liquidity = reports / 'phase09l6u_learning_liquidity_correction.json'
    plan_path = reports / 'phase09l6b_learning_business_calibration.json'
    revised_path = reports / 'phase09l6s_learning_revised_funding.json'
    before = {p: sha(p) for p in (previous, liquidity, plan_path, revised_path)}
    prior, liq, plan, revised = map(load, (previous, liquidity, plan_path, revised_path))
    require(prior['profile'] == 'learning' and prior['validation_pass'] and
            prior['gbp_financial_integration_complete'] and not prior['database_loaded'],
            'Stage 114 financial integration gate failed')
    require(prior['liquidity_report_sha256'] == before[liquidity] and
            liq['validation_pass'] and liq['reserve_target_pass'], 'Liquidity provenance mismatch')
    require(plan['validation_pass'] and plan['profile'] == 'learning' and
            revised['validation_pass'] and revised['profile'] == 'learning',
            'Invalid planning or revised funding evidence')
    target = plan['calibration_targets']['late_credit_payment_pct']
    work = (root / prior['workspace']).resolve()
    require(work.parent == (root / 'data/calibration/learning').resolve() and
            work.name.startswith('financial_learning_'), 'Unsafe checkpoint path')
    base = work / 'data/generated/learning'
    manifest_path = base / 'canonical_dataset_manifest.json'
    config_path = work / 'config/learning.json'
    before.update({manifest_path: sha(manifest_path), config_path: sha(config_path)})
    require(before[manifest_path] == prior['canonical_manifest_sha256'],
            'Canonical manifest changed')
    require(before[config_path] == liq['configuration_sha256'], 'Configuration changed')
    m, cfg = load(manifest_path), load(config_path)
    require(m['profile'] == cfg['profile'] == 'learning' and m['validation_pass'] and
            cfg['base_currency'] == 'GBP', 'Wrong dataset profile')
    paths = {}
    require(len(m['tables']) == m['table_count'] == prior['table_count'] == 53 and
            sum(t['rows'] for t in m['tables']) == m['total_rows'] == prior['total_rows'],
            'Canonical coverage mismatch')
    for t in m['tables']:
        path = (work / t['path']).resolve()
        name = t['table']
        require(name not in paths and path.is_relative_to(base) and
                sha(path) == t['sha256'], f'Canonical table mismatch: {name}')
        paths[name] = path
        before[path] = t['sha256']
    for name, digest in m['upstream_manifest_sha256'].items():
        p = (base / name / 'manifest.json').resolve()
        require(p.is_relative_to(base) and sha(p) == digest, f'Upstream changed: {name}')
        before[p] = digest
    start, cutoff = (date.fromisoformat(cfg[k]) for k in ('start_date', 'end_date'))
    ends = month_ends(start, cutoff)
    require(start == date(2021, 1, 1) and cutoff == date(2025, 12, 31) and
            len(ends) == 60, 'Unexpected learning history')
    print('Checkpoint verified:', m['total_rows'], 'rows in 53 canonical tables', flush=True)
    gl = ledger(paths, start, cutoff, ends)
    results = {}
    for side in CONTROL:
        print('Replaying', side, 'documents across 60 month ends...', flush=True)
        result = replay(paths, side, start, cutoff, ends, gl, target)
        old = revised['results'][side]
        closing = result['closing']
        # Capital and liquidity amendments should not change commercial residuals.
        require(closing['invoice_outstanding_gbp'] == D(old['closing_invoice_gbp']) and
                closing['unapplied_advances_and_credits_gbp'] == D(old['closing_advance_gbp']) and
                all(closing['ageing_gbp'][k] == D(old['ageing_gbp'].get(k, '0'))
                    for k in BUCKETS) and
                result['paid_credit_invoices'] == old['paid_credit_invoices'] and
                result['late_credit_invoices'] == old['late_credit_invoices'],
                f'Stage 111 commercial checkpoint differs: {side}')
        results[side] = result
    require(all(sha(p) == h for p, h in before.items()), 'Input changed during the audit')

    gl_pass = all(r['monthly_gl_pass'] for r in results.values())
    late_pass = all(r['conditional_late_payment_target_pass'] for r in results.values())
    review = any(r['closing_181_plus_majority'] or r['months_181_plus_majority']
                 for r in results.values())
    result = dict(validation_pass=gl_pass and late_pass, profile='learning',
                  workspace=str(work.relative_to(root)), canonical_manifest_sha256=before[manifest_path],
                  financial_integration_sha256=before[previous],
                  revised_funding_sha256=before[revised_path],
                  configuration_sha256=before[config_path],
                  months_checked=len(ends), control_balance_checks=len(ends)*4,
                  control_reconciliation_pass=gl_pass,
                  conditional_late_payment_target_pct=target,
                  conditional_late_payment_target_pass=late_pass,
                  ageing_diagnostic_review_required=review,
                  ageing_realism_status='REVIEW_REQUIRED' if review else 'AWAITING_APPROVAL',
                  ageing_realism_approved=False,
                  learning_generation_ready=False, database_loaded=False,
                  results=results,
                  scope=('GBP event-date ageing and draft GL control reconciliation; '
                         'late target counts distinct credit invoices with at least one cash '
                         'allocation, not all credit invoices. The 181+ majority diagnostic '
                         'is not an approved target. No source CSV or SQL writes.'))
    dest = reports / 'phase09l6w_learning_ageing_realism.json'
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=reports,
                                     delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(result, f, indent=2, default=str)
            f.write('\n')
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    summary = {k: v for k, v in result.items() if k != 'results'}
    summary['results'] = {s: {k: v for k, v in r.items() if k != 'monthly_snapshots'}
                          for s, r in results.items()}
    print(json.dumps(summary, indent=2, default=str))
    print('Report:', dest)
    require(result['validation_pass'], 'Monthly control or credit lateness target failed; inspect report')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', default='learning', choices=['learning'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    args = parser.parse_args()
    run(args.root.resolve())


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise SystemExit('BLOCKED: ' + str(exc))
