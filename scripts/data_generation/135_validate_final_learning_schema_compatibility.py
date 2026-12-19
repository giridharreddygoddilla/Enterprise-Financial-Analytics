"""Read-only canonical CSV structural audit; PostgreSQL checks/triggers remain pending."""
import argparse, csv, json, re, hashlib, gc
from pathlib import Path
from decimal import Decimal
from datetime import date, datetime
from collections import Counter

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def convert(v,t):
    if v in ('',r'\N'): return None
    if t in ('bigint','integer','smallint'):
        require(re.fullmatch(r'[+-]?\d+',v),'invalid integer'); n=int(v); b={'bigint':64,'integer':32,'smallint':16}[t]; require(-2**(b-1)<=n<2**(b-1),'integer overflow'); return n
    if t.startswith('numeric('):
        p,s=map(int,re.findall(r'\d+',t)); n=Decimal(v); require(n.is_finite() and abs(n)<Decimal(10)**(p-s) and n==n.quantize(Decimal(10)**(-s)),'numeric precision/scale'); return n
    if t=='boolean':
        require(v.lower() in ('true','false','t','f','1','0'),'invalid boolean'); return v.lower() in ('true','t','1')
    if t=='date': return date.fromisoformat(v)
    if t=='timestamp with time zone':
        n=datetime.fromisoformat(v.replace('Z','+00:00')); require(n.tzinfo is not None,'missing timezone'); return n
    if t.startswith('character'):
        require(len(v)<=int(re.search(r'\d+',t)[0]),'string too long'); return v.rstrip(' ') if t.startswith('character(') else v
    require(t=='text','unsupported type '+t); return v

