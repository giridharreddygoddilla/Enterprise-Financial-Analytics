"""Run downstream financial stages on a copy of the validated operational workspace."""
import argparse, hashlib, json, os, shutil, subprocess, sys, importlib.util
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def require(ok,msg):
    if not ok: raise ValueError(msg)
def snapshot(p): return {x.relative_to(p).as_posix():digest(x) for x in p.rglob('*') if x.is_file()}
def save(p,r):
    t=p.with_suffix('.tmp'); t.write_text(json.dumps(r,indent=2),encoding='utf-8'); os.replace(t,p)
def main(root):
    reports=root/'reports'; lock=reports/'.generation_development.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    try:
        gate=load(reports/'phase09l2c2_development_operational_integration.json'); base=root/'data/generated/development'; cal=root/'data/calibration/development'; source=(root/gate['workspace']).resolve()
        require(source.parent==cal.resolve() and source.name.startswith('operational_workspace_'),'Invalid workspace')
        require(gate['validation_pass'] and gate['operational_integration_complete'] and gate==load(source/'reports/integration_report.json'),'Invalid integration gate')
        require(digest(base/'canonical_dataset_manifest.json')==gate['manifest_sha256'] and digest(cal/'density_calibration/manifest.json')==gate['plan_manifest_sha256'],'Stale integration')
        original=snapshot(base); operational=snapshot(source); scripts=root/'scripts/data_generation'
        spec=importlib.util.spec_from_file_location('runner',scripts/'34_run_generation_pipeline.py'); runner=importlib.util.module_from_spec(spec); spec.loader.exec_module(runner)
        stages=runner.STAGES[8:]; require(stages[0][0].startswith('16_') and stages[-1][0].startswith('33_'),'Unexpected stage sequence')
        work=cal/('financial_workspace_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')); shutil.copytree(source,work); shutil.copytree(scripts,work/'scripts/data_generation',ignore=shutil.ignore_patterns('__pycache__','*.pyc')); logs=work/'logs'; logs.mkdir()
        target=work/'data/generated/development'; r=dict(validation_pass=False,profile='development',workspace=str(work.relative_to(root)),stages=[],calibration_applied=False,database_loaded=False,financial_regeneration_complete=False)
        out=reports/'phase09l2c3_development_financial_regeneration.json'
        try:
            for name,template in stages:
                expected=work/'reports'/template.format(profile='development'); require(not expected.exists(),'Stale stage report '+name)
                log=logs/(name+'.log'); item=dict(script=name,status='RUNNING',log=str(log.relative_to(root))); r['stages'].append(item); save(out,r); print('Running '+name,flush=True)
                with log.open('wb') as stream: result=subprocess.run([sys.executable,str(work/'scripts/data_generation'/name),'--profile','development'],cwd=work,stdout=stream,stderr=subprocess.STDOUT)
                item['returncode']=result.returncode; item['status']='FAIL'; require(result.returncode==0,'Stage failed: '+str(log)); evidence=load(expected); require(evidence['validation_pass'] is True and evidence['profile']=='development','Invalid stage evidence'); item.update(status='PASS',report_sha256=digest(expected)); save(out,r)
            final=load(work/'reports'/stages[-1][1].format(profile='development')); manifest=target/'canonical_dataset_manifest.json'; require(final['manifest_sha256']==digest(manifest),'Final manifest mismatch')
            for t in load(manifest)['tables']: require(digest(work/t['path'])==t['sha256'],'Canonical checksum mismatch '+t['table'])
            require(load(target/'inventory/manifest.json')['inventory_reconciliation']==gate['inventory_reconciliation'],'Inventory changed')
            fs=final['financial_statements_gbp']; require(all(Decimal(fs[k])==0 for k in ('balance_sheet_difference','cash_flow_difference')) and Decimal(fs['closing_trial_balance_debit'])==Decimal(fs['closing_trial_balance_credit']),'Financial reconciliation failed')
            require(snapshot(base)==original and snapshot(source)==operational,'Original inputs changed')
            r.update(validation_pass=True,financial_regeneration_complete=True,active_inputs_unchanged=True,manifest_sha256=digest(manifest),table_count=final['table_count'],total_rows=final['total_rows'],financial_statements_gbp=fs,semantic_mapping_complete=False)
        except Exception as e:
            r['error']=str(e); raise
        finally:
            r['active_inputs_unchanged']=snapshot(base)==original and snapshot(source)==operational; save(out,r); save(work/'reports/financial_regeneration_report.json',r); print(json.dumps(r,indent=2))
    finally: lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.parse_args(); main(Path(__file__).resolve().parents[2])
