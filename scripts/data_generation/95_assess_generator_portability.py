"""Inventory generator dependencies and profile-sensitive code without executing it."""
import argparse, ast, hashlib, json, re
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def inspect(p):
    src=p.read_text(encoding='utf-8-sig'); tree=ast.parse(src,filename=str(p)); lines=src.splitlines()
    findings=[]; imports=set(); reports=set(); stages=set()
    for n in ast.walk(tree):
        if isinstance(n,ast.Import): imports.update(a.name for a in n.names)
        if isinstance(n,ast.ImportFrom): imports.add('.'*n.level+(n.module or ''))
        if isinstance(n,ast.Constant) and isinstance(n.value,str):
            s=n.value
            reports.update(re.findall(r'phase09[\w{}.-]+\.json',s))
            stages.update(re.findall(r'\b\d{2}_[a-zA-Z0-9_]+\.py\b',s))
            tags=[]
            if 'development' in s.lower(): tags.append('development_literal')
            if re.search(r'finance_analytics|rehearsal_dev',s,re.I): tags.append('database_literal')
            if re.search(r'calibration|canonical_dataset_manifest|data/generated',s,re.I): tags.append('workspace_literal')
            if tags: findings.append({'line':n.lineno,'tags':tags,'excerpt':lines[n.lineno-1][:300]})
        if isinstance(n,ast.Call):
            name=ast.unparse(n.func)
            if name.endswith('add_argument') and n.args and isinstance(n.args[0],ast.Constant) and n.args[0].value=='--profile':
                findings.append({'line':n.lineno,'tags':['profile_argument'],'excerpt':ast.unparse(n)[:500]})
            if name in ('subprocess.run','subprocess.Popen','shutil.copytree','shutil.rmtree','os.replace'):
                findings.append({'line':n.lineno,'tags':['execution_or_workspace_operation'],'excerpt':lines[n.lineno-1][:300]})
    return {'sha256':sha(p),'imports':sorted(imports),'report_literals':sorted(reports),'script_literals':sorted(stages),'review_locations':sorted(findings,key=lambda x:x['line'])}

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args(); root=a.root.resolve(); r=root/'reports'; d=root/'scripts/data_generation'
    ap=r/'phase09l6a_learning_pipeline_audit.json'; bp=r/'phase09l6b_learning_business_calibration.json'; cp=r/'phase09l5t_development_certification.json'; cfg=root/'config/learning.json'
    audit,plan,cert=map(load,(ap,bp,cp)); require(all(x['validation_pass'] for x in (audit,plan,cert)),'Prior evidence failed'); require(plan['audit_sha256']==sha(ap) and plan['development_certificate_sha256']==sha(cp) and plan['learning_config_sha256']==sha(cfg),'Evidence changed'); require(plan['selected_sales_orders']==25000,'Selected scenario changed; review plan first')
    inventory=audit['script_inventory']; require(len(inventory)==85 and {x['stage'] for x in inventory}==set(range(8,93)),'Incomplete inventory')
    groups=[(8,33,'base_generation'),(34,42,'base_orchestration_validation'),(43,53,'operational_calibration'),(54,73,'fx_integration'),(74,84,'canonical_validation_contract'),(85,92,'database_rehearsal_certification')]
    result={}; names={x['file']:x['stage'] for x in inventory}
    for x in inventory:
        f=d/x['file']; require(sha(f)==x['sha256'],'Script changed since audit: '+f.name); v=inspect(f); v['stage']=x['stage']; v['group']=next(g for lo,hi,g in groups if lo<=x['stage']<=hi); v['literal_stage_references']=sorted({names[n] for n in v['script_literals'] if n in names and names[n]!=x['stage']}); result[f.name]=v
    helpers={str(f.relative_to(d)):inspect(f) for f in sorted((d/'generators').rglob('*.py'))}; require(bool(helpers),'Shared generator modules missing')
    out={'validation_pass':True,'profile':'learning','calibration_sha256':sha(bp),'selected_sales_orders':25000,'estimated_total_rows':plan['estimated_total_rows'],'scripts_inspected':len(result),'shared_modules_inspected':len(helpers),'groups':{g:sum(v['group']==g for v in result.values()) for _,_,g in groups},'script_assessment':result,'shared_module_assessment':helpers,'recommended_first_review':[8,9,10,11,12,13,14,15,34,44,45,47,49,53,54,73],'learning_generation_ready':False,'database_loaded':False,'scope':'Static literal dependency and operation inventory; dynamic paths and actual execution dependencies require manual review. No generators executed or configurations modified.'}
    dest=r/'phase09l6c_learning_generator_portability.json'; tmp=dest.with_suffix('.tmp'); tmp.write_text(json.dumps(out,indent=2),encoding='utf-8'); tmp.replace(dest); print(json.dumps({k:v for k,v in out.items() if k not in ('script_assessment','shared_module_assessment')},indent=2)); print('Report:',dest)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError,SyntaxError) as e: raise SystemExit('BLOCKED: '+str(e))
