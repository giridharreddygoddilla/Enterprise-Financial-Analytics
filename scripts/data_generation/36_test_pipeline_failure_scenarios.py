"""Development-only mutation tests against isolated copies; never edit live CSVs."""
import argparse,csv,json,hashlib,shutil,tempfile,importlib.util,contextlib,io,os
from pathlib import Path
from decimal import Decimal as D

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,x):p.write_text(json.dumps(x,indent=2)+'\n',encoding='utf-8')
def inventory(p):return {f.relative_to(p).as_posix():digest(f) for f in p.rglob('*') if f.is_file()}
def loadmod(p):
    s=importlib.util.spec_from_file_location(p.stem,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def main(root):
    profile='development'; base=root/'data/generated'/profile; reports=root/'reports'; lock=reports/'.generation_development.lock'
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    out=reports/'phase09k3_development_negative_testing.json'
    try:
        out.unlink(missing_ok=True)
        before=inventory(base); names=[f'phase09j{i}_development_{suffix}.json' for i,suffix in [(3,'financial_subledger_validation'),(4,'canonical_manifest_validation'),(5,'integrated_validation')]]
        report_hashes={n:digest(reports/n) for n in names}; scripts=root/'scripts/data_generation'; v=loadmod(scripts/'33_validate_integrated_financial_dataset.py'); sub=loadmod(scripts/'31_reconcile_financial_subledgers.py'); planner=loadmod(scripts/'32_build_dataset_manifest.py')
        results=[]
        with tempfile.TemporaryDirectory(prefix='finance-negative-') as tmp:
            tmp=Path(tmp)
            def fresh():
                r=tmp/'case';shutil.rmtree(r,ignore_errors=True); b=r/'data/generated/development';shutil.copytree(base,b);(r/'reports').mkdir();(r/'data/data_dictionary').mkdir();shutil.copy2(root/'data/data_dictionary/schema_contract.json',r/'data/data_dictionary/schema_contract.json')
                for n in names:shutil.copy2(reports/n,r/'reports'/n)
                return r
            def manifest(r):return r/'data/generated/development/canonical_dataset_manifest.json'
            def entry(r,t):return next(x for x in read(manifest(r))['tables'] if x['table']==t)
            def path(r,t):return r/entry(r,t)['path']
            def edit(r,t,fn,refresh=False):
                p=path(r,t)
                with p.open(encoding='utf-8',newline='') as f:
                    rd=csv.DictReader(f);cols=rd.fieldnames;rows=list(rd)
                fn(cols,rows)
                with p.open('w',encoding='utf-8',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(rows)
                if refresh:
                    mp=manifest(r);m=read(mp);e=next(x for x in m['tables'] if x['table']==t);e['sha256']=digest(p);e['bytes']=p.stat().st_size;write(mp,m);pr=r/'reports'/names[1];a=read(pr);a['manifest_sha256']=digest(mp);write(pr,a)
            def change(r,t,col,value,refresh=False):edit(r,t,lambda c,rows:rows[0].__setitem__(col,value(rows[0][col]) if callable(value) else value),refresh)
            def bump(x):return str(D(x)+D('1.00'))
            def reconstruct(r):
                paths={e['table']:r/e['path'] for e in read(manifest(r))['tables']};_,f=sub.build(paths)
                if not f['validation_pass']:raise ValueError('Account reconciliation failed')
            def integrated(r):v.main(r,profile)
            def test(id,label,mutate,check,expected,etype=ValueError):
                r=fresh();mutate(r); observed='';passed=False
                try:
                    with contextlib.redirect_stdout(io.StringIO()):check(r)
                    observed='Accepted invalid data'
                except Exception as e:
                    observed=f'{type(e).__name__}: {e}';passed=isinstance(e,etype) and expected in str(e)
                results.append(dict(id=id,scenario=label,passed=passed,expected=expected,observed=observed));print(id,'PASS' if passed else 'FAIL',label,flush=True)
            r=fresh()
            with contextlib.redirect_stdout(io.StringIO()):integrated(r);reconstruct(r);planner.main(r,profile)
            test('NT01','Missing canonical CSV',lambda r:path(r,'customers').unlink(),integrated,'customers.csv',FileNotFoundError)
            test('NT02','Changed CSV checksum',lambda r:change(r,'customers','customer_id','999999999'),integrated,'checksum mismatch customers')
            def upstream(r):return r/'data/generated/development/reference/manifest.json'
            test('NT03','Missing upstream manifest',lambda r:upstream(r).unlink(),integrated,'manifest.json',FileNotFoundError)
            test('NT04','Modified upstream manifest',lambda r:upstream(r).write_bytes(upstream(r).read_bytes()+b' '),integrated,'Stale upstream reference')
            def addcol(c,rows):c.append('unexpected_column');[x.update(unexpected_column='x') for x in rows]
            def dropcol(c,rows):c.remove('customer_id');[x.pop('customer_id') for x in rows]
            test('NT05','Unexpected CSV column',lambda r:edit(r,'customers',addcol,True),integrated,'Header mismatch customers')
            test('NT06','Missing required CSV column',lambda r:edit(r,'customers',dropcol,True),integrated,'Header mismatch customers')
            test('NT07','Incorrect row count',lambda r:edit(r,'customers',lambda c,a:a.pop(),True),integrated,'CSV count/width mismatch customers')
            test('NT08','Duplicate primary key',lambda r:edit(r,'customers',lambda c,a:a[1].update(customer_id=a[0]['customer_id']),True),integrated,'Invalid PK customers')
            test('NT09','NULL primary key',lambda r:change(r,'customers','customer_id',r'\N',True),integrated,'Invalid PK customers')
            test('NT10','Orphan foreign key',lambda r:change(r,'customer_invoices','customer_id','999999999',True),integrated,'Orphan ')
            # Choose an actual populated composite key whose individual values exist but tuple does not.
            def composite(r):
                m=read(manifest(r))
                def rows(t):
                    with path(r,t).open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
                for e in m['foreign_keys']:
                    if len(e['child_columns'])!=2:continue
                    cc,pc=e['child_columns'],e['parent_columns']; parents={tuple(x.get(k,r'\N') for k in pc) for x in rows(e['parent'])};children=rows(e['child'])
                    for i,x in enumerate(children):
                        k=tuple(x.get(c,r'\N') for c in cc)
                        if r'\N' in k:continue
                        for p in sorted(parents):
                            if p[0]==k[0] or p[1]==k[1] or r'\N' in p or (k[0],p[1]) in parents:continue
                            # Run real integrated gate; accept only the selected composite constraint.
                            edit(r,e['child'],lambda c,a:a[i].update({cc[1]:p[1]}),True)
                            return e['constraint']
                raise RuntimeError('No composite mutation candidate')
            # A different FK may reject first; report this as a failed test, not a pass.
            r=fresh(); constraint=composite(r)
            try:
                with contextlib.redirect_stdout(io.StringIO()):integrated(r)
                obs='Accepted invalid data';ok=False
            except Exception as e:obs=f'{type(e).__name__}: {e}';ok=isinstance(e,ValueError) and ('Orphan '+constraint+':') in str(e)
            results.append(dict(id='NT11',scenario='Composite FK',passed=ok,expected='Orphan '+constraint,observed=obs));print('NT11','PASS' if ok else 'FAIL',flush=True)
            test('NT12','Unbalanced journal',lambda r:edit(r,'journal_entry_lines',lambda c,a:a[0].update({('debit_amount_gbp' if D(a[0]['debit_amount_gbp'])>0 else 'credit_amount_gbp'):bump(a[0]['debit_amount_gbp'] if D(a[0]['debit_amount_gbp'])>0 else a[0]['credit_amount_gbp'])})),reconstruct,'Unbalanced or empty journal')
            def balanced(r):
                def f(c,a):
                    jid=a[0]['journal_entry_id']; lines=[x for x in a if x['journal_entry_id']==jid];dr=next(x for x in lines if D(x['debit_amount_gbp'])>0);cr=next(x for x in lines if D(x['credit_amount_gbp'])>0);dr['debit_amount_gbp']=bump(dr['debit_amount_gbp']);cr['credit_amount_gbp']=bump(cr['credit_amount_gbp'])
                edit(r,'journal_entry_lines',f)
            test('NT13','Balanced but incorrect GL amounts',balanced,reconstruct,'Account reconciliation failed')
            test('NT14','Incorrect bank transaction amount',lambda r:change(r,'bank_transactions','amount',bump),reconstruct,'Account reconciliation failed')
            test('NT15','Incorrect inventory snapshot valuation',lambda r:change(r,'inventory_balances','inventory_value_gbp',bump),reconstruct,'Inventory snapshot mismatch')
            for id,side in [('NT16','customer'),('NT17','supplier')]:
                test(id,'Excess '+side+' allocation',lambda r,s=side:change(r,s+'_payment_allocations','allocated_amount','999999999'),reconstruct,'Negative document residual '+side)
            test('NT18','Incorrect asset capitalised cost',lambda r:change(r,'fixed_assets','capitalised_cost_gbp',bump),reconstruct,'Asset cost mismatch')
            test('NT19','Incorrect loan principal movement',lambda r:change(r,'loan_transactions','principal_change',bump),reconstruct,'Account reconciliation failed')
            test('NT20','Stale financial evidence',lambda r:(r/'reports'/names[0]).write_bytes((r/'reports'/names[0]).read_bytes()+b' '),integrated,'Stale financial report')
        unchanged=before==inventory(base) and report_hashes=={n:digest(reports/n) for n in names}; passed=sum(x['passed'] for x in results); result=dict(validation_pass=unchanged and passed==20,profile=profile,positive_control_pass=True,tests_total=len(results),tests_passed=passed,tests_failed=len(results)-passed,original_dataset_unchanged=unchanged,database_loaded=False,semantic_mapping_complete=False,tests=results);write(out,result);print(json.dumps(result,indent=2));return 0 if result['validation_pass'] else 1
    finally:lock.unlink(missing_ok=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();raise SystemExit(main(Path(__file__).resolve().parents[2]))
