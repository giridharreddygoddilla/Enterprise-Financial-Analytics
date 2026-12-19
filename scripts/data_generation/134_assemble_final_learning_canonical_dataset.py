"""Stage 133: assemble approved learning CSVs; never load a database."""
import argparse,csv,hashlib,json,os,shutil,tempfile
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def save(p,d): p.write_text(json.dumps(d,indent=2),encoding='utf-8')
def main(root):
    reports=root/'reports'; cal=(root/'data/calibration/learning').resolve()
    lock=reports/'.generation_learning.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    out=None; published=False
    try:
        ap=reports/'phase09l8c_learning_business_approval.json'; a=load(ap); ah=sha(ap)
        rp=reports/'phase09l8e_learning_corrected_business_readiness_review.json'; review=load(rp)
        result_path=reports/'phase09l9a_learning_final_canonical_dataset.json'
        require(not result_path.exists(),'Assembly report already exists')
        require(a['profile']=='learning' and all(a[k] is True for k in ('validation_pass','business_approval_complete','ageing_realism_approved','capital_calibrated','budget_approved','canonical_assembly_ready','fx_integration_complete','interim_revaluation_complete')) and not a['database_loaded'] and a['budget_status']=='DRAFT','Approval gate')
        require(sha(rp)==a['business_review_sha256']=='71f6788be0937537df6426c3b999211378b79e75c5fb9d52b4d838fb1d129cae','Corrected review mismatch')
        require(a['source_fingerprints']==review['source_fingerprints'],'Fingerprint inventory mismatch')
        hashes={ap:ah,rp:sha(rp)}
        def verify(p,d):
            p=p.resolve(); require(p.is_relative_to(root) and p.is_file() and sha(p)==d,'Source drift: '+str(p)); require(p not in hashes or hashes[p]==d,'Hash conflict'); hashes[p]=d; return p
        for n,d in a['source_fingerprints'].items(): verify(root/n,d)
        w=(root/a['workspace']).resolve(); require(w.parent==cal,'Baseline workspace')
        mp=verify(w/'data/generated/learning/canonical_dataset_manifest.json',a['canonical_manifest_sha256']); base=load(mp)
        sp=verify(w/'data/data_dictionary/schema_contract.json',base['schema_sha256']); verify(root/'data/data_dictionary/schema_contract.json',base['schema_sha256'])
        schema={t['table_name']:t for t in load(sp)['tables']}; tables={t['table']:t for t in base['tables']}
        require(len(base['tables'])==len(tables)==len(schema)==53 and tables.keys()==schema.keys() and base['validation_pass'],'Table coverage')
        sources={}; counts={}; lineage={}; replaced=set(); evidence=[]; upstream={}
        for n,t in tables.items():
            p=verify(w/t['path'],t['sha256']); require(p.is_relative_to(w),'Baseline path'); sources[n]=p; counts[n]=t['rows']; lineage[n]='approved_baseline'
        def gate(filename,key,selection,aux=True):
            p=reports/filename; require(p.resolve() in hashes,'Unapproved report '+filename); g=load(p); d=(root/a[key]).resolve()
            require(d.parent==cal and d==(root/g['plan_path']).resolve() and g['validation_pass'] and g['canonical_manifest_sha256']==a['canonical_manifest_sha256'] and g['profile']=='learning' and not g['database_loaded'],'Gate '+filename)
            verify(d/'manifest.json',hashes[p.resolve()]); require(load(d/'manifest.json')==g,'Manifest mismatch'); upstream[key]=hashes[p.resolve()]
            for name,digest in g['sha256'].items():
                f=verify(d/name,digest); require(f.parent==d,'Unsafe evidence path')
                n=f.stem
                if n in selection:
                    require(n in tables and n not in replaced,'Replacement conflict '+n); sources[n]=f; counts[n]=g['row_counts'][n]; lineage[n]=key; replaced.add(n)
                elif aux and n not in tables: evidence.append((key,f,digest))
            require(set(selection)<=replaced,'Missing replacement')
            return g
        commercial=gate('phase09l7c_learning_fx_commercial_subledger_integration.json','commercial_workspace',set(load(reports/'phase09l7c_learning_fx_commercial_subledger_integration.json')['row_counts']))
        gate('phase09l7d_learning_fx_bank_integration.json','bank_workspace',{'bank_transactions'})
        gate('phase09l7e_learning_fx_inventory_procurement.json','inventory_workspace',{'inventory_movements','inventory_balances'})
        gate('phase09l7h_learning_fx_bank_reconciliation.json','reconciliation_workspace',{'bank_reconciliations','bank_reconciliation_items'})
        gate('phase09l7k_learning_monthly_fx_journal_integration.json','monthly_gl_workspace',{'journal_entries','journal_entry_lines'})
        final=gate('phase09l7l_learning_final_fx_financial_validation.json','final_financials_workspace',set())
        budget=gate('phase09l8d_learning_depreciation_budget_correction.json','budget_workspace',{'budgets','budget_versions'})
        require(len(replaced)==31 and sum(counts.values())==1979306,'Approved coverage/count mismatch')
        require(final['journal_count']==counts['journal_entries'] and final['journal_line_count']==counts['journal_entry_lines'] and budget['budget_row_count']==counts['budgets'],'Final count mismatch')
        rd=(root/a['review_workspace']).resolve(); require(rd.parent==cal and rd==(root/review['plan_path']).resolve(),'Review workspace'); verify(rd/'manifest.json',sha(rp))
        for n,h in review['sha256'].items(): evidence.append(('review_workspace',verify(rd/n,h),h))
        out=Path(tempfile.mkdtemp(prefix='learning_final_canonical_',dir=cal)); dest=out/'data/generated/learning'; dest.mkdir(parents=True); aux=out/'evidence'; aux.mkdir(); entries=[]
        for n,t in sorted(tables.items()):
            f=sources[n]; target=dest/(n+'.csv'); shutil.copyfile(f,target); digest=sha(target); require(digest==hashes[f],'Copy drift '+n)
            with target.open(encoding='utf-8-sig',newline='') as stream:
                reader=csv.reader(stream,strict=True); header=next(reader); expected=t['columns']
                insertable={c['name'] for c in schema[n]['columns'] if c['insertable']}
                missing=set(expected)-set(header); extras=set(header)-set(expected)
                required={c['name'] for c in schema[n]['columns'] if c['insertable'] and not c['nullable'] and c['default_expression'] is None and not c['identity']}
                invalid=set(header)-insertable
                require(len(header)==len(set(header)) and not missing and not invalid and not (required-set(header)) and (n in replaced or header==expected),f'Header drift {n}: missing={sorted(missing)}, invalid={sorted(invalid)}, required_missing={sorted(required-set(header))}, extras={sorted(extras)}')
                if header!=expected: print(f'Schema-compatible header change: {n}; extras={sorted(extras)}',flush=True)
                count=0
                for row in reader:
                    count+=1; require(len(row)==len(header),'CSV width '+n)
                    if n=='budget_versions': require(row[header.index('budget_status') if 'budget_status' in header else header.index('version_status')]=='DRAFT','Budget status')
            require(count==counts[n],'Row count '+n)
            entries.append(dict(t,path=target.relative_to(out).as_posix(),source_folder=lineage[n],source_path=f.relative_to(root).as_posix(),rows=count,bytes=target.stat().st_size,sha256=digest,columns=header))
        auxiliary=[]
        for key,f,digest in evidence:
            target=aux/(key+'_'+f.name); shutil.copyfile(f,target); require(sha(target)==digest,'Evidence copy drift'); auxiliary.append(dict(path=target.relative_to(out).as_posix(),sha256=digest,source_path=f.relative_to(root).as_posix()))
        require(all(sha(p)==d for p,d in hashes.items()),'Source changed during assembly')
        manifest=dict(base,tables=entries,total_rows=sum(counts.values()),upstream_manifest_sha256=upstream,baseline_manifest_sha256=a['canonical_manifest_sha256'],financial_validation_sha256=a['final_fx_financial_validation_sha256'],business_approval_sha256=ah,business_review_sha256=a['business_review_sha256'],superseded_files=[dict(tables[n],path_scope='baseline_workspace') for n in sorted(replaced)],auxiliary_hashed_csvs=[x['path'] for x in auxiliary],auxiliary_evidence=auxiliary,load_order_is_executable=False,semantic_mapping_complete=False,load_ready=False,database_loaded=False,fx_integration_complete=True,learning_generation_ready=False,scope='Approved canonical CSV assembly only; independent integrity and SQL validation pending.')
        path=dest/'canonical_dataset_manifest.json'; save(path,manifest)
        result=dict(validation_pass=True,profile='learning',workspace=a['workspace'],plan_path=str(out.relative_to(root)),canonical_manifest_path=str(path.relative_to(root)),canonical_manifest_sha256=sha(path),business_approval_sha256=ah,table_count=53,total_rows=sum(counts.values()),replaced_tables=sorted(replaced),unchanged_tables=22,source_fingerprints_verified=len(hashes),auxiliary_evidence_count=len(auxiliary),baseline_unchanged=True,budget_status='DRAFT',canonical_assembly_complete=True,fx_integration_complete=True,learning_generation_ready=False,database_loaded=False,load_ready=False,scope=manifest['scope'])
        save(out/'manifest.json',result); tmp=result_path.with_suffix('.tmp'); save(tmp,result); tmp.replace(result_path); published=True; print(json.dumps(result,indent=2))
    finally:
        if out is not None and not published: shutil.rmtree(out,ignore_errors=True)
        lock.unlink(missing_ok=True)
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['learning'],default='learning'); p.parse_args()
    print('Stage 133 revision 4 - schema-aware header validation', flush=True)
    try: main(Path(__file__).resolve().parents[2])
    except Exception as e: raise SystemExit('BLOCKED: '+str(e))
