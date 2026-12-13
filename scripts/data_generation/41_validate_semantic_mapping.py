"""Audit mapping inventory against actual CSV coverage and lexical types; not semantic certification."""
import argparse,csv,json,hashlib,os,re
from pathlib import Path
from collections import Counter
from decimal import Decimal
from datetime import date,datetime

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def validate_value(v,c):
    if v==r'\N':
        require(c['nullable'],'NULL in nonnullable column');return
    t=c['type']
    if t in ('bigint','integer','smallint'):
        require(re.fullmatch(r'[+-]?\d+',v),'Invalid integer');bits={'bigint':64,'integer':32,'smallint':16}[t];require(-2**(bits-1)<=int(v)<2**(bits-1),'Integer overflow')
    elif t.startswith('numeric('):
        p,s=map(int,re.findall(r'\d+',t));d=Decimal(v);require(d.is_finite(),'Nonfinite numeric');require(abs(d)<10**(p-s) and d==d.quantize(Decimal(1).scaleb(-s)),'Numeric precision/scale mismatch')
    elif t.startswith('character'):
        n=int(re.search(r'\((\d+)\)',t)[1]);require(len(v)<=n,'Character length exceeded')
    elif t=='boolean':require(v.lower() in ('true','false','t','f','1','0'),'Invalid boolean')
    elif t=='date':date.fromisoformat(v)
    elif t=='timestamp with time zone':require(datetime.fromisoformat(v).utcoffset() is not None,'Missing timezone')
    elif t=='text':pass
    else:raise ValueError('Unsupported type '+t)
    require('\x00' not in v,'NUL character')
def main(root,profile):
    reports=root/'reports';lock=reports/f'.generation_{profile}.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    out=reports/f'phase09k5d_{profile}_semantic_mapping_validation.json';detail=reports/f'phase09k5d_{profile}_field_coverage.csv'
    try:
        out.unlink(missing_ok=True);detail.unlink(missing_ok=True)
        base=root/'data/generated'/profile;mp=base/'canonical_dataset_manifest.json';mh=digest(mp);m=load(mp);require(m['validation_pass'] and m['profile']==profile,'Invalid manifest')
        dictionary=root/'data/data_dictionary';sp=dictionary/'schema_contract.json';mapping=dictionary/'semantic_field_mapping.csv';fp={mp:mh,sp:m['schema_sha256'],mapping:digest(mapping)};schema=load(sp)
        prior=reports/'phase09b_semantic_mapping.json';fp[prior]=digest(prior);b=load(prior);require(b['validation_pass'] and b['schema_sha256']==m['schema_sha256'],'Stale mapping inventory')
        for suffix in ('phase09j5_{}_integrated_validation','phase09k5a_{}_accounting_event_traceability','phase09k5b_{}_inventory_costing_replay','phase09k5c_{}_extended_financial_controls'):
            p=reports/(suffix.format(profile)+'.json');fp[p]=digest(p);r=load(p);require(r['validation_pass'] and r['profile']==profile and r['manifest_sha256']==mh,'Stale evidence '+p.name)
        for folder,h in m['upstream_manifest_sha256'].items():fp[base/folder/'manifest.json']=h
        tables={t['table_name']:t for t in schema['tables']};cols={(t,n['name']):n for t,v in tables.items() for n in v['columns']}
        with mapping.open(encoding='utf-8-sig',newline='') as f: original=list(csv.DictReader(f))
        mapped={(r['table_name'],r['column_name']):r for r in original};require(len(mapped)==len(original) and set(mapped)==set(cols),'Mapping coverage mismatch')
        statuses=Counter(r['review_status'] for r in original);require(statuses==Counter(REVIEW_REQUIRED=b['review_required'],PLANNED=b['planned'],STRUCTURAL_RULE=b['structural_rules']),'Mapping status counts changed')
        for k,c in cols.items():
            r=mapped[k];required=not c['nullable'] and not c['identity'] and not c['generated'] and c['default_expression'] is None
            require((r['data_type'],r['nullable'],r['identity'],r['generated'],r['default_expression'],r['required_input'])==(c['type'],str(c['nullable']),c['identity'],c['generated'],c['default_expression'] or '',str(required)),'Mapping metadata mismatch '+str(k))
        require(len(m['tables'])==len(tables) and {t['table'] for t in m['tables']}==set(tables),'Manifest coverage mismatch')
        for t in m['tables']:
            p=root/t['path'];require(p.resolve().is_relative_to(base.resolve()),'Unsafe CSV path');fp[p]=t['sha256']
        require(all(digest(p)==h for p,h in fp.items()),'Input checksum mismatch')
        coverage=[];counts=Counter();cells=0;total=0
        for t in m['tables']:
            name=t['table'];cs={c['name']:c for c in tables[name]['columns']};nulls=Counter();n=0
            with (root/t['path']).open(encoding='utf-8',newline='') as f:
                reader=csv.reader(f,strict=True);fields=next(reader);require(fields==t['columns'] and len(set(fields))==len(fields) and set(fields)<=set(cs),'Invalid header '+name)
                for k,c in cs.items():
                    if k in fields:require(c['insertable'] and not c['generated'],'Noninsertable field '+name+'.'+k)
                    else:require(c['nullable'] or c['generated'] or c['identity'] or c['default_expression'] is not None,'Missing required field '+name+'.'+k)
                for row in reader:
                    n+=1;require(len(row)==len(fields),'Row width mismatch '+name)
                    for k,v in zip(fields,row):
                        try:validate_value(v,cs[k])
                        except Exception as e:raise ValueError(f'{name}.{k} row {n}: {e}') from e
                        nulls[k]+=v==r'\N';cells+=1
            require(n==t['rows'],'Row count mismatch '+name);total+=n
            for k,c in cs.items():
                if k in fields:state='CSV_PRESENT'
                elif c['generated']:state='DATABASE_GENERATED'
                elif c['identity']:state='DATABASE_IDENTITY'
                elif c['default_expression'] is not None:state='DATABASE_DEFAULT'
                else:state='OMITTED_NULLABLE'
                counts[state]+=1;coverage.append(dict(table_name=name,column_name=k,data_type=c['type'],coverage=state,rows=n,explicit_nulls=nulls[k] if k in fields else '',non_null_values=n-nulls[k] if k in fields else '',original_review_status=mapped[name,k]['review_status'],semantic_review_complete=False,load_policy=t['load_policy'],special_requirements=t['special_requirements']))
        require(total==m['total_rows'],'Total row mismatch');require(all(digest(p)==h for p,h in fp.items()),'Inputs changed')
        tmp=detail.with_suffix('.tmp');
        with tmp.open('w',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(coverage[0]));w.writeheader();w.writerows(coverage)
        tmp.replace(detail)
        result=dict(validation_pass=True,profile=profile,manifest_sha256=mh,tables_checked=len(tables),fields_checked=len(cols),rows_checked=total,cells_checked=cells,field_coverage=dict(counts),original_review_status=dict(statuses),field_coverage_sha256=digest(detail),semantic_mapping_complete=False,database_loaded=False,load_order_is_executable=False,scope='Mapping inventory metadata, CSV presence and lexical type checks; no independent field meaning certification, database casts, constraints or posting validation')
        tmp=out.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');tmp.replace(out);print(json.dumps(result,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
