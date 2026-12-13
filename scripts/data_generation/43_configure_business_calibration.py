"""Preserve the validated development baseline and propose calibration targets.
No active generator or configuration is modified.
"""
import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def require(ok, message):
    if not ok:
        raise ValueError(message)

def inventory(root):
    result = {}
    for p in sorted(root.rglob('*')):
        require(not p.is_symlink(), f'Symlink not supported: {p}')
        if p.is_file():
            result[p.relative_to(root).as_posix()] = digest(p)
    return result

def main(root):
    reports = root / 'reports'
    lock = reports / '.generation_development.lock'
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(fd)
    try:
        base = root / 'data/generated/development'
        manifest = base / 'canonical_dataset_manifest.json'
        mh = digest(manifest)
        gate_path = reports / 'phase09k6_development_development_readiness.json'
        gate = json.loads(gate_path.read_text(encoding='utf-8'))
        require(gate['development_validation_gate_pass'] is True and gate['manifest_sha256'] == mh, 'Missing or stale readiness evidence')
        m = json.loads(manifest.read_text(encoding='utf-8'))
        require(m['profile'] == 'development' and m['validation_pass'] is True, 'Invalid manifest')
        for t in m['tables']:
            require(digest(root / t['path']) == t['sha256'], 'Canonical CSV mismatch: '+t['table'])
        schema = root / 'data/data_dictionary/schema_contract.json'
        require(digest(schema) == m['schema_sha256'], 'Schema mismatch')
        sources = [base, root/'config', root/'scripts/data_generation', schema, gate_path, reports/'phase09k5d_development_field_coverage.csv']
        for item in gate['evidence'].values():
            p = reports / item['file']
            require(digest(p) == item['sha256'], 'Evidence mismatch: '+str(p))
            sources.append(p)
        detail = json.loads((reports/'phase09k5d_development_semantic_mapping_validation.json').read_text(encoding='utf-8'))
        require(digest(reports/'phase09k5d_development_field_coverage.csv') == detail['field_coverage_sha256'], 'Field coverage mismatch')
        files = {}
        for p in sources:
            require(p.exists(), 'Missing source: '+str(p))
            if p.is_dir():
                for rel,h in inventory(p).items():
                    if '__pycache__' not in Path(rel).parts and not rel.endswith('.pyc'):
                        files[(p.relative_to(root)/rel).as_posix()] = h
            else:
                files[p.relative_to(root).as_posix()] = digest(p)
        archive = root/'data/generated_archive/development'/('calibration_baseline_'+mh)
        archive.parent.mkdir(parents=True,exist_ok=True)
        if archive.exists():
            saved = json.loads((archive/'baseline_index.json').read_text(encoding='utf-8'))
            # Existing snapshot is immutable; later script changes need not match it.
            require(saved['manifest_sha256']==mh and inventory(archive/'snapshot')==saved['files'], 'Existing archive integrity failure')
            require(all(saved['files'].get(k)==v for k,v in files.items() if k.startswith('data/generated/development/')), 'Active dataset differs from archived baseline')
        else:
            with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
                stage = Path(tmp)/'archive'; snap=stage/'snapshot'; snap.mkdir(parents=True)
                for rel,h in files.items():
                    dest=snap/rel; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(root/rel,dest)
                    require(digest(dest)==h, 'Copy verification failed: '+rel)
                require(all(digest(root/rel)==h for rel,h in files.items()), 'Source changed during archive')
                saved={'manifest_sha256':mh,'files':files}
                (stage/'baseline_index.json').write_text(json.dumps(saved,indent=2)+'\n',encoding='utf-8')
                stage.rename(archive)
        targets={'annual_inventory_turnover':[4,8],'closing_inventory_days':[45,90],'order_fulfilment_pct':[90,97],'annual_sales_growth_pct':[8,15],'gross_margin_pct':[30,45],'ebitda_margin_pct':[5,15],'foreign_currency_orders_pct':[10,15],'late_credit_payments_pct':[10,20],'negative_stock_positions':0,'financial_difference_gbp':'0.00'}
        proposal={'status':'PROPOSED_NOT_APPLIED','baseline_manifest_sha256':mh,'targets':targets,'implementation_order':['demand plan and replenishment','opening capital and sales behaviour','multi-currency accounting','regenerate and reconcile','learning profile'],'notes':'Targets are modelling goals, not observed benchmarks. Existing generators do not consume this file.'}
        plan=root/'config/business_calibration_proposal.json'
        def write(p,obj):
            tmp=p.with_suffix('.tmp'); tmp.write_text(json.dumps(obj,indent=2)+'\n',encoding='utf-8'); tmp.replace(p)
        if plan.exists():
            require(json.loads(plan.read_text(encoding='utf-8'))==proposal,'Existing proposal differs; preserve manual edits')
        else:
            write(plan,proposal)
        require(all(digest(root/rel)==h for rel,h in files.items()),'Active inputs changed')
        result={'validation_pass':True,'profile':'development','manifest_sha256':mh,'baseline_preserved':True,'archive_path':archive.relative_to(root).as_posix(),'archived_files':len(saved['files']),'proposal_path':plan.relative_to(root).as_posix(),'calibration_applied':False,'active_inputs_unchanged':True,'database_loaded':False,'semantic_mapping_complete':False,'realism_certified':False}
        write(reports/'phase09l1_development_business_calibration.json',result)
        print(json.dumps(result,indent=2))
    finally:
        lock.unlink(missing_ok=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['development'],default='development'); p.parse_args()
    main(Path(__file__).resolve().parents[2])
