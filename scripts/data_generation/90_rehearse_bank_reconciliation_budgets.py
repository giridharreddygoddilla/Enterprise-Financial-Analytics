"""Transactional bank reconciliation and draft budget rehearsal."""
import argparse,csv,hashlib,json,os,re,subprocess,tempfile,importlib.util
from pathlib import Path

def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def ident(s):
    require(bool(re.fullmatch(r'[a-z_][a-z0-9_]*',s)), 'Unsafe identifier'); return '"'+s+'"'
ORDER=['bank_reconciliations','bank_reconciliation_items','budget_versions','budgets']
def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.add_argument('--host',default='localhost'); p.add_argument('--port',default='5432'); p.add_argument('--user',default='postgres'); p.add_argument('--psql',default='psql'); a=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; target='finance_analytics_rehearsal_dev'
    gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); cp=reports/'phase09l5l_development_loading_contract.json'; contract=load(cp); prior=reports/'phase09l5q_development_general_ledger_rehearsal.json'; prev=load(prior); mp=root/gate['canonical_manifest_path']; sp=root/'data/data_dictionary/schema_contract.json'; m=load(mp); schema=load(sp)
    require(contract['validation_pass'] and prev['validation_pass'] and prev['rehearsal_database']==target and prev['loading_contract_sha256']==sha(cp) and prev['canonical_manifest_sha256']==sha(mp)==contract['canonical_manifest_sha256']==gate['canonical_manifest_sha256'] and sha(sp)==m['schema_sha256'],'Evidence mismatch')
    tables=contract['tables']; old=prev['core_row_counts']; require(len(prev['loaded_tables'])==49 and len(tables)==53 and tables.keys()==old.keys() and all(old[n]==0 for n in ORDER),'Coverage or previous counts mismatch'); hashes={cp:sha(cp),mp:sha(mp),sp:sha(sp),prior:sha(prior)}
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
            if n=='bank_reconciliations':
                require(not {'reviewed_at','reviewed_by_employee_id','closed_at'}.intersection(cols),'Unexpected reconciliation lifecycle columns')
                sql.append("DO $$ BEGIN IF EXISTS (SELECT 1 FROM src_bank_reconciliations WHERE reconciliation_status IS DISTINCT FROM 'DRAFT') THEN RAISE EXCEPTION 'Unexpected reconciliation source status'; END IF; END $$;")
            sql.append(f'INSERT INTO core.{ident(n)} ({colsql}) SELECT {colsql} FROM {stage};')
        sql.append("""DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM core.bank_transactions b LEFT JOIN (SELECT bank_transaction_id,sum(bank_amount) AS matched FROM core.bank_reconciliation_items GROUP BY bank_transaction_id) i USING(bank_transaction_id) WHERE b.amount IS DISTINCT FROM i.matched) THEN RAISE EXCEPTION 'Unmatched bank transaction'; END IF;
          IF EXISTS (SELECT 1 FROM core.bank_reconciliations r LEFT JOIN (SELECT bank_reconciliation_id,sum(bank_amount) AS bank_total,sum(ledger_amount) AS ledger_total FROM core.bank_reconciliation_items GROUP BY bank_reconciliation_id) i USING(bank_reconciliation_id) WHERE r.statement_closing_balance-r.statement_opening_balance<>coalesce(i.bank_total,0) OR r.ledger_closing_balance-r.statement_opening_balance<>coalesce(i.ledger_total,0) OR r.reconciliation_difference<>0) THEN RAISE EXCEPTION 'Monthly reconciliation movement mismatch'; END IF;
          IF EXISTS (SELECT 1 FROM core.bank_reconciliation_items WHERE matching_status<>'MATCHED' OR item_type<>'MATCHED_TRANSACTION' OR bank_amount IS DISTINCT FROM ledger_amount OR bank_transaction_id IS NULL OR journal_entry_line_id IS NULL) THEN RAISE EXCEPTION 'Incomplete match'; END IF;
          IF EXISTS (SELECT 1 FROM (SELECT statement_opening_balance,lag(statement_closing_balance) OVER (PARTITION BY bank_account_id ORDER BY statement_start_date) AS previous_close FROM core.bank_reconciliations) x WHERE previous_close IS NOT NULL AND previous_close<>statement_opening_balance) THEN RAISE EXCEPTION 'Statement continuity mismatch'; END IF;
          IF EXISTS (SELECT 1 FROM core.budgets b JOIN core.budget_versions v USING(budget_version_id) JOIN core.fiscal_periods p USING(fiscal_period_id) WHERE v.fiscal_year<>extract(year FROM p.start_date)) THEN RAISE EXCEPTION 'Budget fiscal year mismatch'; END IF;
          IF EXISTS (SELECT 1 FROM core.budget_versions WHERE budget_status<>'DRAFT') THEN RAISE EXCEPTION 'Unexpected budget status'; END IF;
          IF EXISTS (SELECT fiscal_year FROM core.budget_versions GROUP BY fiscal_year HAVING count(*) FILTER (WHERE is_baseline)<>1) THEN RAISE EXCEPTION 'Draft baseline coverage mismatch'; END IF;
        END $$;""")
        sql.append("UPDATE core.bank_reconciliations r SET reconciliation_status='REVIEWED', reviewed_by_employee_id=(SELECT min(employee_id) FROM core.employees WHERE employee_id<>r.prepared_by_employee_id), reviewed_at=greatest(r.prepared_at,CURRENT_TIMESTAMP);")
        sql.append("UPDATE core.bank_reconciliations SET reconciliation_status='CLOSED',closed_at=greatest(reviewed_at,CURRENT_TIMESTAMP);")
        for n in ORDER:
            fields=tables[n]['source_columns']; cols=','.join(map(ident,fields))
            sourcecols=','.join("'CLOSED'::varchar" if n=='bank_reconciliations' and c=='reconciliation_status' else ident(c) for c in fields)
            sql.append(f"DO $$ BEGIN IF EXISTS ((SELECT {cols} FROM core.{ident(n)} EXCEPT ALL SELECT {sourcecols} FROM src_{n}) UNION ALL (SELECT {sourcecols} FROM src_{n} EXCEPT ALL SELECT {cols} FROM core.{ident(n)})) THEN RAISE EXCEPTION 'Source value mismatch: {n}'; END IF; END $$;")
        sql.append("DO $$ BEGIN IF EXISTS (SELECT 1 FROM core.bank_reconciliations WHERE reconciliation_status<>'CLOSED' OR reconciliation_difference<>0 OR closed_at IS NULL OR reviewed_at IS NULL OR reviewed_by_employee_id=prepared_by_employee_id) THEN RAISE EXCEPTION 'Closure control failed'; END IF; END $$;")
        sql.append('SET CONSTRAINTS ALL IMMEDIATE;'); sql.extend(countcheck(n,expected[n]) for n in sorted(tables))
        for n in ORDER:
            for c in tables[n]['identity_columns']:
                sql.append(f"SELECT setval(pg_get_serial_sequence('core.{n}','{c}'),COALESCE(max({ident(c)}),1),max({ident(c)}) IS NOT NULL) FROM core.{ident(n)};")
        require(all(sha(f)==v for f,v in hashes.items()),'Input drift before execution'); sql.append('COMMIT;'); script=folder/'load.sql'; script.write_text('\n'.join(sql)+'\n',encoding='utf-8'); run(target,'-f',str(script))
    result=dict(validation_pass=True,profile=a.profile,canonical_manifest_sha256=sha(mp),loading_contract_sha256=sha(cp),previous_report_sha256=sha(prior),rehearsal_database=target,loaded_tables=prev['loaded_tables']+ORDER,loaded_rows=sum(expected.values()),core_row_counts=expected,source_value_comparison_tables=ORDER,database_loaded=False,load_ready=False,reconciliation_policy='DRAFT to REVIEWED to CLOSED; synthetic reviewer distinct from preparer; rehearsal timestamps',budget_policy='All source budgets remain DRAFT; approval and planning leakage review pending',scope='Four remaining tables; native bank match and closure guards, typed source comparison with reconciliation status transformation, draft budget grain and fiscal year checks. Full reconciliation and certification pending.')
    out=reports/'phase09l5r_development_bank_budget_rehearsal.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2))
if __name__=='__main__':
    try: main()
    except (RuntimeError,OSError,ValueError,KeyError) as e: raise SystemExit('BLOCKED: '+str(e))
