"""Run only master-data generators 08–11 in a fresh isolated test copy."""
import argparse, csv, hashlib, json, shutil, subprocess, sys, tempfile
from pathlib import Path

def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args()
    root=a.root.resolve(); reports=root/'reports'; prior=reports/'phase09l6f_learning_workspace.json'; m=load(prior)
    base=(root/'data/calibration/learning').resolve(); src=(root/m['workspace']).resolve()
    require(src.parent==base and src.name.startswith('isolated_learning_'),'Unsafe workspace')
    require(m['validation_pass'] and m['profile']=='learning' and load(src/'workspace_manifest.json')==m,'Workspace evidence mismatch')
    cp=reports/'phase09l6e_learning_configuration_contract.json'; require(sha(cp)==m['configuration_contract_sha256'],'Contract changed'); c=load(cp)
    proposal=src/'config/learning.proposed.json'; require(sha(proposal)==m['proposal_sha256'],'Proposal changed'); cfg=load(proposal)
    expected=c['reference_targets']|c['proposed_driver_targets']; require(all(cfg['targets'][k]==v for k,v in expected.items()),'Target mismatch')
    inventory=m['copied_file_sha256']; require(len(inventory)==98,'Inventory mismatch')
    for name,h in inventory.items():
        for parent in (src,root):
            f=(parent/name).resolve(); require(f.is_relative_to(parent) and sha(f)==h,'Input changed: '+name)
    stages={8:('reference',['currencies','exchange_rates','tax_rates','fiscal_periods','payment_methods']),9:('organisation',['branches','departments','employees','warehouses']),10:('commercial',['customers','suppliers','products','product_categories']),11:('accounting_foundation',['accounts'])}
    # Only these 14 tables are authorized in this runtime test. Other targets
    # remain legacy integer placeholders; do not run transactional stages.
    work=Path(tempfile.mkdtemp(prefix='master_test_',dir=base)); print('Test workspace:',work,flush=True)
    for name,h in inventory.items():
        dest=work/name; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(src/name,dest); require(sha(dest)==h,'Copy mismatch')
    (work/'config').mkdir(); (work/'reports').mkdir(); (work/'data/generated/learning').mkdir(parents=True)
    (work/'config/learning.json').write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    counts={}; evidence={}; output_hashes={}
    for n,(folder,tables) in stages.items():
        candidates=list((work/'scripts/data_generation').glob(f'{n:02d}_*.py')); require(len(candidates)==1,'Ambiguous stage '+str(n))
        print('Running stage',n,flush=True)
        run=subprocess.run([sys.executable,str(candidates[0]),'--profile','learning'],cwd=work,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=900)
        (work/'reports'/f'stage_{n:02d}.log').write_text(run.stdout+'\n'+run.stderr,encoding='utf-8')
        require(run.returncode==0,f'Stage {n} failed: {run.stderr[-4000:]}')
        out=work/'data/generated/learning'/folder; mf=out/'manifest.json'; r=load(mf)
        require(r['validation_pass'] and r['profile']=='learning' and set(r['rows'])==set(tables) and set(r['sha256'])==set(tables),'Invalid manifest '+folder)
        for t in tables:
            f=out/f'{t}.csv'; h=sha(f); require(h==r['sha256'][t],'Output hash mismatch '+t)
            with f.open(encoding='utf-8',newline='') as stream: count=sum(1 for _ in csv.DictReader(stream))
            require(count==r['rows'][t]==expected[t],'Count mismatch '+t); counts[t]=count; output_hashes[t]=h
        evidence[str(n)]=sha(mf)
    for name,h in inventory.items():
        require(sha(root/name)==sha(src/name)==sha(work/name)==h,'Input changed: '+name)
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=m['workspace'],workspace_report_sha256=sha(prior),configuration_sha256=sha(work/'config/learning.json'),stages_passed=list(stages),table_count=len(counts),total_rows=sum(counts.values()),rows=counts,manifest_sha256=evidence,output_sha256=output_hashes,learning_generation_ready=False,database_loaded=False,scope='Master-data runtime test only; unchanged generators 08–11, isolated executable config, no SQL. Transactional placeholders not authorized for execution.')
    out=reports/'phase09l6g_learning_master_runtime.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out); print(json.dumps(result,indent=2)); print('Report:',out)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as e: raise SystemExit('BLOCKED: '+str(e))
