"""Phase 09L7A: Readiness, deterministic FX order assignment and exact invoice pricing.

Reuse the certified development pricing/repricing functions against the
corrected learning GBP checkpoint. Write candidate plans only. No canonical
CSV, generator, bank, inventory, GL or database changes.
"""
import argparse
import csv
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

CURRENCIES = ('EUR','USD')
ZERO = D(0)


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def q(value, places='0.01'):
    return value.quantize(D(places),rounding=ROUND_HALF_UP)


def write_csv(path, rows):
    if not rows:
        raise ValueError('Empty candidate plan: '+str(path))
    with path.open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def audit_rates(age, records, start, end):
    rates={}
    numeric={}
    days=[start+timedelta(days=i) for i in range((end-start).days+1)]
    for r in records:
        if r['rate_type']!='SPOT' or r['quote_currency_code']!='GBP':
            continue
        c=r['base_currency_code']
        if c not in CURRENCIES:
            continue
        key=(c,date.fromisoformat(r['effective_date']))
        value=D(r['exchange_rate'])
        age.require(key not in rates and value.is_finite() and value>0 and
                    r['exchange_rate_id'] not in ('',r'\N'),'Invalid EUR/USD spot rate')
        rates[key]=r
        numeric[key]=value
    coverage={}
    for c in CURRENCIES:
        ages=[]
        for day in days:
            for delay in range(5):
                if (c,day-timedelta(days=delay)) in rates:
                    ages.append(delay)
                    break
            else:
                raise ValueError(f'No eligible historical {c} spot rate for {day}')
        coverage[c]=dict(dates_covered=len(ages),spot_rates=sum(k[0]==c for k in rates),
                         max_rate_age_days=max(ages),days_using_previous_rate=sum(n>0 for n in ages))
    return rates,numeric,coverage


def validate_plan(age, heads, lines, original, kind, is_order, rates):
    """Independent header/line/rate integrity checks on candidate plan."""
    key=kind+('_order_id' if is_order else '_invoice_id')
    linekey=kind+('_order_item_id' if is_order else '_invoice_item_id')
    h={r[key]:r for r in heads}
    age.require(len(h)==len(heads) and len({r[linekey] for r in lines})==len(lines)
                and set(h)<=set(original),'Duplicate or missing plan keys')
    summed=defaultdict(lambda:[ZERO,ZERO,ZERO])
    for r in lines:
        k=r[key]
        age.require(k in h and r['currency_code']==h[k]['currency_code'],'Orphan or mismatched priced line')
        gross=D(r['gross_foreign'])
        disc=D(r['discount_foreign' if is_order else 'discount_amount'])
        tax=D(r['tax_foreign' if is_order else 'tax_amount'])
        age.require(gross>=disc>=0 and tax>=0,'Invalid candidate line amounts')
        summed[k][0]+=gross
        summed[k][1]+=disc
        summed[k][2]+=tax
    for k,r in h.items():
        age.require(k in summed and r['currency_code'] in CURRENCIES,'Missing priced lines')
        gross,disc,tax=(D(r[x]) for x in ('subtotal_amount','discount_amount','tax_amount'))
        age.require(summed[k]==[gross,disc,tax],'Header line sum mismatch: '+str(k))
        total=gross-disc+D(r['shipping_amount'])+tax
        age.require(total==D(r['total_foreign']) and total>0,'Candidate total mismatch')
        day=date.fromisoformat(r['order_date' if is_order else 'invoice_date'][:10])
        rd=date.fromisoformat(r['rate_date'])
        c=r['currency_code']
        age.require(0<=(day-rd).days<=4 and (c,rd) in rates and
                    D(r['exchange_rate_to_gbp'])==D(rates[c,rd]['exchange_rate']),
                    'Future, stale or inconsistent FX rate')
        age.require(not any((c,rd+timedelta(days=i)) in rates for i in range(1,(day-rd).days+1)),
                    'Not the latest available rate')
        if not is_order:
            age.require(q(total*D(r['exchange_rate_to_gbp']))==D(r['total_gbp']) and
                        q(tax*D(r['exchange_rate_to_gbp']))==D(r['tax_gbp']) and
                        D(r['total_gbp'])==D(r['net_gbp_balancing'])+D(r['tax_gbp']),
                        'GBP invoice balancing mismatch')


