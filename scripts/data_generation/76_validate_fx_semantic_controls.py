"""Read-only PostgreSQL CHECK audit using temporary tables in a rollback-only session.
Requires psql and existing core schema. Never inserts into core tables.
"""
import argparse, csv, json, hashlib, subprocess, tempfile, os, getpass, warnings
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def ident(s): return '"'+s.replace('"','""')+'"'
def literal(s): return "'"+s.replace("'","''")+"'"
def main():
    a=argparse.ArgumentParser(); a.add_argument('--profile',choices=['development'],default='development'); a.add_argument('--database',default='finance_analytics'); a.add_argument('--user',default='postgres'); a.add_argument('--psql',default='psql'); a.add_argument('--host',default='localhost'); a.add_argument('--port',default='5432'); args=a.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); prior=load(reports/'phase09l5c_development_fx_schema_compatibility.json'); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); sha=digest(mp)
    require(gate['validation_pass'] and prior['validation_pass'] and sha==gate['canonical_manifest_sha256']==prior['canonical_manifest_sha256'],'Upstream gate failed')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); schema={t['table_name']:t for t in load(sp)['tables']}; require(len(m['tables'])==len(schema)==53,'Table coverage')
    hashes={mp:sha,sp:digest(sp)}; checks=[]; sql=['BEGIN;',"SET LOCAL TIME ZONE 'UTC';",'SET LOCAL search_path = pg_catalog, pg_temp;']; total=0
    with tempfile.TemporaryDirectory(prefix='fx_check_') as td:
        tmp=Path(td)
        for t in m['tables']:
            n=t['table']; p=(w/t['path']).resolve(); require(p.is_relative_to(w) and digest(p)==t['sha256'],'Checksum '+n); hashes[p]=t['sha256']; name=ident('audit_'+n); cols=t['columns']; spec=schema[n]; defs=[]
            for c in spec['columns']:
                d=ident(c['name'])+' '+c['type']; expr=c.get('default_expression')
                if not c['insertable'] and expr: d+=' GENERATED ALWAYS AS ('+expr+') STORED'
                elif expr: d+=' DEFAULT '+expr
                defs.append(d)
            sql.append('CREATE TEMP TABLE '+name+' ('+', '.join(defs)+') ON COMMIT DROP;')
            dest=tmp/(n+'.csv'); count=0
            with p.open(encoding='utf-8-sig',newline='') as f,dest.open('w',encoding='utf-8',newline='') as g:
                r=csv.DictReader(f); require(r.fieldnames==cols,'Header '+n); writer=csv.writer(g); writer.writerow(cols)
                for row in r: writer.writerow(['' if row[k] in ('',r'\N') else row[k] for k in cols]); count+=1
            require(count==t['rows'],'Rows '+n); total+=count
            sql.append('\\copy '+name+' ('+', '.join(map(ident,cols))+') FROM '+literal(dest.as_posix())+" WITH (FORMAT csv, HEADER true, NULL '');")
            for c in spec['constraints']:
                if c['type']!='c': continue
                definition=c['definition']; require(definition.startswith('CHECK (') and definition.endswith(')'),'Unsupported CHECK '+c['name']); expr=definition[6:]; label=n+'.'+c['name']; checks.append(label)
                sql.append('SELECT '+literal(label)+', count(*) FROM '+name+' WHERE ('+expr+') IS FALSE;')
        sql.append('ROLLBACK;'); script=tmp/'audit.sql'; script.write_text('\n'.join(sql)+'\n',encoding='utf-8')
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            password=getpass.getpass('PostgreSQL password (hidden): ')
        require(bool(password),'No password entered')
        env=os.environ.copy(); env['PGPASSWORD']=password; env['PGCLIENTENCODING']='UTF8'; del password
        try:
            proc=subprocess.run([args.psql,'-w','-h',args.host,'-p',args.port,'-X','-q','-A','-t','-F','|','-v','ON_ERROR_STOP=1','-U',args.user,'-d',args.database,'-f',str(script)],stdout=subprocess.PIPE,stderr=None,text=True,encoding='utf-8',errors='replace',stdin=subprocess.DEVNULL,env=env)
        finally:
            env.pop('PGPASSWORD',None)
        require(proc.returncode==0,'PostgreSQL audit execution failed; inspect terminal error')
        results={}
        for line in proc.stdout.splitlines():
            if '|' in line:
                k,v=line.rsplit('|',1)
                if k in checks: results[k]=int(v)
        require(set(results)==set(checks),'Incomplete CHECK results'); require(all(digest(p)==v for p,v in hashes.items()),'Input drift')
    errors={k:v for k,v in results.items() if v}; result=dict(validation_pass=not errors,profile=args.profile,canonical_manifest_sha256=sha,table_count=53,total_rows=total,check_constraints_tested=len(checks),violations=errors,violating_constraint_count=len(errors),database_loaded=False,load_ready=False,scope='Native PostgreSQL row CHECK evaluation on temporary typed copies using schema contract expressions; no core writes. Exclusion, unique expression indexes, cross-table triggers, posting and live schema drift remain pending.')
    out=reports/'phase09l5d_development_fx_semantic_controls.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2)); require(not errors,'CHECK violations detected; do not load')
if __name__=='__main__': main()
