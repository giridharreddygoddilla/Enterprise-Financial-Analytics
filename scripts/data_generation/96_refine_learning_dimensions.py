"""Produce an evidence-bound learning dimension proposal, not an executable configuration."""
import argparse, json, hashlib
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args(); root=a.root.resolve(); r=root/'reports'
    pp=r/'phase09l6b_learning_business_calibration.json'; ap=r/'phase09l6c_learning_generator_portability.json'; cp=r/'phase09l5t_development_certification.json'; cfg=root/'config/learning.json'
    plan,audit,cert,config=map(load,(pp,ap,cp,cfg)); require(all(x['validation_pass'] for x in (plan,audit,cert)),'Prior evidence failed'); require(audit['calibration_sha256']==sha(pp) and plan['development_certificate_sha256']==sha(cp) and plan['learning_config_sha256']==sha(cfg),'Evidence changed'); require(audit['profile']==plan['profile']==config['profile']=='learning' and cert['development_rehearsal_certified'],'Profile or certification mismatch'); require(plan['selected_sales_orders']==audit['selected_sales_orders']==25000,'Unexpected scenario')
    d=root/'scripts/data_generation'
    for group in ('script_assessment','shared_module_assessment'):
        for name,entry in audit[group].items(): require(sha(d/name)==entry['sha256'],'Source changed: '+name)
    old=config['targets']; base=cert['core_row_counts']; require(set(old)==set(base) and len(old)==53,'Table coverage mismatch')
    proposal={'branches':4,'departments':12,'employees':48,'warehouses':4,'customers':1000,'suppliers':30,'products':250,'product_categories':10,'bank_accounts':12,'fixed_assets':60,'loans':4,'accounts':base['accounts'],'expense_categories':base['expense_categories'],'fixed_asset_categories':base['fixed_asset_categories'],'sales_orders':25000,'budget_versions':15}
    require(set(proposal)<=set(old),'Unknown dimension'); require(3*proposal['branches']<=proposal['departments']<=proposal['employees'] and proposal['warehouses']>=proposal['branches'],'Organisation density invalid')
    def density(t,orders): return {'orders_per_customer':round(orders/t['customers'],2),'orders_per_product':round(orders/t['products'],2),'orders_per_branch':round(orders/t['branches'],2),'orders_per_warehouse_product_pair':round(orders/(t['warehouses']*t['products']),2),'employees_per_department':round(t['employees']/t['departments'],2)}
    result={'validation_pass':True,'profile':'learning','portability_sha256':sha(ap),'calibration_sha256':sha(pp),'learning_config_sha256':sha(cfg),'selected_sales_orders':25000,'proposed_targets':proposal,'dimension_comparison':{k:{'development':base[k],'original_learning':old[k],'proposed':v} for k,v in proposal.items()},'density':{'development':density(base,base['sales_orders']),'original_dimensions_at_selected_volume':density(old,25000),'proposed':density(proposal,25000)},'derived_planning_counts':{'inventory_balances_if_full_assortment':proposal['products']*proposal['warehouses'],'bank_reconciliations_if_all_accounts_active_all_months':proposal['bank_accounts']*old['fiscal_periods']},'review_required':['Verify bank account generator supports proposed branch and currency topology','Simulate demand and replenishment; density ratios do not prove fulfilment','Review opening capital, staffing costs and fixed asset funding','Derive budget grain and loan schedules from actual business rules','Adapt profile-specific generators and validate isolated workspace execution'],'learning_generation_ready':False,'database_loaded':False,'scope':'Dimension proposal only; no config edits, generator execution or SQL. Density ratios are arithmetic proxies, not realised activity.'}
    out=r/'phase09l6d_learning_dimension_proposal.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out); print(json.dumps(result,indent=2)); print('Report:',out)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError) as e: raise SystemExit('BLOCKED: '+str(e))
