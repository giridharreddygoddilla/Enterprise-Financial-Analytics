"""Read-only reconciliation of all 53 rehearsal tables and financial controls."""
import argparse,csv,hashlib,json,os,re,subprocess,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D

def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def ident(s):
    require(bool(re.fullmatch(r'[a-z_][a-z0-9_]*',s)),'Unsafe identifier'); return '"'+s+'"'
def main():
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.add_argument('--host',default='localhost'); p.add_argument('--port',default='5432'); p.add_argument('--user',default='postgres'); p.add_argument('--psql',default='psql'); a=p.parse_args()
    root=Path(__file__).resolve().parents[2]; reports=root/'reports'; target='finance_analytics_rehearsal_dev'
    gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); cp=reports/'phase09l5l_development_loading_contract.json'; contract=load(cp); prior=reports/'phase09l5r_development_bank_budget_rehearsal.json'; prev=load(prior); mp=root/gate['canonical_manifest_path']; sp=root/'data/data_dictionary/schema_contract.json'; m=load(mp); schema=load(sp)
    require(contract['validation_pass'] and prev['validation_pass'] and prev['rehearsal_database']==target and prev['loading_contract_sha256']==sha(cp) and prev['canonical_manifest_sha256']==sha(mp)==contract['canonical_manifest_sha256']==gate['canonical_manifest_sha256'] and sha(sp)==m['schema_sha256'],'Evidence mismatch')
    tables=contract['tables']; expected={n:t['rows'] for n,t in tables.items()}; require(len(tables)==53 and expected==prev['core_row_counts'] and set(prev['loaded_tables'])==set(tables),'Coverage mismatch')
    hashes={f:sha(f) for f in (cp,mp,sp,prior)}; w=(root/gate['plan_path']).resolve()
    for n,t in tables.items():
        f=(root/t['source']).resolve(); require(f.is_relative_to(w) and sha(f)==t['sha256'],'Source drift '+n); hashes[f]=t['sha256']
    env=os.environ.copy(); env['PGCLIENTENCODING']='UTF8'; env.pop('PGPASSWORD',None)
    def run(db,*args):
        r=subprocess.run([a.psql,'-X','-w','-q','-A','-t','-v','ON_ERROR_STOP=1','-h',a.host,'-p',a.port,'-U',a.user,'-d',db,*args],env=env,stdout=subprocess.PIPE,encoding='utf-8'); require(r.returncode==0,'PostgreSQL validation failed; no permanent writes performed'); return r.stdout.strip()
    spec=importlib.util.spec_from_file_location('catalog',root/'scripts/data_generation/81_validate_fx_live_schema.py'); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    errors,_=mod.compare(dict(schema,database=target),json.loads(run(target,'-c',mod.SQL))); require(not errors,'Catalog drift')
    statuses={'journal_entries':'journal_status','expenses':'expense_status','fixed_asset_transactions':'transaction_status','loan_transactions':'transaction_status','bank_reconciliations':'reconciliation_status'}
    for side in ('customer','supplier'):
        for typ in ('invoices','payments','credit_notes','refunds'): statuses[side+'_'+typ]='document_status'
    # Derive actual commercial status field from the successful loader, not a generic assumption.
    for t in schema['tables']:
        n=t['table_name']
        if n in statuses and statuses[n]=='document_status':
            candidates=[c['name'] for c in t['columns'] if c['name'] in ('document_status','invoice_status','payment_status','credit_note_status','refund_status')]; require(len(candidates)==1,'Ambiguous status '+n); statuses[n]=candidates[0]
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp); sql=['BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;',"SET LOCAL TIME ZONE 'UTC';","SET LOCAL statement_timeout='600s';","SET LOCAL lock_timeout='10s';"]
        for n,t in sorted(tables.items()):
            cols=t['source_columns']; colsql=','.join(map(ident,cols)); dest=folder/(n+'.csv'); count=0
            with (root/t['source']).open(encoding='utf-8-sig',newline='') as f,dest.open('w',encoding='utf-8',newline='') as out:
                r=csv.reader(f); writer=csv.writer(out); require(next(r)==cols,'Header '+n); writer.writerow(cols)
                for row in r:
                    require(len(row)==len(cols),'Width '+n); writer.writerow([r'\N' if v=='' else v for v in row]); count+=1
            require(count==expected[n],'Count '+n)
            # PostgreSQL permits writes to existing temporary tables in read-only transactions,
            # but not CREATE TABLE; use a separate transaction with rollback and no core DML.
            stage='src_'+n; path=dest.as_posix().replace("'","''")
            sql.append(f'CREATE TEMP TABLE {stage} AS SELECT {colsql} FROM core.{ident(n)} WITH NO DATA;')
            sql.append(f"\\copy {stage} ({colsql}) FROM '{path}' WITH (FORMAT csv, HEADER true, NULL '\\N')")
            status=statuses.get(n); final='CLOSED' if n=='bank_reconciliations' else 'POSTED'
            sourcecols=','.join(f"'{final}'::varchar" if c==status else ident(c) for c in cols)
            sql.append(f"DO $$ BEGIN IF (SELECT count(*) FROM core.{ident(n)}) <> {count} OR EXISTS ((SELECT {colsql} FROM core.{ident(n)} EXCEPT ALL SELECT {sourcecols} FROM {stage}) UNION ALL (SELECT {sourcecols} FROM {stage} EXCEPT ALL SELECT {colsql} FROM core.{ident(n)})) THEN RAISE EXCEPTION 'Source mismatch: {n}'; END IF; END $$;")
        sql[0]='BEGIN ISOLATION LEVEL REPEATABLE READ;'
        sql.append('''WITH b AS (SELECT a.account_code,a.account_type,coalesce(sum(l.debit_amount_gbp-l.credit_amount_gbp),0) v FROM core.accounts a LEFT JOIN core.journal_entry_lines l USING(account_id) GROUP BY 1,2),
        x AS (SELECT sum(v) FILTER(WHERE account_type='ASSET') assets,-sum(v) FILTER(WHERE account_type='LIABILITY') liabilities,-sum(v) FILTER(WHERE account_type='EQUITY') base_equity,-sum(v) FILTER(WHERE account_type IN ('REVENUE','EXPENSE')) pbt,-sum(v) FILTER(WHERE account_code IN ('4100','4200','4400')) revenue,sum(v) FILTER(WHERE account_code IN ('5100','5300')) cogs,sum(v) FILTER(WHERE account_code IN ('6100','6200','6300','6400','6500','6600')) opex,sum(v) FILTER(WHERE account_code='6800') dep,-sum(v) FILTER(WHERE account_code IN ('7300','7400')) fx,sum(v) tb FROM b)
        SELECT json_build_object('assets',assets,'liabilities',liabilities,'equity',base_equity+pbt,'profit_before_tax',pbt,'net_revenue',revenue,'gross_profit',revenue-cogs,'ebitda',revenue-cogs-opex,'ebit',revenue-cogs-opex-dep,'net_fx_gain',fx,'trial_balance_difference',tb,'balance_sheet_difference',assets-liabilities-base_equity-pbt,'inventory',(SELECT sum(inventory_value_gbp) FROM core.inventory_balances),'asset_cost',(SELECT sum(gross_cost_change_gbp) FROM core.fixed_asset_transactions),'depreciation',(SELECT sum(accumulated_depreciation_change_gbp) FROM core.fixed_asset_transactions),'loan_principal',(SELECT sum(principal_change) FROM core.loan_transactions),'loan_interest',(SELECT sum(interest_expense_amount) FROM core.loan_transactions),'closing_cash',(SELECT sum(debit_amount_gbp-credit_amount_gbp) FROM core.journal_entry_lines WHERE bank_account_id IS NOT NULL),'unposted_journals',(SELECT count(*) FROM core.journal_entries WHERE journal_status<>'POSTED'),'unbalanced_journals',(SELECT count(*) FROM (SELECT journal_entry_id FROM core.journal_entry_lines GROUP BY 1 HAVING sum(debit_amount_gbp-credit_amount_gbp)<>0 OR count(*)<2) q),'unclosed_reconciliations',(SELECT count(*) FROM core.bank_reconciliations WHERE reconciliation_status<>'CLOSED' OR reconciliation_difference<>0),'control_accounts',(SELECT json_object_agg(account_code,v) FROM b WHERE account_code IN ('1200','2100','2400','1510','1300','2500'))) FROM x;''')
        sql.append('ROLLBACK;'); script=folder/'audit.sql'; script.write_text('\n'.join(sql)+'\n',encoding='utf-8'); actual=json.loads(run(target,'-f',str(script)),parse_float=D)
    financial=load(reports/'phase09l4g_development_fx_financial_statements.json')['financial_statements_gbp']; checks={k:D(v) for k,v in financial.items() if k in actual}; checks.update(inventory=D('4397.39'),asset_cost=D('23533'),depreciation=D('12260.13'),loan_principal=D('9388.90'),loan_interest=D('872.49'),unposted_journals=D(0),unbalanced_journals=D(0),unclosed_reconciliations=D(0))
    differences={k:str(D(actual[k])-v) for k,v in checks.items() if D(actual[k])!=v}; controls={'1200':'17365.70','2100':'-13258.95','2400':'-162.11','1510':'164.26','1300':'4397.39','2500':'-877.78'}
    for k,v in controls.items():
        if D(actual['control_accounts'][k])!=D(v): differences[k]=str(D(actual['control_accounts'][k])-D(v))
    require(all(sha(f)==v for f,v in hashes.items()),'Input drift'); result=dict(validation_pass=not differences,profile=a.profile,canonical_manifest_sha256=sha(mp),loading_contract_sha256=sha(cp),previous_report_sha256=sha(prior),rehearsal_database=target,core_row_counts=expected,loaded_rows=sum(expected.values()),source_value_comparison_tables=sorted(tables),financial_controls=actual,differences=differences,database_loaded=False,load_ready=False,scope='All supplied source columns compared with explicit lifecycle transformations; live GL and operational totals compared to prior evidence. No core DML; temporary staging rolled back. Document-level GL links, budget approval and independent FX carrying replay remain pending.')
    out=reports/'phase09l5s_development_full_database_reconciliation.json'; temp=out.with_suffix('.tmp'); payload=json.dumps(result,indent=2,default=str); temp.write_text(payload,encoding='utf-8'); temp.replace(out); print(payload); require(not differences,'Financial differences detected')
if __name__=='__main__':
    try: main()
    except (RuntimeError,OSError,ValueError,KeyError) as e: raise SystemExit('BLOCKED: '+str(e))
