"""Consolidate validated FX CSVs without modifying the baseline or loading SQL."""
import argparse,csv,json,os,shutil,tempfile,importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    out=None
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();m=w/'data/generated/development/canonical_dataset_manifest.json'
        h.require(w.parent==cal and cap['validation_pass'] and cap==h.load(w/'reports/capital_integration_report.json') and h.digest(m)==cap['manifest_sha256'],'Capital gate failed')
        base=h.load(m);hashes={m:h.digest(m)};schema=root/'data/data_dictionary/schema_contract.json';h.require(h.digest(schema)==base['schema_sha256'],'Schema drift');hashes[schema]=h.digest(schema)
        tables={t['table']:t for t in base['tables']};h.require(len(tables)==53 and len(base['tables'])==53,'Table coverage')
        sources={};lineage={};evidence={}
        for n,t in tables.items():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum '+n);hashes[f]=t['sha256'];sources[n]=f;lineage[n]='capital_baseline'
        def gate(stage):
            report=reports/('phase09l'+stage+'.json');g=h.load(report);p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch '+stage)
            hashes[report]=h.digest(report);hashes[p/'manifest.json']=h.digest(p/'manifest.json');evidence[stage]={'workspace':g['plan_path'],'report_sha256':hashes[report]}
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum '+n);hashes[f]=v
            return g,p
        stages=['4d4_development_fx_commercial_integration','4d5_development_fx_subledger_integration','4d6_development_fx_bank_integration','4d7_development_fx_inventory_integration','4d8_development_fx_procurement_reconciliation','4d9_development_fx_realised_bridge','4d10_development_fx_revaluation','4d11_development_fx_bank_carrying','4e_development_fx_general_ledger','4f_development_fx_bank_reconciliation','4g_development_fx_financial_statements']
        gates=[gate(s) for s in stages];c,s,b,i,p,real,val,carry,g,r,fin=[x[0] for x in gates]
        for actual,expected in [(s['commercial_workspace'],c['plan_path']),(b['subledger_workspace'],s['plan_path']),(i['commercial_workspace'],c['plan_path']),(i['bank_workspace'],b['plan_path']),(r['gl_workspace'],g['plan_path']),(r['bank_workspace'],b['plan_path']),(fin['reconciliation_workspace'],r['plan_path'])]:h.require(actual==expected,'Dependency mismatch')
        selections={0:[n[:-4] for n in c['sha256']],1:[n[:-4] for n in s['sha256']],2:['bank_transactions'],3:['inventory_movements','inventory_balances'],8:['journal_entries'],9:['journal_entry_lines','bank_reconciliations','bank_reconciliation_items']}
        replaced=set()
        for idx,names in selections.items():
            report,path=gates[idx]
            for n in names:
                h.require(n in tables and n not in replaced and n+'.csv' in report['sha256'],'Invalid replacement '+n);replaced.add(n);sources[n]=path/(n+'.csv');lineage[n]=stages[idx]
        out=Path(tempfile.mkdtemp(prefix='fx_canonical_workspace_',dir=cal));dest=out/'data/generated/development';dest.mkdir(parents=True);aux=out/'evidence';aux.mkdir();entries=[]
        for n,t in sorted(tables.items()):
            f=sources[n];target=dest/(n+'.csv');shutil.copyfile(f,target);h.require(h.digest(target)==hashes[f],'Copy mismatch '+n)
            with target.open(encoding='utf-8-sig',newline='') as stream:
                reader=csv.reader(stream,strict=True);fields=next(reader);h.require(len(fields)==len(set(fields)) and all(fields),'Invalid header '+n);count=0
                for row in reader:
                    count+=1;h.require(len(row)==len(fields),f'CSV width {n}:{count}')
            h.require(count>0,'Empty table '+n)
            if n not in replaced:h.require(count==t['rows'] and fields==t['columns'],'Unchanged metadata mismatch '+n)
            entries.append(dict(t,path=target.relative_to(out).as_posix(),source_folder=lineage[n],source_path=f.relative_to(root).as_posix(),rows=count,columns=fields,bytes=target.stat().st_size,sha256=h.digest(target)))
        counts={t['table']:t['rows'] for t in entries}
        for n,v in [('journal_entries',g['journal_count']),('journal_entry_lines',g['line_count']),('bank_transactions',b['bank_transactions']),('bank_reconciliations',r['reconciliation_count']),('bank_reconciliation_items',r['matched_items']),('inventory_movements',i['movement_count']),('inventory_balances',i['balance_count'])]:h.require(counts[n]==v,'Count mismatch '+n)
        auxiliary=[]
        for idx in (4,5,6,7,8,10):
            report,path=gates[idx]
            for name,v in report['sha256'].items():
                if name[:-4] in tables:continue
                target=aux/(str(idx)+'_'+name);shutil.copyfile(path/name,target);h.require(h.digest(target)==v,'Evidence copy mismatch');auxiliary.append({'path':target.relative_to(out).as_posix(),'sha256':v})
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed during consolidation')
        manifest=dict(base,tables=entries,total_rows=sum(counts.values()),upstream_manifest_sha256={},baseline_manifest_sha256=cap['manifest_sha256'],fx_evidence=evidence,financial_validation_sha256=evidence[stages[-1]]['report_sha256'],superseded_files=[tables[n] for n in sorted(replaced)],auxiliary_hashed_csvs=[x['path'] for x in auxiliary],auxiliary_evidence=auxiliary,load_ready=False,fx_integration_complete=False,scope='Consolidated draft CSV inventory; independent FK, semantic, subledger and posting validation pending.')
        path=dest/'canonical_dataset_manifest.json';h.save(path,manifest)
        result=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],plan_path=str(out.relative_to(root)),canonical_manifest_path=str(path.relative_to(root)),canonical_manifest_sha256=h.digest(path),table_count=len(entries),total_rows=sum(counts.values()),replaced_tables=sorted(replaced),unchanged_tables=53-len(replaced),financial_statements_gbp=fin['financial_statements_gbp'],baseline_unchanged=True,database_loaded=False,load_ready=False,fx_integration_complete=False,scope=manifest['scope'])
        h.save(out/'manifest.json',result);h.save(reports/'phase09l5a_development_fx_canonical_dataset.json',result);print(json.dumps(result,indent=2))
    except BaseException:
        if out is not None:shutil.rmtree(out,ignore_errors=True)
        raise
    finally:lock.unlink(missing_ok=True)
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
