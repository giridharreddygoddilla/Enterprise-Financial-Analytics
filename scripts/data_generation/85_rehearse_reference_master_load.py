"""Create a fresh isolated rehearsal database and transactionally load 17 master tables."""
import argparse,csv,hashlib,json,os,re,subprocess,tempfile,importlib.util
from pathlib import Path

def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def ident(s):
    require(bool(re.fullmatch(r'[a-z_][a-z0-9_]*',s)), 'Unsafe identifier'); return '"'+s+'"'
ORDER='currencies payment_methods tax_rates exchange_rates suppliers accounts branches departments employees fiscal_periods product_categories products warehouses expense_categories fixed_asset_categories bank_accounts customers'.split()
def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.add_argument('--host',default='localhost'); p.add_argument('--port',default='5432'); p.add_argument('--user',default='postgres'); p.add_argument('--psql',default='psql'); a=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; target='finance_analytics_rehearsal_dev'
    gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); cp=reports/'phase09l5l_development_loading_contract.json'; contract=load(cp); audit=reports/'phase09l5k_development_loader_readiness.json'; mp=root/gate['canonical_manifest_path']; sp=root/'data/data_dictionary/schema_contract.json'; m=load(mp); schema=load(sp)
    require(contract['validation_pass'] and contract['profile']==a.profile and contract['audit_sha256']==sha(audit) and contract['canonical_manifest_sha256']==sha(mp)==gate['canonical_manifest_sha256'] and sha(sp)==m['schema_sha256'],'Evidence mismatch')
    tables=contract['tables']; require(len(tables)==53 and set(ORDER)<=tables.keys(),'Coverage'); hashes={cp:sha(cp),mp:sha(mp),sp:sha(sp),audit:sha(audit)}
    w=(root/gate['plan_path']).resolve()
    for n,t in tables.items():
        f=(root/t['source']).resolve(); require(f.is_relative_to(w) and sha(f)==t['sha256'],'Source drift '+n); hashes[f]=t['sha256']
    for fk in m['foreign_keys']:
        if fk['child'] in ORDER: require(fk['parent'] in ORDER and fk['deferrable'],'Unexpected master dependency')
    env=os.environ.copy(); env['PGCLIENTENCODING']='UTF8'; env.pop('PGPASSWORD',None)
    def run(db,*args):
        r=subprocess.run([a.psql,'-X','-w','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',a.host,'-p',a.port,'-U',a.user,'-d',db,*args],env=env,stdout=subprocess.PIPE,encoding='utf-8'); require(r.returncode==0,'psql failed on '+db); return r.stdout.strip()
    require(run('postgres','-c',"SELECT count(*) FROM pg_database WHERE datname='"+target+"'")=='0','Rehearsal database already exists; refusing overwrite. Review before retry.')
    # Clone the already validated empty core schema, including functions and indexes.
    spec=importlib.util.spec_from_file_location('catalog',root/'scripts/data_generation/81_validate_fx_live_schema.py'); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    actual=json.loads(run('finance_analytics','-c',mod.SQL)); errors,_=mod.compare(schema,actual); require(not errors,'Source catalog drift')
    counts_sql=' UNION ALL '.join('SELECT count(*) AS n FROM core.'+ident(n) for n in sorted(tables))
    require(run('finance_analytics','-c','SELECT sum(n) FROM ('+counts_sql+') q')=='0','Source core not empty')
    # TEMPLATE clone requires no other sessions; no source data modifications.
    run('postgres','-c','CREATE DATABASE '+ident(target)+' TEMPLATE finance_analytics')
    expected=dict(schema,database=target); actual=json.loads(run(target,'-c',mod.SQL)); errors,_=mod.compare(expected,actual); require(not errors,'Rehearsal catalog mismatch')
    require(run(target,'-c','SELECT sum(n) FROM ('+counts_sql+') q')=='0','Rehearsal core not empty')
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp); sql=['BEGIN;','SET LOCAL TIME ZONE \'UTC\';','SET LOCAL lock_timeout=\'10s\';','SET LOCAL statement_timeout=\'300s\';','SET CONSTRAINTS ALL DEFERRED;']
        for n in ORDER:
            t=tables[n]; cols=t['source_columns']; src=root/t['source']; dest=folder/(n+'.csv'); count=0
            with src.open(encoding='utf-8-sig',newline='') as f,dest.open('w',encoding='utf-8',newline='') as out:
                r=csv.reader(f); writer=csv.writer(out); require(next(r)==cols,'Header '+n); writer.writerow(cols)
                for row in r:
                    require(len(row)==len(cols),'Width '+n); writer.writerow([r'\N' if v=='' else v for v in row]); count+=1
            require(count==t['rows'],'Row count '+n)
            path=dest.as_posix().replace("'","''"); colsql=','.join(map(ident,cols)); sql.append(f"\\copy core.{ident(n)} ({colsql}) FROM '{path}' WITH (FORMAT csv, HEADER true, NULL '\\N')")
        sql.append('SET CONSTRAINTS ALL IMMEDIATE;')
        for n in ORDER:
            sql.append(f"DO $$ BEGIN IF (SELECT count(*) FROM core.{ident(n)}) <> {tables[n]['rows']} THEN RAISE EXCEPTION 'Count mismatch: {n}'; END IF; END $$;")
            for c in tables[n]['identity_columns']:
                sql.append(f"SELECT setval(pg_get_serial_sequence('core.{n}','{c}'),COALESCE(max({ident(c)}),1),max({ident(c)}) IS NOT NULL) FROM core.{ident(n)};")
        require(all(sha(f)==v for f,v in hashes.items()),'Input drift before execution'); sql.append('COMMIT;'); script=folder/'load.sql'; script.write_text('\n'.join(sql)+'\n',encoding='utf-8'); run(target,'-f',str(script))
    result_counts=json.loads(run(target,'-c',"SELECT json_object_agg(name,n) FROM ("+' UNION ALL '.join(f"SELECT '{n}' AS name,count(*) AS n FROM core.{ident(n)}" for n in sorted(tables))+') q'))
    require(all(result_counts[n]==(tables[n]['rows'] if n in ORDER else 0) for n in tables),'Final count mismatch'); require(all(sha(f)==v for f,v in hashes.items()),'Input drift')
    result=dict(validation_pass=True,profile=a.profile,canonical_manifest_sha256=sha(mp),loading_contract_sha256=sha(cp),rehearsal_database=target,loaded_tables=ORDER,loaded_rows=sum(result_counts.values()),core_row_counts=result_counts,database_loaded=False,load_ready=False,scope='Isolated reference/master load with deferred FK checks forced immediate; row counts and catalog checked; source value equivalence and later lifecycle stages pending.')
    out=reports/'phase09l5m_development_reference_master_rehearsal.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2))
if __name__=='__main__': main()
