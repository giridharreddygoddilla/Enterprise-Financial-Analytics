"""Certify bounded development rehearsal readiness, not production readiness."""
import argparse, hashlib, json, os, subprocess, importlib.util, re
from pathlib import Path
from decimal import Decimal

def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['development'],default='development')
    p.add_argument('--host',default='localhost'); p.add_argument('--port',default='5432'); p.add_argument('--user',default='postgres'); p.add_argument('--psql',default='psql'); a=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; target='finance_analytics_rehearsal_dev'
    cp=reports/'phase09l5l_development_loading_contract.json'; c=load(cp)
    gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); mp=root/gate['canonical_manifest_path']; sp=root/'data/data_dictionary/schema_contract.json'; schema=load(sp)
    digest=sha(mp); contract_hash=sha(cp); tables=c['tables']; expected={n:t['rows'] for n,t in tables.items()}
    require(c['validation_pass'] is True and gate['validation_pass'] is True and digest==c['canonical_manifest_sha256']==gate['canonical_manifest_sha256'] and sha(sp)==load(mp)['schema_sha256'],'Contract or manifest mismatch')
    require(len(expected)==53 and sum(expected.values())==379015 and not c['required_field_blockers'],'Unexpected development coverage')
    hashes={cp:contract_hash,mp:digest,sp:sha(sp)}
    workspace=(root/gate['plan_path']).resolve()
    for n,t in tables.items():
        require(re.fullmatch(r'[a-z_][a-z0-9_]*',n),'Unsafe table name')
        f=(root/t['source']).resolve(); require(f.is_relative_to(workspace) and sha(f)==t['sha256'],'CSV drift: '+n); hashes[f]=t['sha256']
    names=['m_development_reference_master_rehearsal','n_development_operational_inventory_rehearsal','o_development_commercial_subledger_rehearsal','p_development_capital_banking_rehearsal','q_development_general_ledger_rehearsal','r_development_bank_budget_rehearsal','s_development_full_database_reconciliation']
    prior=None; evidence={}
    for i,name in enumerate(names):
        f=reports/('phase09l5'+name+'.json'); r=load(f); h=sha(f); hashes[f]=h
        require(r['validation_pass'] is True and r['profile']==a.profile and r['rehearsal_database']==target and r['canonical_manifest_sha256']==digest and r['loading_contract_sha256']==contract_hash,'Evidence mismatch: '+name)
        if prior is not None: require(r['previous_report_sha256']==prior,'Broken evidence chain: '+name)
        prior=h; evidence[str(85+i)]=h
    require(r['core_row_counts']==expected and r['loaded_rows']==379015 and set(r['source_value_comparison_tables'])==set(tables) and not r['differences'],'Final reconciliation incomplete')
    financial=r['financial_controls']
    for k in ('trial_balance_difference','balance_sheet_difference','unposted_journals','unbalanced_journals','unclosed_reconciliations'): require(Decimal(str(financial[k]))==0,'Nonzero control: '+k)
    env=os.environ.copy(); env['PGCLIENTENCODING']='UTF8'; env.pop('PGPASSWORD',None)
    def run(db,sql):
        proc=subprocess.run([a.psql,'-X','-w','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',a.host,'-p',a.port,'-U',a.user,'-d',db,'-c',sql],env=env,stdout=subprocess.PIPE,encoding='utf-8'); require(proc.returncode==0,'Read-only database check failed: '+db); return proc.stdout.strip()
    spec=importlib.util.spec_from_file_location('catalog',root/'scripts/data_generation/81_validate_fx_live_schema.py'); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    parts=' UNION ALL '.join(f"SELECT '{n}' AS name,count(*) AS rows FROM core.\"{n}\"" for n in sorted(tables))
    counts='SELECT json_object_agg(name,rows) FROM ('+parts+') q;'
    for db,wanted in [(target,expected),('finance_analytics',dict.fromkeys(expected,0))]:
        errors,_=mod.compare(dict(schema,database=db),json.loads(run(db,mod.SQL))); require(not errors,'Catalog drift: '+db)
        actual=json.loads(run(db,'BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; '+counts+' ROLLBACK;')); require(actual==wanted,'Row count drift: '+db)
    require(all(sha(f)==h for f,h in hashes.items()),'Evidence changed during certification')
    result=dict(validation_pass=True,profile=a.profile,canonical_manifest_sha256=digest,loading_contract_sha256=contract_hash,previous_report_sha256=prior,rehearsal_database=target,table_count=53,loaded_rows=379015,core_row_counts=expected,evidence_sha256=evidence,financial_controls=financial,financial_controls_basis='Script 91 evidence; not independently recalculated by script 92',original_core_empty=True,development_rehearsal_certified=True,exploratory_analysis_ready=True,database_loaded=False,load_ready=False,production_ready=False,open_items=['Document-level GL links','Budget approval and planning leakage','Independent FX carrying-value replay','Role-based approval authority','Canonical regeneration reproducibility','Learning and advanced profile scaling','Permanent loading and certification'],scope='Read-only evidence chain, CSV hashes, current catalog and counts; bounded development rehearsal certification only. No fresh source-value comparison or financial replay; same-count changes after script 91 are not excluded.')
    out=reports/'phase09l5t_development_certification.json'; tmp=out.with_suffix('.tmp'); payload=json.dumps(result,indent=2); tmp.write_text(payload,encoding='utf-8'); tmp.replace(out); print(payload)
if __name__=='__main__':
    try: main()
    except (RuntimeError,OSError,ValueError,KeyError) as e: raise SystemExit('BLOCKED: '+str(e))
