"""Read-only canonical CSV inventory and FK dependency planner; not a database loader."""
import argparse,csv,json,hashlib,re,os,tempfile
from pathlib import Path
from collections import defaultdict
from generators.schema_contract import Schema
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers bank_reconciliations fixed_assets loans general_ledger budgets integrated_bank_transactions integrated_bank_reconciliations'.split()
REPLACEMENTS={'inventory_movements':['opening_balances','inventory'],'inventory_balances':['opening_balances','inventory'],'journal_entries':['opening_balances','general_ledger'],'journal_entry_lines':['opening_balances','general_ledger'],'bank_transactions':['bank_transactions','bank_transfers','integrated_bank_transactions'],'bank_reconciliations':['bank_reconciliations','integrated_bank_reconciliations'],'bank_reconciliation_items':['bank_reconciliations','integrated_bank_reconciliations']}
def require(ok,msg):
    if not ok:raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read_json(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def write_json(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=p.parent,delete=False) as f:
        tmp=Path(f.name)
        try:json.dump(obj,f,indent=2);f.write('\n')
        except BaseException:f.close();tmp.unlink();raise
    try:os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
def dependencies(schema):
    graph={t:set() for t in schema.tables}; edges=[]
    for t,meta in schema.tables.items():
        for c in meta['constraints']:
            if c['type']!='f':continue
            m=re.match(r'FOREIGN KEY \(([^)]+)\) REFERENCES core\.([a-z_]+)\(([^)]+)\)',c['definition'])
            require(m is not None,'Unparsed FK '+c['name']);child,parent,cols=m.groups();require(parent in graph,'Unknown FK parent');graph[t].add(parent)
            edges.append(dict(child=t,parent=parent,child_columns=child.split(', '),parent_columns=cols.split(', '),constraint=c['name'],deferrable=c['deferrable']))
    require(len(edges)==308,'FK count drift')
    def reach(t):
        seen=set();todo=[t]
        while todo:
            x=todo.pop()
            if x not in seen:seen.add(x);todo.extend(graph[x]-seen)
        return seen
    closure={t:reach(t) for t in graph};groups=[];remaining=set(graph)
    while remaining:
        t=min(remaining);g=sorted(x for x in closure[t] if t in closure[x]);groups.append(g);remaining.difference_update(g)
    done=set();ordered=[]
    while groups:
        ready=[g for g in groups if set().union(*(graph[t] for t in g))<=done|set(g)]
        require(ready,'Dependency grouping failed')
        for g in sorted(ready):
            ordered.append(dict(tables=g,cyclic=len(g)>1 or any(t in graph[t] for t in g)));done.update(g);groups.remove(g)
    return edges,ordered
NOTES={
'branches':'Resolve manager/employee circular references with staged nullable links and later updates; inspect triggers.',
'departments':'Resolve manager and parent hierarchy links in valid order.',
'employees':'Load managers before reports where required; resolve organisation cycles.',
'accounts':'Load parent accounts before children; reset identity sequence after explicit IDs.',
'purchase_order_items':'Generated received quantities are end-state; initialise replay quantities to zero.',
'sales_order_items':'Generated fulfilled quantities are end-state; initialise replay quantities to zero; review cancellation/reservation state.',
'inventory_balances':'Closing snapshot for comparison only; initialise/rebuild via movement replay, do not import as opening stock.',
'inventory_movements':'Replay in chronological order with opening movements first; verify weighted average and resulting snapshots.',
'journal_entries':'Load DRAFT headers and lines then post using approved journal procedure; avoid duplicate operational posting.',
'journal_entry_lines':'Load before posting headers; preserve explicit IDs for bank matching.',
'bank_transfers':'Load bank transactions first; review completed transfer trigger prerequisites and avoid duplicate cash posting.',
'bank_reconciliation_items':'Require posted journal lines before matched item loading; retain draft reconciliation headers.',
'fixed_asset_transactions':'Post chronologically using asset controls; link existing journals without creating duplicate postings.',
'loan_transactions':'Post chronologically using loan controls; link existing journals without creating duplicate postings.',
'budget_versions':'Load parent versions first; retain DRAFT status.'}
for side in ('customer','supplier'):
    for kind in ('payment_allocations','credit_note_allocations','refunds'):
        NOTES[side+'_'+kind]='Load only after required parent documents are posted; verify residual balances and journal links.'
def main(root,profile):
    base=root/'data/generated'/profile;schema_path=root/'data/data_dictionary/schema_contract.json';schema=Schema(schema_path);deps={};sources=defaultdict(list);aux=[]
    for folder in FOLDERS:
        p=base/folder/'manifest.json';m=read_json(p);require(m['profile']==profile and m['validation_pass'],'Invalid manifest '+folder)
        require('upstream_manifest_sha256' not in m or m['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ('reference','organisation'):
            if key+'_manifest_sha256' in m:require(m[key+'_manifest_sha256']==deps[key],'Dependency mismatch '+folder)
        deps[folder]=digest(p)
        require(set(m['rows'])<=set(m['sha256']),'Missing table checksum '+folder)
        for name,h in m['sha256'].items():
            require(re.fullmatch('[a-z_]+',name),'Unsafe CSV name');f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+str(f))
            if name not in schema.tables:
                aux.append(str(f.relative_to(root).as_posix()));continue
            require(name in m['rows'],'Missing row count '+name);sources[name].append((folder,f,h,m['rows'][name]))
    report_path=root/'reports'/f'phase09j3_{profile}_financial_subledger_validation.json';prior=read_json(report_path)
    require(prior['validation_pass'] and prior['profile']==profile and prior['upstream_manifest_sha256']==deps,'Missing or stale financial reconciliation')
    require(set(sources)==set(schema.tables),'Canonical table coverage mismatch')
    tables=[];superseded=[]
    for t,versions in sorted(sources.items()):
        folders=[v[0] for v in versions];require(folders==REPLACEMENTS.get(t,folders[:1]),'Unexpected source versions '+t+': '+str(folders))
        for folder,f,h,n in versions[:-1]:superseded.append(dict(table=t,path=f.relative_to(root).as_posix(),rows=n,sha256=h))
        folder,f,h,n=versions[-1];count=0
        with f.open(encoding='utf-8',newline='') as stream:
            reader=csv.reader(stream,strict=True);fields=next(reader);cols=schema.columns(t,fields);nonnull=[i for i,k in enumerate(fields) if not cols[k]['nullable']]
            for row in reader:
                count+=1;require(len(row)==len(fields),f'CSV width mismatch {t}:{count}');require(all(row[i]!=r'\N' for i in nonnull),f'Unexpected NULL {t}:{count}')
        require(count==n and count>0,'Row count mismatch '+t)
        tables.append(dict(table=t,path=f.relative_to(root).as_posix(),source_folder=folder,rows=count,sha256=h,bytes=f.stat().st_size,columns=fields,load_policy='REPLAY_COMPARISON_ONLY' if t=='inventory_balances' else 'STAGE_THEN_CONTROLLED_LOAD',special_requirements=NOTES.get(t,'Validate constraints and preserve source IDs; reset identity sequence where applicable.')))
    edges,groups=dependencies(schema);total=sum(t['rows'] for t in tables)
    manifest=dict(profile=profile,validation_pass=True,schema_sha256=digest(schema_path),upstream_manifest_sha256=deps,financial_validation_sha256=digest(report_path),table_count=len(tables),total_rows=total,tables=tables,superseded_files=superseded,auxiliary_hashed_csvs=aux,foreign_keys=edges,dependency_groups=groups,load_order_is_executable=False,database_loaded=False,semantic_mapping_complete=False,null_marker=r'\N',scope='File inventory and schema dependency analysis; no FK row checks or database posting performed')
    out=base/'canonical_dataset_manifest.json';write_json(out,manifest)
    summary=dict(validation_pass=True,profile=profile,table_count=len(tables),total_rows=total,upstream_manifests=len(deps),superseded_files=len(superseded),foreign_keys=len(edges),dependency_groups=len(groups),cyclic_groups=[g['tables'] for g in groups if g['cyclic']],manifest_path=out.relative_to(root).as_posix(),manifest_sha256=digest(out),database_loaded=False,semantic_mapping_complete=False,load_order_is_executable=False)
    write_json(root/'reports'/f'phase09j4_{profile}_canonical_manifest_validation.json',summary);print(json.dumps(summary,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
