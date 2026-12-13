"""Run commercial generators 16–20 in an isolated certified learning workspace."""
import argparse,csv,json,hashlib,shutil,subprocess,sys,tempfile
from pathlib import Path

def require(ok,msg):
    if not ok: raise ValueError(msg)
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
FOLDERS=['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory','customer_invoices','customer_payments','supplier_invoices','supplier_payments','credit_notes_refunds']
def inspect(base,folders):
    deps={};counts={};files={};manifests={}
    for folder in folders:
        p=base/folder/'manifest.json';m=load(p);require(m['validation_pass'] and m['profile']=='learning','Invalid manifest '+folder)
        require('upstream_manifest_sha256' not in m or m['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ('reference','organisation'):
            if key+'_manifest_sha256' in m:require(m[key+'_manifest_sha256']==deps[key],'Dependency mismatch '+folder)
        deps[folder]=sha(p);files[p]=deps[folder];manifests[folder]=m
        require(set(m['rows'])==set(m['sha256']),'Manifest table mismatch '+folder)
        for name,h in m['sha256'].items():
            f=p.parent/(name+'.csv');require(sha(f)==h,'CSV checksum mismatch '+name)
            with f.open(encoding='utf-8',newline='') as stream:
                reader=csv.reader(stream);next(reader);n=sum(1 for _ in reader)
            require(n==m['rows'][name],'Row count mismatch '+name);counts[name]=n;files[f]=h
        for key,h in m.items():
            if key.endswith('_events_sha256'):
                f=p.parent/(key[:-7]+'.csv');require(sha(f)==h,'Event checksum mismatch '+key);files[f]=h
    return deps,counts,files,manifests

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--profile',choices=['learning'],default='learning');a=p.parse_args();root=a.root.resolve();reports=root/'reports'
    prior=reports/'phase09l6l_learning_operational_realism.json';op=reports/'phase09l6k_learning_operational_integration.json';g=load(prior);o=load(op)
    require(g['validation_pass'] and g['wac_business_metrics_certified'] and g['profile']=='learning' and all(g['target_checks'].values()),'Operational certification missing')
    require(o['validation_pass'] and o['operational_integration_complete'] and g['operational_report_sha256']==sha(op) and g['workspace']==o['workspace'],'Operational evidence mismatch')
    parent=(root/g['workspace']).resolve();require(parent.parent==(root/'data/calibration/learning').resolve() and parent.name.startswith('operational_learning_'),'Unsafe workspace')
    base=parent/'data/generated/learning';deps,counts,files,ms=inspect(base,FOLDERS[:8]);require(len(counts)==g['table_count'] and sum(counts.values())==g['total_rows'] and ms['inventory']['inventory_reconciliation']==o['inventory_reconciliation'],'Certified totals mismatch')
    files.update({prior:sha(prior),op:sha(op)})
    scripts=[]
    for i in range(16,21):
        matches=list((parent/'scripts/data_generation').glob(f'{i:02}_*.py'));require(len(matches)==1,'Missing or ambiguous generator '+str(i));scripts.append(matches[0]);files[matches[0]]=sha(matches[0])
    require(not any((base/f).exists() for f in FOLDERS[8:]),'Unexpected downstream output in parent')
    work=Path(tempfile.mkdtemp(prefix='commercial_learning_',dir=parent.parent));print('Workspace:',work,flush=True);shutil.copytree(parent,work,dirs_exist_ok=True);(work/'reports').mkdir(exist_ok=True)
    for f,h in files.items():
        if f.is_relative_to(parent):require(sha(work/f.relative_to(parent))==h,'Copy mismatch '+str(f))
    target=work/'data/generated/learning'
    for i,script in enumerate(scripts,16):
        log=work/'reports'/f'learning_stage_{i}.log';print('Running stage',i,flush=True)
        with log.open('w',encoding='utf-8') as stream:
            proc=subprocess.run([sys.executable,str(work/script.relative_to(parent)),'--profile','learning'],cwd=work,stdout=stream,stderr=subprocess.STDOUT,timeout=1800)
        require(proc.returncode==0,f'Stage {i} failed; see {log}')
        inspect(target,FOLDERS[:i-7])
    finaldeps,finalcounts,finalfiles,finalms=inspect(target,FOLDERS)
    require(len(finalcounts)==39 and all(finalcounts[k]==v for k,v in counts.items()),'Unexpected table coverage')
    require(all(sha(f)==h for f,h in files.items()),'Parent input changed')
    require(all(sha(work/f.relative_to(parent))==h for f,h in files.items() if f.is_relative_to(parent)),'Copied input changed')
    new={k:v for k,v in finalcounts.items() if k not in counts}
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=g['workspace'],operational_realism_sha256=sha(prior),stages_passed=list(range(16,21)),table_count=len(finalcounts),total_rows=sum(finalcounts.values()),new_rows=new,new_total_rows=sum(new.values()),manifest_sha256=finaldeps,invoice_reconciliation={s:finalms[s+'_invoices']['invoice_reconciliation'] for s in ('customer','supplier')},payment_reconciliation={s:finalms[s+'_payments']['payment_reconciliation'] for s in ('customer','supplier')},adjustment_reconciliation=finalms['credit_notes_refunds']['adjustment_reconciliation'],commercial_generation_complete=True,independent_subledger_replay_complete=False,capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='Unmodified generators 16–20; isolated GBP draft commercial generation and manifest verification. Independent allocation replay, funding and FX calibration pending; no SQL.')
    dest=reports/'phase09l6m_learning_commercial_subledgers.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as e:raise SystemExit('BLOCKED: '+str(e))
