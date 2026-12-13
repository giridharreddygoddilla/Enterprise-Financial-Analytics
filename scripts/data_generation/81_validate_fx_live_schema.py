"""Read-only comparison of live PostgreSQL catalog with canonical schema contract."""
import argparse, json, hashlib, subprocess, os
from pathlib import Path

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
SQL = '''BEGIN READ ONLY;
SET LOCAL search_path = pg_catalog;
SELECT json_build_object('database',current_database(),'tables',COALESCE(json_agg(json_build_object(
 'table_name',c.relname,
 'columns',(SELECT json_agg(json_build_object('name',a.attname,'type',format_type(a.atttypid,a.atttypmod),'identity',a.attidentity,'nullable',NOT a.attnotnull,'position',a.attnum,'generated',a.attgenerated,'default_expression',pg_get_expr(d.adbin,d.adrelid)) ORDER BY a.attnum) FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped),
 'constraints',(SELECT COALESCE(json_agg(json_build_object('name',k.conname,'type',k.contype,'validated',k.convalidated,'deferrable',k.condeferrable,'definition',pg_get_constraintdef(k.oid))), '[]'::json) FROM pg_constraint k WHERE k.conrelid=c.oid),
 'triggers',(SELECT COALESCE(json_agg(json_build_object('name',t.tgname,'enabled',t.tgenabled,'definition',pg_get_triggerdef(t.oid))), '[]'::json) FROM pg_trigger t WHERE t.tgrelid=c.oid AND NOT t.tgisinternal),
 'indexes',(SELECT COALESCE(json_agg(json_build_object('name',i.relname,'valid',x.indisvalid,'ready',x.indisready,'definition',pg_get_indexdef(i.oid))), '[]'::json) FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid WHERE x.indrelid=c.oid)
)), '[]'::json)) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='core' AND c.relkind IN ('r','p');
ROLLBACK;'''

def compare(expected,actual):
    errors=[]; counts={k:0 for k in ('columns','constraints','triggers')}
    def diff(path,a,b):
        if a!=b: errors.append(dict(path=path,expected=a,actual=b))
    diff('database',expected['database'],actual['database'])
    e={t['table_name']:t for t in expected['tables']}; a={t['table_name']:t for t in actual['tables']}
    diff('tables',sorted(e),sorted(a))
    for name in sorted(e.keys() & a.keys()):
        for kind in counts:
            left={v['name']:v for v in e[name][kind]}; right={v['name']:v for v in a[name][kind]}
            diff(name+'.'+kind,sorted(left),sorted(right))
            for key in sorted(left.keys() & right.keys()):
                counts[kind]+=1
                for field,value in left[key].items():
                    if field=='insertable': continue
                    diff(f'{name}.{kind}.{key}.{field}',value,right[key].get(field))
        for idx in a[name]['indexes']:
            diff(name+'.index.'+idx['name']+'.valid',True,idx['valid']); diff(name+'.index.'+idx['name']+'.ready',True,idx['ready'])
    return errors,counts

def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.add_argument('--database',default='finance_analytics'); p.add_argument('--user',default='postgres'); p.add_argument('--host',default='localhost'); p.add_argument('--port',default='5432'); p.add_argument('--psql',default='psql'); args=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); prior=load(reports/'phase09l5h_development_fx_advanced_constraints.json'); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); sha=digest(mp)
    require(mp.is_relative_to(w) and gate['validation_pass'] and gate==load(w/'manifest.json') and prior['validation_pass'] and sha==gate['canonical_manifest_sha256']==prior['canonical_manifest_sha256'],'Upstream gate failed')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); hashes={mp:sha,sp:digest(sp)}
    for t in m['tables']:
        path=(w/t['path']).resolve(); require(path.is_relative_to(w) and digest(path)==t['sha256'],'Checksum '+t['table']); hashes[path]=t['sha256']
    expected=load(sp); require(expected['schema']=='core','Unexpected schema'); env=os.environ.copy(); env['PGCLIENTENCODING']='UTF8'
    # psql reads credentials from its normal password file/environment or console.
    proc=subprocess.run([args.psql,'-X','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',args.host,'-p',args.port,'-U',args.user,'-d',args.database,'-c',SQL],stdout=subprocess.PIPE,encoding='utf-8',env=env)
    require(proc.returncode==0,'Catalog query failed'); actual=json.loads(proc.stdout); errors,counts=compare(expected,actual)
    require(all(digest(p)==v for p,v in hashes.items()),'Input drift')
    result=dict(validation_pass=not errors,profile=args.profile,canonical_manifest_sha256=sha,table_count=len(actual['tables']),checks=counts,index_count=sum(len(t['indexes']) for t in actual['tables']),error_count=len(errors),errors=errors,database_loaded=False,load_ready=False,scope='Read-only exact catalog comparison of contract columns, constraints and trigger declarations; index validity/readiness only. Function bodies, standalone index definition equivalence and actual trigger execution not certified.')
    out=reports/'phase09l5i_development_fx_live_schema.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out); print(json.dumps(result,indent=2)); require(not errors,'Catalog differences require review')
if __name__=='__main__': main()
