"""Prepare a fingerprinted learning sandbox; do not execute generators."""
import argparse, hashlib, json, shutil, tempfile, ast
from pathlib import Path

def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def require(ok,msg):
    if not ok: raise ValueError(msg)
def write(p,obj): p.write_text(json.dumps(obj,indent=2),encoding='utf-8')
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args()
    root=a.root.resolve(); reports=root/'reports'; scripts=root/'scripts/data_generation'; cfg=root/'config/learning.json'
    cp=reports/'phase09l6e_learning_configuration_contract.json'; ap=reports/'phase09l6c_learning_generator_portability.json'; dp=reports/'phase09l6d_learning_dimension_proposal.json'
    c,audit,proposal=map(load,(cp,ap,dp)); config=load(cfg)
    require(all(x['validation_pass'] and x['profile']=='learning' for x in (c,audit,proposal)),'Prior evidence failed')
    require(c['portability_sha256']==sha(ap) and c['proposal_sha256']==sha(dp) and c['learning_config_sha256']==sha(cfg),'Evidence changed')
    require(c['selected_sales_orders']==25000 and c['proposed_driver_targets']==proposal['proposed_targets'],'Driver mismatch')
    require(c['workspace_policy']['isolated_root_required'] and not c['workspace_policy']['execute_original_generators'],'Workspace policy mismatch')
    fixed=c['reference_targets']; drivers=c['proposed_driver_targets']; derived=c['derived_targets_pending']; require(len(set(fixed)|set(drivers)|set(derived))==53 and len(fixed)+len(drivers)+len(derived)==53 and set(config['targets'])==set(fixed)|set(drivers)|set(derived),'Target coverage mismatch')
    inventory={}
    for group in ('script_assessment','shared_module_assessment'):
        for name,entry in audit[group].items():
            f=(scripts/name).resolve(); require(f.is_relative_to(scripts.resolve()),'Unsafe source path'); require(sha(f)==entry['sha256'],'Source changed: '+name); inventory['scripts/data_generation/'+Path(name).as_posix()]=entry['sha256']
    require(len(inventory)==94,'Expected 85 scripts and nine modules')
    for name in ('data/data_dictionary/schema_contract.json','data/processed/retail_classified.csv','data/processed/exchange_rates.csv','data/processed/fx_calendar_lookup.csv'):
        inventory[name]=sha(root/name)
    schema=load(root/'data/data_dictionary/schema_contract.json'); require({t['table_name'] for t in schema['tables']}==set(config['targets']),'Schema target mismatch')
    # Legacy configuration requires integer targets for every table. Keep unresolved
    # targets as explicit placeholders in a NON-executable proposal, not learning.json.
    proposed=dict(config); proposed['targets']=dict(config['targets'])|fixed|drivers
    proposed['targets']['inventory_balances']=drivers['warehouses']*drivers['products']
    proposed['targets']['bank_reconciliations']=drivers['bank_accounts']*fixed['fiscal_periods']
    unresolved=sorted(set(derived)-{'inventory_balances','bank_reconciliations'})
    base=root/'data/calibration/learning'; base.mkdir(parents=True,exist_ok=True)
    workspace=Path(tempfile.mkdtemp(prefix='isolated_learning_',dir=base))
    try:
        for name,h in inventory.items():
            dest=workspace/name; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(root/name,dest); require(sha(dest)==h and sha(root/name)==h,'Copy mismatch: '+name)
            if dest.suffix=='.py': ast.parse(dest.read_text(encoding='utf-8-sig'),filename=str(dest))
        for folder in ('config','reports','data/generated/learning'): (workspace/folder).mkdir(parents=True,exist_ok=True)
        write(workspace/'config/learning.proposed.json',proposed)
        require(not (workspace/'config/learning.json').exists(),'Unexpected executable configuration')
        require(sha(cfg)==c['learning_config_sha256'] and sha(cp)==sha(reports/'phase09l6e_learning_configuration_contract.json'),'Original evidence changed')
        result={'validation_pass':True,'profile':'learning','configuration_contract_sha256':sha(cp),'workspace':str(workspace.relative_to(root)),'copied_scripts_and_modules':94,'copied_input_files':4,'copied_file_sha256':inventory,'proposal_sha256':sha(workspace/'config/learning.proposed.json'),'selected_sales_orders':25000,'provisional_inventory_positions':proposed['targets']['inventory_balances'],'provisional_bank_reconciliations':proposed['targets']['bank_reconciliations'],'unresolved_legacy_target_placeholders':unresolved,'executable_config_installed':False,'generators_executed':False,'learning_generation_ready':False,'database_loaded':False,'scope':'Verified isolated copies and non-executable configuration proposal only. Generator adaptation and runtime tests pending; no SQL.'}
        write(workspace/'workspace_manifest.json',result)
        out=reports/'phase09l6f_learning_workspace.json'; tmp=out.with_suffix('.tmp'); write(tmp,result); tmp.replace(out)
    except Exception:
        shutil.rmtree(workspace); raise
    print(json.dumps({k:v for k,v in result.items() if k!='copied_file_sha256'},indent=2)); print('Report:',out)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError,SyntaxError) as e: raise SystemExit('BLOCKED: '+str(e))