def run(root,target):
    script_dir=Path(__file__).resolve().parent
    age=module(script_dir/'115_validate_learning_ageing_realism.py','stage115')
    req=age.require
    reports=root/'reports'
    baseline_path=reports/'phase09l6z_learning_ageing_financial_integration.json'
    plan_path=reports/'phase09l6b_learning_business_calibration.json'
    hashes={p:age.sha(p) for p in (baseline_path,plan_path)}
    baseline,plan=age.load(baseline_path),age.load(plan_path)
    req(baseline['validation_pass'] and baseline['profile']=='learning'
        and baseline['ageing_correction_complete'] and baseline['ageing_realism_screen_pass']
        and baseline['monthly_control_reconciliation_pass']
        and baseline['gbp_financial_integration_complete'] and baseline['reserve_target_pass']
        and baseline['profitability_target_pass'] and not baseline['database_loaded'],
        'Corrected GBP baseline gate failed')
    lower,upper=plan['calibration_targets']['foreign_order_pct']
    req(plan['validation_pass'] and plan['profile']=='learning' and lower<=target<=upper,
        'FX share outside existing calibration target')
    work=(root/baseline['workspace']).resolve()
    calibration=(root/'data/calibration/learning').resolve()
    req(work.parent==calibration and work.name.startswith('ageing_financial_learning_'),
        'Unsafe baseline workspace')
    base=work/'data/generated/learning'
    manifest_path=base/'canonical_dataset_manifest.json'
    config_path=work/'config/learning.json'
    hashes.update({manifest_path:age.sha(manifest_path),config_path:age.sha(config_path)})
    req(hashes[manifest_path]==baseline['canonical_manifest_sha256']
        and hashes[config_path]==baseline['configuration_sha256'],'Baseline checksum changed')
    manifest,cfg=age.load(manifest_path),age.load(config_path)
    req(manifest['validation_pass'] and manifest['profile']==cfg['profile']=='learning'
        and manifest['table_count']==len(manifest['tables'])==baseline['table_count']==53
        and manifest['total_rows']==baseline['total_rows'] and cfg['base_currency']=='GBP'
        and set(CURRENCIES)<=set(cfg['currencies']),'Baseline coverage/profile mismatch')
    paths={}
    counts={}
    for t in manifest['tables']:
        p=(work/t['path']).resolve()
        req(p.is_relative_to(base) and t['table'] not in paths and age.sha(p)==t['sha256'],
            'Canonical CSV changed: '+t['table'])
        paths[t['table']]=p
        counts[t['table']]=t['rows']
        hashes[p]=t['sha256']
    req(sum(counts.values())==manifest['total_rows'],'Manifest row count mismatch')
    for folder,digest in manifest['upstream_manifest_sha256'].items():
        p=(base/folder/'manifest.json').resolve()
        req(p.is_relative_to(base) and age.sha(p)==digest,'Upstream changed: '+folder)
        hashes[p]=digest
    bank=age.load(base/'integrated_bank_transactions/manifest.json')['bank_reconciliation']
    req(bank['daily_gl_reconciliation'] and len(bank['accounts'])==12
        and all(D(v['minimum_gbp'])>=5000 for v in bank['accounts'].values())
        and D(bank['closing_gbp'])==D(baseline['financial_statements_gbp']['closing_cash']),
        'GBP bank reserve evidence failed')

    scripts=work/'scripts/data_generation'
    names=['54_validate_fx_readiness.py','55_plan_fx_order_pricing.py','59_reprice_fx_invoice_lines.py']
    for n in names:
        p=scripts/n
        hashes[p]=age.sha(p)
    order_helper=module(scripts/names[1],'learning_order_pricing')
    invoice_helper=module(scripts/names[2],'learning_invoice_pricing')
    table=lambda n:list(age.rows(paths[n]))
    start,end=(date.fromisoformat(cfg[k]) for k in ('start_date','end_date'))
    rates,numeric,rate_coverage=audit_rates(age,table('exchange_rates'),start,end)
    print('Historical spot-rate coverage:',json.dumps(rate_coverage),flush=True)

    # Verify the monetary baseline is GBP, not a previously converted dataset.
    monetary=('sales_orders','purchase_orders','customer_invoices','supplier_invoices',
        'customer_payments','supplier_payments','customer_credit_notes','supplier_credit_notes',
        'customer_refunds','supplier_refunds','bank_accounts','bank_transactions')
    currency_counts={}
    for n in monetary:
        observed=Counter()
        for r in age.rows(paths[n]):
            observed[r['currency_code']]+=1
            if 'exchange_rate_to_gbp' in r:
                req(D(r['exchange_rate_to_gbp'])==1,'Unexpected baseline rate: '+n)
        req(set(observed)=={'GBP'} and sum(observed.values())==counts[n],
            'Baseline monetary currency/count mismatch: '+n)
        currency_counts[n]=dict(observed)

    out=Path(tempfile.mkdtemp(prefix='fx_learning_pricing_',dir=calibration))
    print('Candidate workspace:',out,flush=True)
    files={}
    order_results={}
    invoice_results={}
    for kind,side in [('sales','customer'),('purchase','supplier')]:
        orders,items=table(kind+'_orders'),table(kind+'_order_items')
        original={r[kind+'_order_id']:r for r in orders}
        count=int(q(D(len(orders))*D(target)/100,'1'))
        req(len(original)==len(orders)==counts[kind+'_orders']
            and len(items)==counts[kind+'_order_items'],'Order coverage mismatch')
        print('Pricing',kind,count,'foreign orders...',flush=True)
        order_heads,order_lines=order_helper.plan(orders,items,kind,count,rates,cfg['seed'])
        validate_plan(age,order_heads,order_lines,original,kind,True,rates)
        foreign_share=D(len(order_heads))*100/len(orders)
        req(len(order_heads)==count and lower<=foreign_share<=upper,'FX coverage mismatch')
        mix=Counter(r['currency_code'] for r in order_heads)
        req(set(mix)==set(CURRENCIES) and abs(mix['EUR']-mix['USD'])<=1,'Currency assignment drift')
        order_results[kind]=dict(orders=len(orders),foreign_orders=len(order_heads),
            foreign_items=len(order_lines),foreign_share_pct=q(foreign_share,'0.0001'),
            currency_counts=dict(mix),maximum_line_net_roundtrip_difference_gbp=max(
            abs(D(r['net_roundtrip_difference_gbp'])) for r in order_lines))

        invoices,invoice_items=table(side+'_invoices'),table(side+'_invoice_items')
        original_invoices={r[side+'_invoice_id']:r for r in invoices}
        selected_orders={r[kind+'_order_id']:r['currency_code'] for r in order_heads}
        selected_invoices={r[side+'_invoice_id']:selected_orders[r[kind+'_order_id']]
                           for r in invoices if r[kind+'_order_id'] in selected_orders}
        req(len(original_invoices)==len(invoices)==counts[side+'_invoices']
            and len(invoice_items)==counts[side+'_invoice_items'],'Invoice coverage mismatch')
        invoice_heads,invoice_lines=invoice_helper.reprice(side,order_heads,order_lines,
                                                          invoices,invoice_items,numeric)
        validate_plan(age,invoice_heads,invoice_lines,original_invoices,side,False,rates)
        req({r[side+'_invoice_id']:r['currency_code'] for r in invoice_heads}==selected_invoices,
            'Invoice/order currency assignment mismatch')
        expected_lines=sum(r[side+'_invoice_id'] in selected_invoices for r in invoice_items)
        req(len(invoice_lines)==expected_lines,'Invoice line count mismatch')
        before_net=sum((D(original_invoices[k]['subtotal_amount'])-D(original_invoices[k]['discount_amount'])
                        +D(original_invoices[k]['shipping_amount']) for k in selected_invoices),ZERO)
        after_net=sum((D(r['net_gbp_balancing']) for r in invoice_heads),ZERO)
        invoice_results[side]=dict(invoices=len(invoices),foreign_invoices=len(invoice_heads),
            foreign_items=len(invoice_lines),currency_counts=dict(Counter(r['currency_code'] for r in invoice_heads)),
            original_net_gbp=before_net,repriced_net_gbp=after_net,net_change_gbp=after_net-before_net,
            total_recognised_gbp=sum((D(r['total_gbp']) for r in invoice_heads),ZERO),
            tax_recognised_gbp=sum((D(r['tax_gbp']) for r in invoice_heads),ZERO))
        for name,rows in [(kind+'_order_plan.csv',order_heads),(kind+'_item_plan.csv',order_lines),
                          (side+'_invoice_plan.csv',invoice_heads),(side+'_invoice_item_plan.csv',invoice_lines)]:
            p=out/name
            write_csv(p,rows)
            files[name]=age.sha(p)
        print(' ',kind,'priced:',len(order_heads),'orders;',len(invoice_heads),'invoices',flush=True)

    req(len(files)==8 and all(age.sha(p)==h for p,h in hashes.items()),'Plan coverage or baseline mutation')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),
        gbp_baseline_sha256=hashes[baseline_path],canonical_manifest_sha256=hashes[manifest_path],
        configuration_sha256=hashes[config_path],plan_path=str(out.relative_to(root)),
        source_tables_verified=53,source_total_rows=manifest['total_rows'],
        proposed_foreign_order_share_pct=target,foreign_order_target_range_pct=[lower,upper],
        rate_coverage=rate_coverage,baseline_currency_counts=currency_counts,
        order_results=order_results,invoice_results=invoice_results,sha256=files,
        baseline_unchanged=True,fx_pricing_plan_complete=True,fx_integration_complete=False,
        ageing_realism_approved=baseline['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope=('EUR/USD deterministic order assignment and exact line/header invoice repricing; '
               '12% default selected within the original 10–15% order target. Historical SPOT '
               'rates only, latest available on or before event date, max age four days. '
               'No settlement, credit/refund, inventory, banking or GL conversion applied.'))
    # Save identical evidence beside the plans and in the root reports directory.
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7a_learning_fx_pricing_plan.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name)
        f.write(payload)
    try:
        os.replace(tmp,dest)
    finally:
        tmp.unlink(missing_ok=True)
    print(payload)
    print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--target-share',type=int,default=12)
    args=p.parse_args()
    run(args.root.resolve(),args.target_share)


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
