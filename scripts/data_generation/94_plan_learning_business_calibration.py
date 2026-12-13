"""Plan learning volumes from certified development evidence; no generation or database writes."""
import argparse, hashlib, json
from pathlib import Path
from decimal import Decimal

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); p.add_argument('--sales-orders',type=int,default=25000); a=p.parse_args(); root=a.root.resolve(); reports=root/'reports'
    audit=reports/'phase09l6a_learning_pipeline_audit.json'; cert=reports/'phase09l5t_development_certification.json'; cfg=root/'config/learning.json'
    x,c,l=load(audit),load(cert),load(cfg)
    require(x['validation_pass'] and x['profile']=='learning' and x['development_certificate_sha256']==sha(cert),'Invalid audit evidence')
    require(c['development_rehearsal_certified'] and c['validation_pass'],'Invalid development certificate')
    counts=c['core_row_counts']; targets=l['targets']; require(set(counts)==set(targets) and len(counts)==53 and sum(counts.values())==c['loaded_rows'],'Table coverage mismatch')
    require(x['learning_targets']==targets,'Learning configuration changed since audit')
    require(5000<=a.sales_orders<=50000,'Sales orders must be between 5000 and 50000')
    ratio=Decimal(a.sales_orders)/counts['sales_orders']
    fixed={'currencies','tax_rates','fiscal_periods','payment_methods','exchange_rates'}
    masters={'branches','departments','employees','suppliers','product_categories','warehouses','accounts','expense_categories','bank_accounts','fixed_asset_categories','customers','products','fixed_assets','loans','budget_versions','budgets','inventory_balances','loan_repayment_schedules','bank_reconciliations'}
    rows={}
    for t in sorted(counts):
        mode='reference_constant' if t in fixed else 'dimension_or_schedule_review' if t in masters else 'event_ratio_estimate'
        estimate=counts[t] if t in fixed else targets[t] if t in masters else int((counts[t]*ratio).quantize(Decimal('1')))
        rows[t]={'development_actual':counts[t],'original_learning_target':targets[t],'planning_estimate':estimate,'basis':mode}
    total=sum(v['planning_estimate'] for v in rows.values())
    result={'validation_pass':True,'profile':'learning','audit_sha256':sha(audit),'development_certificate_sha256':sha(cert),'learning_config_sha256':sha(cfg),'sales_order_scenarios':[{'sales_orders':n,'event_scale':str(Decimal(n)/counts['sales_orders']),'estimated_rows':sum(v['planning_estimate'] if v['basis']!='event_ratio_estimate' else int((Decimal(counts[t])*n/counts['sales_orders']).quantize(Decimal('1'))) for t,v in rows.items())} for n in (15000,25000,50000)],'selected_sales_orders':a.sales_orders,'estimated_total_rows':total,'within_proposed_range':1000000<=total<=3000000,'table_plan':rows,'calibration_targets':{'inventory_turnover':[4,8],'inventory_days':[45,90],'fulfilment_pct':[90,97],'gross_margin_pct':[30,45],'ebitda_margin_pct':[5,15],'foreign_order_pct':[10,15],'late_credit_payment_pct':[10,20],'negative_stock_positions':0,'trial_balance_difference_gbp':'0.00'},'review_required':['Dimension density and warehouse assortment','Procurement demand and replenishment simulation','Opening capital and cash funding','Budget grain and version coverage','FX and derived event volumes','Profile portability and deterministic regeneration'],'learning_generation_ready':False,'database_loaded':False,'scope':'Planning estimates only; no configuration changes, simulation, generation or SQL. Dimension targets are provisional; event ratios are not quotas.'}
    out=reports/'phase09l6b_learning_business_calibration.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out); print(json.dumps({k:v for k,v in result.items() if k!='table_plan'},indent=2)); print('Report:',out)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError) as e: raise SystemExit('BLOCKED: '+str(e))
