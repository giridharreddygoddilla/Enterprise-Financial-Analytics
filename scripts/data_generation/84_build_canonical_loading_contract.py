"""Build machine-readable loading contract; no database writes or lifecycle certification."""
import argparse, csv, hashlib, json, re
from pathlib import Path
from collections import Counter

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def groups(graph):
    def reachable(n):
        seen=set(); todo=[n]
        while todo:
            x=todo.pop()
            if x not in seen: seen.add(x); todo.extend(graph[x]-seen)
        return seen
    reach={n:reachable(n) for n in graph}; remaining=set(graph); result=[]
    while remaining:
        n=min(remaining); g=sorted(x for x in reach[n] if n in reach[x]); result.append(g); remaining.difference_update(g)
    return result

def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); a=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'
    prior=reports/'phase09l5k_development_loader_readiness.json'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); audit=load(prior)
    w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); digest=sha(mp)
    require(w.is_relative_to(root/'data/calibration/development') and mp.is_relative_to(w),'Unsafe workspace')
    require(audit['validation_pass'] and audit['core_empty'] and audit['profile']==a.profile and audit['canonical_manifest_sha256']==digest==gate['canonical_manifest_sha256'],'Prior audit mismatch')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(sha(sp)==m['schema_sha256'],'Schema drift')
    schema={t['table_name']:t for t in load(sp)['tables']}; tables={t['table']:t for t in m['tables']}; require(len(tables)==len(schema)==53 and tables.keys()==schema.keys(),'Coverage')
    hashes={mp:digest,sp:sha(sp),prior:sha(prior)}; graph={n:set() for n in tables}; edges=[]; contracts={}; blockers=[]
    for fk in m['foreign_keys']:
        c,b=fk['child'],fk['parent']; graph[c].add(b); edges.append(fk)
    components=groups(graph); membership={n:i for i,g in enumerate(components) for n in g}; deps={i:set() for i in range(len(components))}
    for c,parents in graph.items():
        deps[membership[c]].update(membership[b] for b in parents if membership[b]!=membership[c])
    remaining=set(deps); layers=[]
    while remaining:
        ready=sorted(i for i in remaining if not deps[i]&remaining); require(ready,'Component graph cycle'); layers.append([components[i] for i in ready]); remaining.difference_update(ready)
    for n,t in sorted(tables.items()):
        f=(w/t['path']).resolve(); require(f.is_relative_to(w) and sha(f)==t['sha256'],'CSV drift '+n); hashes[f]=t['sha256']; cols={c['name']:c for c in schema[n]['columns']}; header=t['columns']; require(set(header)<=set(cols),'Unknown column '+n)
        omitted={}; statuses={c:Counter() for c in header if c.endswith('_status')}; nulls=Counter(); count=0
        with f.open(encoding='utf-8-sig',newline='') as stream:
            r=csv.DictReader(stream); require(r.fieldnames==header,'Header '+n)
            for row in r:
                count+=1
                for c in header:
                    if row[c] in ('',r'\N'): nulls[c]+=1
                for c in statuses: statuses[c][row[c]]+=1
        require(count==t['rows'],'Count '+n)
        for c,v in cols.items():
            if c in header: require(v['insertable'],'Noninsertable source '+n+'.'+c); continue
            if v['generated']: action='DATABASE_GENERATED'
            elif v['identity']: action='IDENTITY_DEFAULT'
            elif v['default_expression'] is not None: action='DATABASE_DEFAULT'
            elif v['nullable']: action='NULL_UNLESS_LIFECYCLE_REQUIRES_VALUE'
            else: action='UNRESOLVED_REQUIRED'; blockers.append(n+'.'+c)
            omitted[c]={'action':action,'default':v['default_expression'],'type':v['type']}
        require(set(audit['omitted_insertable_fields'][n])=={c for c in omitted if cols[c]['insertable']},'Omission audit mismatch '+n)
        contracts[n]={'source':str(f.relative_to(root)),'rows':count,'sha256':t['sha256'],'policy':t['load_policy'],'source_columns':header,'omitted_columns':omitted,'identity_columns':[c for c,v in cols.items() if v['identity']],'null_counts':dict(nulls),'source_status_counts':{c:dict(v) for c,v in statuses.items()},'fk_component':membership[n],'trigger_names':[x.get('name',x.get('trigger_name')) for x in schema[n]['triggers']]}
    require(sum(t['rows'] for t in contracts.values())==audit['total_rows'],'Total mismatch')
    cyclic=[g for g in components if len(g)>1 or g[0] in graph[g[0]]]
    internal=[f for f in edges if membership[f['child']]==membership[f['parent']]]
    result={'validation_pass':not blockers,'profile':a.profile,'canonical_manifest_sha256':digest,'audit_sha256':sha(prior),'table_count':len(contracts),'total_rows':audit['total_rows'],'fk_component_layers':layers,'cyclic_components':cyclic,'internal_foreign_keys':internal,'tables':contracts,'required_field_blockers':blockers,'execution_rules':{'target':'isolated rehearsal database only','foreign_keys':'defer only verified deferrable constraints within transaction; force immediate before commit; hierarchy triggers still require parent-first row ordering','identities':'preserve explicit source IDs; synchronise sequences after successful load','inventory_balances':'comparison only; replay movements chronologically','commercial':'insert draft headers and lines; validate and post before allocations/refunds','journal':'draft headers and lines then approval and posting procedure','bank_reconciliation':'posted journals before match items; validate before closing','budgets':'draft first; approval and baseline coverage require review','timestamps':'do not invent historical approvals; establish deterministic lifecycle policy before execution'},'database_loaded':False,'load_ready':False,'scope':'Machine-readable structural contract and FK component ordering only; lifecycle SQL and actual rehearsal pending.'}
    require(all(sha(f)==v for f,v in hashes.items()),'Input drift')
    out=reports/'phase09l5l_development_loading_contract.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out)
    print(json.dumps({k:v for k,v in result.items() if k not in ('tables','internal_foreign_keys','fk_component_layers')},indent=2)); require(not blockers,'Required fields unresolved')
if __name__=='__main__': main()