def main(root):
    reports=root/'reports'; gate_path=reports/'phase09l9a_learning_final_canonical_dataset.json'; gate=load(gate_path)
    w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve()
    require(gate['profile']=='learning' and gate['validation_pass'] and gate['canonical_assembly_complete'] and not gate['database_loaded'] and mp.is_relative_to(w) and gate==load(w/'manifest.json') and digest(mp)==gate['canonical_manifest_sha256'],'Upstream gate failed')
    approval=reports/'phase09l8c_learning_business_approval.json'; require(digest(approval)==gate['business_approval_sha256'],'Approval drift')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); schema={t['table_name']:t for t in load(sp)['tables']}; tables={t['table']:t for t in m['tables']}; require(len(m['tables'])==len(tables)==len(schema)==53 and set(tables)==set(schema),'Table coverage')
    require(m['total_rows']==gate['total_rows']==1979306 and m['null_marker']==r'\N','Manifest totals or null convention drift')
    groups=[n for g in m['dependency_groups'] for n in g['tables']]; require(len(groups)==53 and set(groups)==set(tables),'Dependency coverage')
    positions={n:i for i,g in enumerate(m['dependency_groups']) for n in g['tables']}; require(all(positions[f['parent']]<=positions[f['child']] for f in m['foreign_keys']),'Dependency order drift')
    errors=Counter(); examples=[]; deferred=set(); data={}; counts={}; hashes={mp:digest(mp),sp:digest(sp)}; cells=0; key_checks=0; fk_checks=0
    hashes[gate_path]=digest(gate_path); hashes[approval]=digest(approval)
    for e in m["auxiliary_evidence"]:
        p=(w/e["path"]).resolve(); require(p.is_relative_to(w) and digest(p)==e["sha256"],"Evidence drift: "+str(p)); hashes[p]=e["sha256"]
    def issue(kind,detail):
        errors[kind]+=1
        if len(examples)<100: examples.append({'kind':kind,'detail':detail})
    key_columns={n:set() for n in tables}
    for n,t in schema.items():
        for c in t['constraints']:
            d=c['definition']; typ=c['type']
            if typ in ('p','u','f'):
                match=re.search(r'\(([^)]+)\)',d); require(match is not None,'Unparsed key '+d)
                key_columns[n].update(x.strip().strip('"') for x in match[1].split(','))
    for f in m['foreign_keys']: key_columns[f['parent']].update(f['parent_columns'])
    key_columns={n:sorted(v) for n,v in key_columns.items()}
    for name,t in tables.items():
        print('Validating '+name,flush=True)
        p=(w/t['path']).resolve(); require(p.is_relative_to(w) and p.stat().st_size==t['bytes'] and digest(p)==t['sha256'],'CSV checksum '+name); hashes[p]=t['sha256']; cols={c['name']:c for c in schema[name]['columns']}; rows=[]
        with p.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True); fields=reader.fieldnames; require(fields==t['columns'] and len(fields)==len(set(fields)),'Header mismatch '+name)
            for k in fields:
                if k not in cols or not cols[k]['insertable']: issue('noninsertable_column',name+'.'+k)
            for k,c in cols.items():
                if k not in fields and c['insertable'] and not c['nullable'] and not c['default_expression'] and not c['identity']: issue('missing_required_column',name+'.'+k)
            for i,r in enumerate(reader,2):
                require(None not in r and all(v is not None for v in r.values()),f'CSV width {name}:{i}'); out={}
                for k,v in r.items():
                    if k not in cols: continue
                    cells+=1
                    try:
                        out[k]=convert(v,cols[k]['type'])
                        if out[k] is None and not cols[k]['nullable']: issue('null_required',f'{name}:{i}:{k}')
                    except (ValueError,ArithmeticError) as e: issue('type_error',f'{name}:{i}:{k}: {e}'); out[k]=None
                rows.append(tuple(out.get(k) for k in key_columns[name]))
        require(len(rows)==t['rows'],'Row count '+name); data[name]=rows; counts[name]=len(rows)
    def keys(n,cols):
        idx=[key_columns[n].index(c) for c in cols]
        return (tuple(r[i] for i in idx) for r in data[n])
    def split(s): return [x.strip().strip('"') for x in s.split(',')]
    for n,t in schema.items():
        for c in t['constraints']:
            typ=c['type']; definition=c['definition']; label=n+'.'+c['name']
            if typ in ('p','u'):
                match=re.fullmatch(r'(?:PRIMARY KEY|UNIQUE(?: NULLS NOT DISTINCT)?) \(([^)]+)\)',definition)
                require(match is not None,"Unsupported key constraint: "+label)
                cols=split(match[1]); seen=set()
                for k in keys(n,cols):
                    key_checks+=1
                    if None in k:
                        if typ=='p': issue('null_primary_key',label)
                        if 'NULLS NOT DISTINCT' not in definition: continue
                    if k in seen: issue('duplicate_key',label+': '+str(k))
                    seen.add(k)
            elif typ=='f':
                match=re.match(r'FOREIGN KEY \(([^)]+)\) REFERENCES core\.(\w+)\(([^)]+)\)',definition)
                require(match is not None,"Unsupported key constraint: "+label)
                child,parent,target=split(match[1]),match[2],split(match[3]); valid=set(keys(parent,target))
                for k in keys(n,child):
                    fk_checks+=1
                    if None not in k and k not in valid: issue('orphan_fk',label+': '+str(k))
            elif typ not in ('n',): deferred.add(label)
    require(sum(counts.values())==m['total_rows'],'Total row count'); require(all(digest(p)==v for p,v in hashes.items()),'Inputs changed')
    result=dict(validation_pass=not errors,profile='learning',canonical_manifest_sha256=gate['canonical_manifest_sha256'],table_count=len(tables),total_rows=sum(counts.values()),cells_checked=cells,key_rows_checked=key_checks,fk_rows_checked=fk_checks,error_counts=dict(errors),error_examples=examples,deferred_constraints=sorted(deferred),database_loaded=False,load_ready=False,structural_validation_complete=not errors,scope='CSV structural audit only; empty fields interpreted as NULL; SQL CHECK, triggers, defaults, generated values and posting remain pending.')
    dest=reports/'phase09l9b_learning_schema_compatibility.json'; tmp=dest.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(dest); print(json.dumps(result,indent=2)); require(not errors,'Structural audit failed; inspect report before advancing')
if __name__=='__main__':
    a=argparse.ArgumentParser(); a.add_argument('--profile',choices=['learning'],default='learning'); a.parse_args()
    try: main(Path(__file__).resolve().parents[2])
    except Exception as e: raise SystemExit('BLOCKED: '+str(e))
