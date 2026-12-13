"""Read-only input and database emptiness audit; writes only an evidence report."""
import argparse, csv, hashlib, json, os, re, subprocess
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development')
    for k,v in [('database','finance_analytics'),('user','postgres'),('host','localhost'),('port','5432'),('psql','psql')]: p.add_argument('--'+k,default=v)
    a=p.parse_args(); root=Path(__file__).resolve().parents[2]; reports=root/'reports'; warnings=[]
    scripts=root/'scripts/data_generation'; ddl=root/'sql/02_table_creation'
    for folder,n in [(scripts,82),(ddl,22),(root/'sql/01_database_setup',3),(root/'sql/05_data_validation',7)]:
        for i in range(1,n+1):
            matches=[f for f in folder.glob(f'{i:02d}_*') if f.suffix==('.py' if folder==scripts else '.sql') and f.name!='04_business_validation (1).sql']
            require(len(matches)==1,f'Missing or ambiguous script {folder.name}/{i:02d}')
            if folder==scripts: compile(matches[0].read_bytes(),str(matches[0]),'exec')
    for name in ('development','learning','advanced'): load(root/f'config/{name}.json')
    if (ddl/'04_business_validation (1).sql').exists(): warnings.append('Extra validation SQL in DDL directory; exclude from schema installation.')
    ignore=root/'.gitignore'
    if not ignore.exists() or not ignore.read_text(encoding='utf-8-sig').strip(): warnings.append('Empty or missing .gitignore; do not stage generated data or credentials.')
    suffixes=['canonical_dataset','subledgers','schema_compatibility','semantic_controls','posting_controls','document_controls','operational_controls','advanced_constraints','live_schema','trigger_controls']
    paths=[reports/f'phase09l5{letter}_development_fx_{suffix}.json' for letter,suffix in zip('abcdefghij',suffixes)]
    gate=load(paths[0]); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); digest=sha(mp)
    require(w.is_relative_to(root/'data/calibration/development') and mp.is_relative_to(w) and gate==load(w/'manifest.json'),'Canonical workspace mismatch')
    for path in paths:
        g=load(path); require(g['validation_pass'] is True and g['profile']==a.profile and g['canonical_manifest_sha256']==digest,'Invalid evidence '+path.name)
    require(load(paths[-1])['passed_tests']==load(paths[-1])['expected_tests']==60,'Trigger evidence incomplete')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(sha(sp)==m['schema_sha256'],'Schema checksum mismatch')
    schema={t['table_name']:t for t in load(sp)['tables']}; tables={t['table']:t for t in m['tables']}; require(len(schema)==len(tables)==len(m['tables'])==53 and schema.keys()==tables.keys(),'Table coverage')
    hashes={mp:digest,sp:sha(sp),**{p:sha(p) for p in paths}}; counts={}; policies={}; omitted={}
    for name,t in tables.items():
        f=(w/t['path']).resolve(); require(f.is_relative_to(w) and sha(f)==t['sha256'],'CSV checksum '+name); hashes[f]=t['sha256']
        with f.open(encoding='utf-8-sig',newline='') as stream:
            r=csv.reader(stream,strict=True); header=next(r); require(header==t['columns'],'Header '+name); counts[name]=sum(1 for row in r if require(len(row)==len(header),'CSV width '+name) is None)
        require(counts[name]==t['rows'],'Row count '+name); policies[name]=t['load_policy']; omitted[name]=[c['name'] for c in schema[name]['columns'] if c['name'] not in header and c['insertable']]
    require(sum(counts.values())==gate['total_rows']==m['total_rows'],'Total row count')
    deps={n:set() for n in tables}
    for fk in m['foreign_keys']:
        child,parent=fk['child'],fk['parent']; require(child in deps and parent in deps,'Unknown FK endpoint'); deps[child].add(parent)
    remaining=set(deps); layers=[]
    while remaining:
        ready=sorted(n for n in remaining if not (deps[n]&remaining))
        if not ready: break
        layers.append(ready); remaining.difference_update(ready)
    # Unresolved nodes include cycles and their dependents, not just cycle members.
    require(all(re.fullmatch(r'[a-z_][a-z_0-9]*',n) for n in tables),'Unsafe table name')
    unions = " UNION ALL ".join("SELECT '%s' AS table_name, count(*) AS row_count FROM core.\"%s\"" % (n,n) for n in sorted(tables))
    sql = "BEGIN READ ONLY; SET LOCAL statement_timeout='120s'; SELECT json_build_object('database',current_database(),'counts',(SELECT json_object_agg(table_name,row_count) FROM (" + unions + ") AS counts)); ROLLBACK;"
    env=os.environ.copy(); env['PGCLIENTENCODING']='UTF8'
    proc=subprocess.run([a.psql,'-w','-X','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',a.host,'-p',a.port,'-U',a.user,'-d',a.database,'-c',sql],stdout=subprocess.PIPE,encoding='utf-8',env=env)
    require(proc.returncode==0,'Database query failed'); db= json.loads(proc.stdout); require(db['database']==a.database,'Wrong database')
    require(all(sha(f)==v for f,v in hashes.items()),'Input drift during audit')
    require(set(db['counts'])==set(tables),'Database count coverage mismatch')
    empty=all(v==0 for v in db['counts'].values()); result=dict(validation_pass=empty,profile=a.profile,canonical_manifest_sha256=digest,table_count=len(tables),total_rows=sum(counts.values()),evidence_reports=len(paths),scripts_compiled=82,core_empty=empty,core_row_counts=db['counts'],load_policies=policies,omitted_insertable_fields=omitted,foreign_key_layers=layers,unresolved_dependency_tables=sorted(remaining),warnings=warnings,database_loaded=False,load_ready=False,scope='Read-only integrity and dependency inventory; cycles, omitted fields and lifecycle transformations require script 84. No loading or posting performed.')
    out=reports/'phase09l5k_development_loader_readiness.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out); print(json.dumps(result,indent=2)); require(empty,'Core is not empty; review before rehearsal')
if __name__=='__main__': main()
