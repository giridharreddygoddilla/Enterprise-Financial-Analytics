"""Build a non-executable learning configuration contract and adaptation inventory."""
import argparse, hashlib, json, ast
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args()
    root=a.root.resolve(); r=root/'reports'; d=root/'scripts/data_generation'; cfg=root/'config/learning.json'
    paths=[r/('phase09l6'+s+'.json') for s in ('b_learning_business_calibration','c_learning_generator_portability','d_learning_dimension_proposal')]
    plan,audit,proposal=map(load,paths); config=load(cfg)
    require(all(x['validation_pass'] and x['profile']=='learning' for x in (plan,audit,proposal)),'Prior evidence failed')
    require(proposal['portability_sha256']==sha(paths[1]) and proposal['calibration_sha256']==audit['calibration_sha256']==sha(paths[0]),'Evidence chain changed')
    require(proposal['learning_config_sha256']==plan['learning_config_sha256']==sha(cfg),'Configuration changed')
    require(config['profile']=='learning' and proposal['selected_sales_orders']==plan['selected_sales_orders']==25000,'Scenario mismatch')
    for group in ('script_assessment','shared_module_assessment'):
        for name,entry in audit[group].items(): require(sha(d/name)==entry['sha256'],'Source changed: '+name)
    targets=config['targets']; proposed=proposal['proposed_targets']; require(len(targets)==53 and set(proposed)<=set(targets),'Target coverage mismatch')
    fixed={'currencies','tax_rates','fiscal_periods','payment_methods','exchange_rates'}
    require(not fixed.intersection(proposed),'Reference target overlap')
    require(all(type(v) is int and v>0 for v in proposed.values()),'Invalid proposed target')
    derived=set(targets)-fixed-set(proposed)
    priority=set(audit['recommended_first_review']); reviews=[]
    for name,entry in sorted(audit['script_assessment'].items(),key=lambda x:x[1]['stage']):
        if entry['stage'] not in priority: continue
        tree=ast.parse((d/name).read_text(encoding='utf-8-sig')); keys=set(); profiles=[]
        for n in ast.walk(tree):
            if isinstance(n,ast.Subscript) and isinstance(n.slice,ast.Constant) and isinstance(n.slice.value,str) and n.slice.value in targets: keys.add(n.slice.value)
            if isinstance(n,ast.Call) and n.args and isinstance(n.args[0],ast.Constant) and n.args[0].value=='--profile': profiles.append(ast.unparse(n))
        reviews.append({'stage':entry['stage'],'file':name,'literal_target_keys':sorted(keys),'profile_arguments':profiles,'review_locations':entry['review_locations'],'status':'REVIEW_REQUIRED'})
    require({x['stage'] for x in reviews}==priority,'Priority inventory incomplete')
    contract={'validation_pass':True,'profile':'learning','proposal_sha256':sha(paths[2]),'portability_sha256':sha(paths[1]),'learning_config_sha256':sha(cfg),'selected_sales_orders':25000,'table_count':53,'reference_targets':{k:targets[k] for k in sorted(fixed)},'proposed_driver_targets':proposed,'derived_targets_pending':{k:{'original_planning_target':targets[k],'status':'DERIVE_FROM_EVENTS'} for k in sorted(derived)},'business_assumptions':config['assumptions'],'seed':config['seed'],'start_date':config['start_date'],'end_date':config['end_date'],'base_currency':config['base_currency'],'currencies':config['currencies'],'priority_reviews':reviews,'workspace_policy':{'isolated_root_required':True,'preserve_development':True,'execute_original_generators':False,'config_install_authorized':False},'learning_generation_ready':False,'database_loaded':False,'scope':'Non-executable contract; literal target references are candidates only. No generator adaptation, execution, config installation or database writes.'}
    out=r/'phase09l6e_learning_configuration_contract.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(contract,indent=2),encoding='utf-8'); tmp.replace(out)
    print(json.dumps({k:v for k,v in contract.items() if k!='priority_reviews'}|{'priority_scripts_reviewed':len(reviews),'derived_target_count':len(derived)},indent=2)); print('Report:',out)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError,SyntaxError) as e: raise SystemExit('BLOCKED: '+str(e))
