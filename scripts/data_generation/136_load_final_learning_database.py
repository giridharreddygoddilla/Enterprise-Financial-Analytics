"""Stage 136: load the approved learning CSVs into the existing learning DB.

Uses the controlled lifecycle from stages 85-90. No DB recreation, triggers
disabled, source edits, or modifications to the original/development DBs.
All core row changes are one transaction; Stage 137 independently reconciles.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

TARGET = 'finance_analytics_learning'
EXPECTED_ROWS = 1979306
REVISION = 3
MASTER = 'currencies payment_methods tax_rates exchange_rates suppliers accounts branches departments employees fiscal_periods product_categories products warehouses expense_categories fixed_asset_categories bank_accounts customers'.split()
OPERATIONS = 'purchase_orders sales_orders purchase_order_items sales_order_items inventory_balances inventory_movements'.split()
COMMERCIAL = [side+'_'+suffix for side in ('customer','supplier') for suffix in ('invoices','invoice_items','payments','credit_notes','credit_note_items','payment_allocations','credit_note_allocations','refunds')]
DOCUMENTS = {side+'_'+suffix for side in ('customer','supplier') for suffix in ('invoices','payments','credit_notes','refunds')}
CAPITAL = 'expenses bank_transactions bank_transfers fixed_assets loans loan_repayment_schedules fixed_asset_transactions loan_transactions'.split()
CAPITAL_POST = {'expenses','fixed_asset_transactions','loan_transactions'}
LEDGER = ['journal_entries','journal_entry_lines']
CLOSING = ['bank_reconciliations','bank_reconciliation_items','budget_versions','budgets']
GROUPS = [('Reference and master data', MASTER), ('Orders and inventory replay', OPERATIONS),
          ('Commercial subledgers', COMMERCIAL), ('Capital and banking', CAPITAL),
          ('General ledger posting', LEDGER), ('Bank reconciliation and DRAFT budgets', CLOSING)]
ORDER = [n for _,g in GROUPS for n in g]


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def load(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def ident(s):
    require(bool(re.fullmatch(r'[a-z_][a-z0-9_]*',s)), 'Unsafe SQL identifier')
    return '"'+s+'"'


# PostgreSQL may deparse an unbounded varchar literal array cast to text[]
# as individually cast text elements after pg_dump/restore. Match ONLY
# that precise rewrite for simple literal arrays in CHECK definitions.
_VARCHAR_LITERAL = r"'[A-Z0-9_]+'::character varying"
_ARRAY_TEXT_CAST = re.compile(
    r"\(ARRAY\[(" + _VARCHAR_LITERAL +
    r"(?:, " + _VARCHAR_LITERAL + r")*)\]\)::text\[\]"
)


def normalize_literal_array_cast(definition):
    def rewrite(match):
        return "ARRAY[" + ", ".join(
            "(" + literal + ")::text"
            for literal in match.group(1).split(", ")
        ) + "]"
    return _ARRAY_TEXT_CAST.sub(rewrite, definition)


def equivalent_check_cast(error):
    # All remaining SQL, including literal values/order, comparison operators,
    # and parentheses, must match character-for-character.
    path = error.get('path','')
    expected = error.get('expected')
    actual = error.get('actual')
    if not (re.fullmatch(r'[a-z_][a-z0-9_]*\.constraints\.[a-z_][a-z0-9_]*\.definition', path)
            and isinstance(expected,str) and isinstance(actual,str)
            and expected.startswith("CHECK (") and actual.startswith("CHECK (")):
        return False
    if expected == actual or not _ARRAY_TEXT_CAST.search(expected):
        return False
    return normalize_literal_array_cast(expected) == normalize_literal_array_cast(actual)


# The six additional pg_dump/restore differences observed on the learning
# target. Limit them to these named objects and precise equivalent rewrites.
_TRIGGER_CAST_PATHS = {
    'inventory_movements.triggers.trg_inv_prepare_movement.definition',
    'inventory_movements.triggers.trg_inv_transfer_pair.definition',
}
_TAX_AND_PATHS = {
    f'{side}_{document}_items.constraints.chk_{side}_{document}_items_tax.definition'
    for side in ('customer', 'supplier') for document in ('invoice', 'credit_note')
}
_TAX_AND_EXPECTED = (
    'CHECK ((((tax_rate_applied >= (0)::numeric) AND '
    '(tax_rate_applied <= (100)::numeric)) AND '
    '(tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2))))'
)
_TAX_AND_RESTORED = (
    'CHECK (((tax_rate_applied >= (0)::numeric) AND '
    '(tax_rate_applied <= (100)::numeric) AND '
    '(tax_amount = round(((net_amount * tax_rate_applied) / (100)::numeric), 2))))'
)


def classify_equivalent_catalog_difference(error):
    if equivalent_check_cast(error):
        return 'check_literal_array_cast'
    path = error.get('path')
    expected = error.get('expected')
    actual = error.get('actual')
    if (path in _TRIGGER_CAST_PATHS
            and isinstance(expected, str) and isinstance(actual, str)
            and expected.startswith(('CREATE TRIGGER ', 'CREATE CONSTRAINT TRIGGER '))
            and actual.startswith(('CREATE TRIGGER ', 'CREATE CONSTRAINT TRIGGER '))
            and expected != actual
            and _ARRAY_TEXT_CAST.search(expected)
            and normalize_literal_array_cast(expected) == normalize_literal_array_cast(actual)):
        return 'trigger_literal_array_cast'
    if (path in _TAX_AND_PATHS
            and expected == _TAX_AND_EXPECTED and actual == _TAX_AND_RESTORED):
        return 'tax_and_associativity'
    return None


def check(condition, message):
    return f"DO $$ BEGIN IF {condition} THEN RAISE EXCEPTION '{message}'; END IF; END $$;"


def countcheck(n, count):
    return check(f'(SELECT count(*) FROM core.{ident(n)}) <> {int(count)}', 'Count mismatch: '+n)


def source_status(n):
    if n in DOCUMENTS:
        return 'document_status', 'DRAFT', 'POSTED'
    if n in CAPITAL_POST:
        return ('expense_status' if n=='expenses' else 'transaction_status'), 'DRAFT', 'POSTED'
    if n=='journal_entries':
        return 'journal_status','DRAFT','POSTED'
    if n=='bank_reconciliations':
        return 'reconciliation_status','DRAFT','CLOSED'
    if n=='bank_transfers':
        return 'transfer_status','COMPLETED','COMPLETED'
    if n=='budget_versions':
        return 'budget_status','DRAFT','DRAFT'
    return None


def build_sql(tables, catalog, folder):
    sql = [
        'BEGIN ISOLATION LEVEL READ COMMITTED;',
        "SET LOCAL TIME ZONE 'UTC';", "SET LOCAL lock_timeout='10s';",
        "SET LOCAL statement_timeout=0;", "SET LOCAL idle_in_transaction_session_timeout=0;",
        check(f"current_database() IS DISTINCT FROM '{TARGET}'", 'Wrong target database'),
        'LOCK TABLE '+','.join('core.'+ident(n) for n in sorted(tables))+' IN ACCESS EXCLUSIVE MODE;',
        "SET LOCAL session_replication_role='origin';",
        'SET CONSTRAINTS ALL DEFERRED;',
    ]
    sql.extend(countcheck(n,0) for n in sorted(tables))
    # Keep typed snapshots until final comparisons; catch cross-batch side effects too.
    for index,(label,group) in enumerate(GROUPS,1):
        sql.append(f'\\echo [{index}/6] {label}')
        for n in group:
            t=tables[n]; cols=t['columns']; stage='src_'+n
            cs=','.join(map(ident,cols)); dest=(folder/(n+'.csv')).as_posix()
            require("'" not in dest and '\n' not in dest and '\r' not in dest, 'Unsafe staging path')
            sql.append(f'CREATE TEMP TABLE {stage} ON COMMIT DROP AS SELECT {cs} FROM core.{ident(n)} WITH NO DATA;')
            sql.append(f"\\copy {stage} ({cs}) FROM '{dest}' WITH (FORMAT csv, HEADER true, NULL '\\N')")
            sql.append(check(f'(SELECT count(*) FROM {stage}) <> {t["rows"]}', 'Staging count mismatch: '+n))
            expr={c:ident(c) for c in cols}; extra=[]; order=''
            status=source_status(n)
            if status:
                field,before,after=status
                require(field in cols,'Missing lifecycle field '+n)
                sql.append(check(f"EXISTS (SELECT 1 FROM {stage} WHERE {field} IS DISTINCT FROM '{before}')", 'Unexpected source status: '+n))
            if n in ('purchase_order_items','sales_order_items'):
                q='quantity_received' if n.startswith('purchase') else 'quantity_fulfilled'
                expr[q]='0'
                expr['line_status']="CASE WHEN quantity_cancelled=quantity_ordered THEN 'CANCELLED' WHEN quantity_cancelled>0 THEN 'PARTIALLY_CANCELLED' ELSE 'PENDING' END"
            if n=='inventory_balances':
                for c in ('quantity_on_hand','quantity_reserved','average_unit_cost_gbp','inventory_value_gbp'):
                    expr[c]='0'
                expr['last_movement_at']='NULL'
            if n=='inventory_movements':
                order=' ORDER BY movement_date,inventory_movement_id'
            if n in DOCUMENTS:
                require('accounting_date' in cols and 'posted_at' not in cols,'Unexpected lifecycle columns '+n)
            if n.endswith('_allocations'):
                sql.append(check(f"EXISTS (SELECT 1 FROM {stage} WHERE allocation_type IS DISTINCT FROM 'APPLICATION')", 'Unexpected allocation type: '+n))
                order=' ORDER BY allocation_date'
            if n in CAPITAL_POST:
                field=status[0]
                day='expense_date' if n=='expenses' else 'transaction_date'
                require(day in cols and not {'approved_by_employee_id','posted_at','approved_at'}.intersection(cols),'Unexpected lifecycle columns '+n)
                expr[field]="'POSTED'"
                extra=['approved_by_employee_id','posted_at']
                expr['approved_by_employee_id']="(SELECT min(employee_id) FROM core.employees"+(f" WHERE employee_id <> {stage}.employee_id" if n=='expenses' else '')+")"
                expr['posted_at']=f"{ident(day)}::timestamp AT TIME ZONE 'UTC'"
                if n=='expenses':
                    extra.append('approved_at')
                    expr['approved_at']=expr['posted_at']
                else:
                    key='asset_transaction_id' if n=='fixed_asset_transactions' else 'loan_transaction_id'
                    order=f' ORDER BY transaction_date,{key}'
            if n=='bank_transactions':
                order=' ORDER BY transaction_date,bank_transaction_id'
            if n=='journal_entries':
                require(not {'posting_date','posted_at','approved_at','approved_by_employee_id'}.intersection(cols),'Unexpected journal lifecycle columns')
            if n=='bank_reconciliations':
                require(not {'reviewed_at','reviewed_by_employee_id','closed_at'}.intersection(cols),'Unexpected reconciliation lifecycle columns')
            require(set(expr).issubset(set(cols+extra)) and all(c in expr for c in cols+extra),'Unexpected replay columns '+n)
            sql.append(f'INSERT INTO core.{ident(n)} ('+','.join(map(ident,cols+extra))+') SELECT '+','.join(expr[c] for c in cols+extra)+f' FROM {stage}'+order+';')
            post=n if n.endswith(('_payments','_refunds')) else n.replace('_invoice_items','_invoices').replace('_credit_note_items','_credit_notes') if n.endswith(('_invoice_items','_credit_note_items')) else None
            if post:
                sql.append(f"UPDATE core.{ident(post)} SET document_status='POSTED', posted_at=accounting_date::timestamp AT TIME ZONE 'UTC';")
        if group==LEDGER:
            sql.append(check("EXISTS (SELECT j.journal_entry_id FROM core.journal_entries j LEFT JOIN core.journal_entry_lines l USING(journal_entry_id) GROUP BY j.journal_entry_id HAVING count(l.journal_entry_line_id)<2 OR coalesce(sum(l.net_amount_gbp),0)<>0)", 'Unbalanced or incomplete journal'))
            sql.append("UPDATE core.journal_entries SET journal_status='VALIDATED';")
            sql.append("UPDATE core.journal_entries j SET journal_status='APPROVED', approved_by_employee_id=(SELECT min(employee_id) FROM core.employees WHERE employee_id<>j.prepared_by_employee_id), approved_at=j.entry_date::timestamp AT TIME ZONE 'UTC';")
            sql.append('\\echo Posting journals using core.sp_post_journal - this may take considerable time')
            sql.append("DO $$ DECLARE r record; n bigint:=0; BEGIN FOR r IN SELECT journal_entry_id,entry_date FROM core.journal_entries ORDER BY entry_date,journal_entry_id LOOP CALL core.sp_post_journal(r.journal_entry_id,r.entry_date); n:=n+1; IF n%25000=0 THEN RAISE NOTICE 'Posted % journals',n; END IF; END LOOP; END $$;")
        if group==CLOSING:
            sql.append(BANK_CONTROLS)
            sql.append("UPDATE core.bank_reconciliations r SET reconciliation_status='REVIEWED', reviewed_by_employee_id=(SELECT min(employee_id) FROM core.employees WHERE employee_id<>r.prepared_by_employee_id), reviewed_at=greatest(r.prepared_at,CURRENT_TIMESTAMP);")
            sql.append("UPDATE core.bank_reconciliations SET reconciliation_status='CLOSED',closed_at=greatest(reviewed_at,CURRENT_TIMESTAMP);")
        # Flush deferred guards at each logical checkpoint, never commit a partial batch.
        # Capital transaction journal links can refer to later GL rows, so defer until GL.
        if group!=CAPITAL:
            sql.extend(['SET CONSTRAINTS ALL IMMEDIATE;','SET CONSTRAINTS ALL DEFERRED;'])
        sql.extend(countcheck(n,tables[n]['rows']) for n in group)
    sql.append('\\echo Final SQL controls and typed source comparison')
    sql.append('SET CONSTRAINTS ALL IMMEDIATE;')
    sql.append(check("EXISTS (SELECT 1 FROM core.journal_entries WHERE journal_status IS DISTINCT FROM 'POSTED' OR posting_date IS DISTINCT FROM entry_date OR posted_at IS NULL OR approved_by_employee_id IS NULL OR approved_by_employee_id=prepared_by_employee_id) OR (SELECT sum(net_amount_gbp) FROM core.journal_entry_lines) IS DISTINCT FROM 0::numeric", 'Posting or trial balance control failed'))
    sql.append(check("EXISTS (SELECT 1 FROM core.bank_reconciliations WHERE reconciliation_status IS DISTINCT FROM 'CLOSED' OR reconciliation_difference IS DISTINCT FROM 0 OR closed_at IS NULL OR reviewed_at IS NULL OR reviewed_by_employee_id IS NULL OR reviewed_by_employee_id=prepared_by_employee_id)", 'Closure control failed'))
    for n in ORDER:
        cols=tables[n]['columns']
        cs=','.join(map(ident,cols)); status=source_status(n)
        sourcecols=','.join(f"'{status[2]}'::varchar" if status and status[1]!=status[2] and c==status[0] else ident(c) for c in cols)
        sql.append(check(f'EXISTS ((SELECT {cs} FROM core.{ident(n)} EXCEPT ALL SELECT {sourcecols} FROM src_{n}) UNION ALL (SELECT {sourcecols} FROM src_{n} EXCEPT ALL SELECT {cs} FROM core.{ident(n)}))','Typed source mismatch: '+n))
        sql.append(countcheck(n,tables[n]['rows']))
        for c in catalog[n]['columns']:
            if c['identity']:
                key=ident(c['name'])
                # Transactional RESTART, unlike setval().
                sql.append(f"DO $$ DECLARE seq regclass; next_id bigint; BEGIN seq:=pg_get_serial_sequence('core.{n}','{c['name']}')::regclass; IF seq IS NULL THEN RAISE EXCEPTION 'Missing sequence: {n}'; END IF; SELECT COALESCE(max({key}),0)+1 INTO next_id FROM core.{ident(n)}; EXECUTE format('ALTER SEQUENCE %s RESTART WITH %s',seq,next_id); END $$;")
    sql.extend(['COMMIT;','\\echo Stage 136 database transaction committed'])
    return '\n'.join(sql)+'\n'


# Same bank/budget controls as the existing development rehearsal (stage 90).
BANK_CONTROLS = "DO $$ BEGIN\n          IF EXISTS (SELECT 1 FROM core.bank_transactions b LEFT JOIN (SELECT bank_transaction_id,sum(bank_amount) AS matched FROM core.bank_reconciliation_items GROUP BY bank_transaction_id) i USING(bank_transaction_id) WHERE b.amount IS DISTINCT FROM i.matched) THEN RAISE EXCEPTION 'Unmatched bank transaction'; END IF;\n          IF EXISTS (SELECT 1 FROM core.bank_reconciliations r LEFT JOIN (SELECT bank_reconciliation_id,sum(bank_amount) AS bank_total,sum(ledger_amount) AS ledger_total FROM core.bank_reconciliation_items GROUP BY bank_reconciliation_id) i USING(bank_reconciliation_id) WHERE r.statement_closing_balance-r.statement_opening_balance<>coalesce(i.bank_total,0) OR r.ledger_closing_balance-r.statement_opening_balance<>coalesce(i.ledger_total,0) OR r.reconciliation_difference<>0) THEN RAISE EXCEPTION 'Monthly reconciliation movement mismatch'; END IF;\n          IF EXISTS (SELECT 1 FROM core.bank_reconciliation_items WHERE matching_status<>'MATCHED' OR item_type<>'MATCHED_TRANSACTION' OR bank_amount IS DISTINCT FROM ledger_amount OR bank_transaction_id IS NULL OR journal_entry_line_id IS NULL) THEN RAISE EXCEPTION 'Incomplete match'; END IF;\n          IF EXISTS (SELECT 1 FROM (SELECT statement_opening_balance,lag(statement_closing_balance) OVER (PARTITION BY bank_account_id ORDER BY statement_start_date) AS previous_close FROM core.bank_reconciliations) x WHERE previous_close IS NOT NULL AND previous_close<>statement_opening_balance) THEN RAISE EXCEPTION 'Statement continuity mismatch'; END IF;\n          IF EXISTS (SELECT 1 FROM core.budgets b JOIN core.budget_versions v USING(budget_version_id) JOIN core.fiscal_periods p USING(fiscal_period_id) WHERE v.fiscal_year<>extract(year FROM p.start_date)) THEN RAISE EXCEPTION 'Budget fiscal year mismatch'; END IF;\n          IF EXISTS (SELECT 1 FROM core.budget_versions WHERE budget_status<>'DRAFT') THEN RAISE EXCEPTION 'Unexpected budget status'; END IF;\n          IF EXISTS (SELECT fiscal_year FROM core.budget_versions GROUP BY fiscal_year HAVING count(*) FILTER (WHERE is_baseline)<>1) THEN RAISE EXCEPTION 'Draft baseline coverage mismatch'; END IF;\n        END $$;"


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--host',default='localhost')
    p.add_argument('--port',default='5432')
    p.add_argument('--user',default='postgres')
    p.add_argument('--psql',default='psql')
    a=p.parse_args()
    root=Path(__file__).resolve().parents[2]
    reports=root/'reports'
    out=reports/'phase09l9d_learning_database_load.json'
    require(not out.exists(),'Load report already exists; do not repeat or overwrite')
    gp=reports/'phase09l9a_learning_final_canonical_dataset.json'
    vp=reports/'phase09l9b_learning_schema_compatibility.json'
    ap=reports/'phase09l8c_learning_business_approval.json'
    gate=load(gp); validation=load(vp)
    w=(root/gate['plan_path']).resolve()
    mp=(root/gate['canonical_manifest_path']).resolve()
    sp=root/'data/data_dictionary/schema_contract.json'
    require(w.is_relative_to(root/'data/calibration/learning') and mp.is_relative_to(w),'Unsafe canonical path')
    digest=sha(mp)
    require(gate['profile']==validation['profile']=='learning' and gate['validation_pass'] and gate['canonical_assembly_complete'] and not gate['database_loaded'] and gate==load(w/'manifest.json') and digest==gate['canonical_manifest_sha256']==validation['canonical_manifest_sha256'],'Stage 133/134 evidence mismatch')
    require(validation['validation_pass'] and validation['structural_validation_complete'] and not validation['error_counts'] and validation['table_count']==53 and validation['total_rows']==EXPECTED_ROWS,'Stage 134 not passed')
    require(sha(ap)==gate['business_approval_sha256'],'Business approval drift')
    manifest=load(mp); schema=load(sp)
    require(manifest['profile']=='learning' and manifest['validation_pass'] and sha(sp)==manifest['schema_sha256'] and schema['schema']=='core' and manifest['business_approval_sha256']==sha(ap),'Manifest/schema mismatch')
    require(manifest['null_marker']==r'\N' and manifest['table_count']==53 and manifest['total_rows']==gate['total_rows']==EXPECTED_ROWS,'Manifest totals or NULL convention drift')
    tables={t['table']:t for t in manifest['tables']}
    catalog={t['table_name']:t for t in schema['tables']}
    require(len(manifest['tables'])==len(tables)==len(catalog)==len(ORDER)==len(set(ORDER))==53 and set(ORDER)==tables.keys()==catalog.keys(),'Table coverage mismatch')
    require(sum(t['rows'] for t in tables.values())==EXPECTED_ROWS,'Row totals mismatch')
    hashes={p:sha(p) for p in (gp,vp,ap,mp,sp,w/'manifest.json')}
    for e in manifest['auxiliary_evidence']:
        f=(w/e['path']).resolve()
        require(f.is_relative_to(w) and sha(f)==e['sha256'],'Auxiliary evidence drift: '+str(f))
        hashes[f]=e['sha256']
    paths={}
    for n,t in tables.items():
        f=(w/t['path']).resolve()
        require(f.is_relative_to(w) and f.stat().st_size==t['bytes'] and sha(f)==t['sha256'],'CSV drift: '+n)
        cols=t['columns']; allowed={c['name'] for c in catalog[n]['columns'] if c['insertable']}
        require(len(cols)==len(set(cols)) and set(cols)<=allowed,'Unexpected columns: '+n)
        paths[n]=f; hashes[f]=t['sha256']
    env=os.environ.copy()
    env['PGCLIENTENCODING']='UTF8'
    env.pop('PGPASSWORD',None)
    cmd=[a.psql,'-X','-w','-v','ON_ERROR_STOP=1','-h',a.host,'-p',a.port,'-U',a.user,'-d',TARGET]
    def query(s):
        proc=subprocess.run(cmd+['-q','-A','-t','-c',s],env=env,stdout=subprocess.PIPE,encoding='utf-8')
        require(proc.returncode==0,'Read-only PostgreSQL query failed')
        return proc.stdout.strip()
    require(query('SELECT current_database()')==TARGET,'Wrong target database')
    spec=importlib.util.spec_from_file_location('catalog_check',root/'scripts/data_generation/81_validate_fx_live_schema.py')
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    errors,checks=mod.compare(dict(schema,database=TARGET),json.loads(query(mod.SQL)))
    equivalent=[]; residual=[]
    for e in errors:
        category=classify_equivalent_catalog_difference(e)
        if category:
            equivalent.append(dict(path=e['path'],category=category))
        else:
            residual.append(e)
    check_casts=sum(e['category']=='check_literal_array_cast' for e in equivalent)
    trigger_casts=sum(e['category']=='trigger_literal_array_cast' for e in equivalent)
    tax_ands=sum(e['category']=='tax_and_associativity' for e in equivalent)
    print(f'Stage 136 revision {REVISION}: {check_casts} equivalent CHECK array cast rewrites; {trigger_casts} equivalent trigger array cast rewrites; {tax_ands} equivalent tax AND rewrites; {len(residual)} unresolved catalog differences.',flush=True)
    require(not residual,'Live catalog drift ('+str(len(residual))+' unresolved): '+json.dumps(residual[:20]))
    count_sql="SELECT json_object_agg(name,n) FROM ("+' UNION ALL '.join(f"SELECT '{n}' AS name,count(*) AS n FROM core.{ident(n)}" for n in sorted(tables))+') q'
    require(all(v==0 for v in json.loads(query(count_sql)).values()),'Learning database is not empty; do not truncate or rerun')
    print('Stage 136: approved learning manifest and empty live target verified',flush=True)
    with tempfile.TemporaryDirectory(prefix='learning136_') as tmp:
        folder=Path(tmp)
        for n in ORDER:
            t=tables[n]
            print('Preparing '+n+' ('+str(t['rows'])+' rows)',flush=True)
            with paths[n].open(encoding='utf-8-sig',newline='') as f,(folder/(n+'.csv')).open('w',encoding='utf-8',newline='') as outcsv:
                r=csv.reader(f,strict=True); writer=csv.writer(outcsv)
                require(next(r)==t['columns'],'Header mismatch '+n)
                writer.writerow(t['columns']); count=0
                for row in r:
                    require(len(row)==len(t['columns']),'Row width '+n)
                    writer.writerow([r'\N' if v=='' else v for v in row]); count+=1
                require(count==t['rows'],'CSV row count '+n)
        script=folder/'load.sql'
        script.write_text(build_sql(tables,catalog,folder),encoding='utf-8')
        require(all(sha(f)==v for f,v in hashes.items()),'Input evidence changed before load')
        print('Loading only '+TARGET+'; all six batches are one transaction.',flush=True)
        proc=subprocess.run(cmd+['-q','-f',str(script)],env=env)
        require(proc.returncode==0,'SQL load failed or connection was interrupted. Check the SQL error and target row counts before retrying.')
    # The COMMIT has succeeded. A report or post-commit check error must never
    # cause a blind rerun of the loader.
    print('COMMIT confirmed; verifying final counts and input fingerprints.',flush=True)
    counts=json.loads(query(count_sql))
    require(counts=={n:t['rows'] for n,t in tables.items()},'Post-COMMIT count mismatch; do not retry')
    require(all(sha(f)==v for f,v in hashes.items()),'Post-COMMIT input drift; do not retry')
    result=dict(validation_pass=True,profile='learning',database=TARGET,
                canonical_manifest_sha256=digest,structural_validation_sha256=hashes[vp],
                business_approval_sha256=hashes[ap],schema_sha256=hashes[sp],
                table_count=len(counts),total_rows=sum(counts.values()),loaded_rows=sum(counts.values()),
                core_row_counts=counts,loaded_tables=ORDER,source_value_comparison_tables=ORDER,
                catalog_checks=checks,loader_revision=REVISION,
                equivalent_check_array_cast_rewrites=[e['path'] for e in equivalent if e['category']=='check_literal_array_cast'],
                equivalent_catalog_rewrites=equivalent,
                unresolved_catalog_differences=0,transaction_committed=True,database_loaded=True,
                budget_status='DRAFT',learning_generation_ready=False,load_ready=False,
                reconciliation_complete=False,certified=False,
                scope='Learning database load only; final source comparisons except approved lifecycle changes. Independent financial reconciliation and certification pending.',
                lifecycle_policy='Native inventory replay; synthetic document, capital and journal approval/posting; native journal posting date; bank close with synthetic reviewer; DRAFT budget versions retained.')
    # Exclusive creation prevents replacing existing evidence.
    with out.open('x',encoding='utf-8') as f:
        json.dump(result,f,indent=2); f.write('\n')
    print(json.dumps(result,indent=2)); print('Report:',out)


if __name__=='__main__':
    try:
        main()
    except (RuntimeError,OSError,ValueError,KeyError,csv.Error,StopIteration) as e:
        raise SystemExit('BLOCKED: '+str(e))
