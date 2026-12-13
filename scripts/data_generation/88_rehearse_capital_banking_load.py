"""Transactional capital and banking rehearsal; synthetic posting metadata, native guards."""
import argparse,csv,hashlib,json,os,re,subprocess,tempfile,importlib.util
from pathlib import Path

def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def ident(s):
    require(bool(re.fullmatch(r'[a-z_][a-z0-9_]*',s)), 'Unsafe identifier'); return '"'+s+'"'
ORDER=['expenses','bank_transactions','bank_transfers','fixed_assets','loans','loan_repayment_schedules','fixed_asset_transactions','loan_transactions']
HEADERS={'expenses','fixed_asset_transactions','loan_transactions'}
def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.add_argument('--host',default='localhost'); p.add_argument('--port',default='5432'); p.add_argument('--user',default='postgres'); p.add_argument('--psql',default='psql'); a=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; target='finance_analytics_rehearsal_dev'
    gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); cp=reports/'phase09l5l_development_loading_contract.json'; contract=load(cp); prior=reports/'phase09l5o_development_commercial_subledger_rehearsal.json'; prev=load(prior); mp=root/gate['canonical_manifest_path']; sp=root/'data/data_dictionary/schema_contract.json'; m=load(mp); schema=load(sp)
    require(contract['validation_pass'] and prev['validation_pass'] and prev['rehearsal_database']==target and prev['loading_contract_sha256']==sha(cp) and prev['canonical_manifest_sha256']==sha(mp)==contract['canonical_manifest_sha256']==gate['canonical_manifest_sha256'] and sha(sp)==m['schema_sha256'],'Evidence mismatch')
    tables=contract['tables']; old=prev['core_row_counts']; require(len(prev['loaded_tables'])==39 and len(tables)==53 and tables.keys()==old.keys() and all(old[n]==0 for n in ORDER),'Coverage or previous counts mismatch'); hashes={cp:sha(cp),mp:sha(mp),sp:sha(sp),prior:sha(prior)}
    w=(root/gate['plan_path']).resolve()
    for n,t in tables.items():
        f=(root/t['source']).resolve(); require(f.is_relative_to(w) and sha(f)==t['sha256'],'Source drift '+n); hashes[f]=t['sha256']
    env=os.environ.copy(); env['PGCLIENTENCODING']='UTF8'; env.pop('PGPASSWORD',None)
    def run(db,*args):
        r=subprocess.run([a.psql,'-X','-w','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',a.host,'-p',a.port,'-U',a.user,'-d',db,*args],env=env,stdout=subprocess.PIPE,encoding='utf-8'); require(r.returncode==0,'PostgreSQL failed; uncommitted transaction rolled back. Review SQL error above.'); return r.stdout.strip()
    require(run('postgres','-c',"SELECT count(*) FROM pg_database WHERE datname='"+target+"'")=='1','Rehearsal database missing')
    spec=importlib.util.spec_from_file_location('catalog',root/'scripts/data_generation/81_validate_fx_live_schema.py'); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    errors,_=mod.compare(dict(schema,database=target),json.loads(run(target,'-c',mod.SQL))); require(not errors,'Rehearsal catalog drift')
    def countcheck(n,count): return f"DO $$ BEGIN IF (SELECT count(*) FROM core.{ident(n)}) <> {count} THEN RAISE EXCEPTION 'Count mismatch: {n}'; END IF; END $$;"
    expected={n:tables[n]['rows'] if n in ORDER else old[n] for n in tables}
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp); sql=['BEGIN ISOLATION LEVEL READ COMMITTED;','SET LOCAL TIME ZONE \'UTC\';','SET LOCAL lock_timeout=\'10s\';','SET LOCAL statement_timeout=\'600s\';','LOCK TABLE '+','.join('core.'+ident(n) for n in sorted(tables))+' IN ACCESS EXCLUSIVE MODE;','SET CONSTRAINTS ALL DEFERRED;']
        sql.extend(countcheck(n,old[n]) for n in sorted(tables))
        for n in ORDER:
            t=tables[n]; cols=t['source_columns']; dest=folder/(n+'.csv'); count=0
            with (root/t['source']).open(encoding='utf-8-sig',newline='') as f,dest.open('w',encoding='utf-8',newline='') as out:
                r=csv.reader(f); writer=csv.writer(out); require(next(r)==cols,'Header '+n); writer.writerow(cols)
                for row in r:
                    require(len(row)==len(cols),'Width '+n); writer.writerow([r'\N' if v=='' else v for v in row]); count+=1
            require(count==t['rows'],'Row count '+n)
            colsql=','.join(map(ident,cols)); stage='src_'+n; path=dest.as_posix().replace("'","''")
            sql.append(f'CREATE TEMP TABLE {stage} AS SELECT {colsql} FROM core.{ident(n)} WITH NO DATA;')
            sql.append(f"\\copy {stage} ({colsql}) FROM '{path}' WITH (FORMAT csv, HEADER true, NULL '\\N')")
            expr={c:ident(c) for c in cols}; order=''; extra=[]
            if n in HEADERS:
                status='expense_status' if n=='expenses' else 'transaction_status'
                day='expense_date' if n=='expenses' else 'transaction_date'
                require(status in cols and day in cols and not {'approved_by_employee_id','posted_at','approved_at'}.intersection(cols),'Unexpected lifecycle columns '+n)
                sql.append(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM {stage} WHERE {status} IS DISTINCT FROM 'DRAFT') THEN RAISE EXCEPTION 'Unexpected source status: {n}'; END IF; END $$;")
                expr[status]="'POSTED'"; extra=['approved_by_employee_id','posted_at']
                approver="(SELECT min(employee_id) FROM core.employees"+ (f" WHERE employee_id <> {stage}.employee_id" if n=='expenses' else '')+")"
                expr['approved_by_employee_id']=approver; expr['posted_at']=f"{ident(day)}::timestamp AT TIME ZONE 'UTC'"
                if n=='expenses':
                    extra.append('approved_at'); expr['approved_at']=expr['posted_at']
                else:
                    key='asset_transaction_id' if n=='fixed_asset_transactions' else 'loan_transaction_id'
                    order=f' ORDER BY transaction_date,{key}'
            if n=='bank_transactions': order=' ORDER BY transaction_date,bank_transaction_id'
            if n=='bank_transfers':
                sql.append(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM {stage} WHERE transfer_status IS DISTINCT FROM 'COMPLETED') THEN RAISE EXCEPTION 'Unexpected transfer status'; END IF; END $$;")
            sql.append(f'INSERT INTO core.{ident(n)} ('+','.join(map(ident,cols+extra))+') SELECT '+','.join(expr[c] for c in cols+extra)+f' FROM {stage}'+order+';')
        # Compare all source fields, applying only the explicit lifecycle transformation.
        for n in ORDER:
            fields=tables[n]['source_columns']; cols=','.join(map(ident,fields))
            status=('expense_status' if n=='expenses' else 'transaction_status') if n in HEADERS else None
            sourcecols=','.join("'POSTED'::varchar" if c==status else ident(c) for c in fields)
            sql.append(f"DO $$ BEGIN IF EXISTS ((SELECT {cols} FROM core.{ident(n)} EXCEPT ALL SELECT {sourcecols} FROM src_{n}) UNION ALL (SELECT {sourcecols} FROM src_{n} EXCEPT ALL SELECT {cols} FROM core.{ident(n)})) THEN RAISE EXCEPTION 'Source value mismatch: {n}'; END IF; END $$;")
        sql.append("DO $$ BEGIN IF (SELECT sum(gross_cost_change_gbp) FROM core.fixed_asset_transactions WHERE transaction_status='POSTED') IS DISTINCT FROM 23533::numeric OR (SELECT sum(accumulated_depreciation_change_gbp) FROM core.fixed_asset_transactions WHERE transaction_status='POSTED') IS DISTINCT FROM 12260.13::numeric OR (SELECT sum(principal_change) FROM core.loan_transactions WHERE transaction_status='POSTED') IS DISTINCT FROM 9388.90::numeric OR (SELECT sum(interest_expense_amount) FROM core.loan_transactions WHERE transaction_status='POSTED') IS DISTINCT FROM 872.49::numeric THEN RAISE EXCEPTION 'Capital control totals mismatch'; END IF; END $$;")
        sql.append('SET CONSTRAINTS ALL IMMEDIATE;'); sql.extend(countcheck(n,expected[n]) for n in sorted(tables))
        for n in ORDER:
            for c in tables[n]['identity_columns']:
                sql.append(f"SELECT setval(pg_get_serial_sequence('core.{n}','{c}'),COALESCE(max({ident(c)}),1),max({ident(c)}) IS NOT NULL) FROM core.{ident(n)};")
        require(all(sha(f)==v for f,v in hashes.items()),'Input drift before execution'); sql.append('COMMIT;'); script=folder/'load.sql'; script.write_text('\n'.join(sql)+'\n',encoding='utf-8'); run(target,'-f',str(script))
    result=dict(validation_pass=True,profile=a.profile,canonical_manifest_sha256=sha(mp),loading_contract_sha256=sha(cp),previous_report_sha256=sha(prior),rehearsal_database=target,loaded_tables=prev['loaded_tables']+ORDER,loaded_rows=sum(expected.values()),core_row_counts=expected,source_value_comparison_tables=ORDER,database_loaded=False,load_ready=False,posting_policy='Synthetic date midnight UTC; lowest employee ID as approver (different from expense employee); DRAFT becomes POSTED for expenses and asset/loan transactions only',scope='Eight capital and banking tables; native chronological asset/loan and bank guards, typed source comparison except transformed statuses. GL links and reconciliation pending.')
    out=reports/'phase09l5p_development_capital_banking_rehearsal.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2))
if __name__=='__main__':
    try: main()
    except (RuntimeError,OSError,ValueError,KeyError) as e: raise SystemExit('BLOCKED: '+str(e))
