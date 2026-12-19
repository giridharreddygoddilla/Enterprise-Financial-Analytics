"""Stage 138: certify the loaded learning dataset and freeze a recoverable dump.

The backup and fresh Stage 137 financial checks use the same exported
PostgreSQL repeatable-read snapshot. No core DML, DDL, status changes,
permissions changes, DROP, or restore into any database.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

TARGET='finance_analytics_learning'
EXPECTED_ROWS=1979306


def require(ok,msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def load(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def module(path):
    spec=importlib.util.spec_from_file_location(path.stem,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def import_snapshot(sql,snapshot):
    """Import before any query in the read-only transaction."""
    require(re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+',snapshot) is not None,'Invalid exported snapshot ID')
    new="BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSET TRANSACTION SNAPSHOT '"+snapshot+"';"
    for old in ('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;','BEGIN READ ONLY;'):
        if sql.startswith(old):
            return new+sql[len(old):]
    raise RuntimeError('Unexpected transaction prefix')


def archive_tables(toc):
    return re.findall(r'^\d+;\s+\d+\s+\d+\s+TABLE DATA\s+core\s+([a-z_][a-z0-9_]*)\s',toc,re.MULTILINE)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--host',default='localhost')
    p.add_argument('--port',default='5432')
    p.add_argument('--user',default='postgres')
    p.add_argument('--psql',default='psql')
    p.add_argument('--pg-dump',default='pg_dump')
    p.add_argument('--pg-restore',default='pg_restore')
    a=p.parse_args()
    root=Path(__file__).resolve().parents[2];reports=root/'reports';scripts=root/'scripts/data_generation'
    gp=reports/'phase09l9a_learning_final_canonical_dataset.json'
    vp=reports/'phase09l9b_learning_schema_compatibility.json'
    lp=reports/'phase09l9d_learning_database_load.json'
    qp=reports/'phase09l9e_learning_database_reconciliation.json'
    bp=reports/'phase09l8c_learning_business_approval.json'
    fp=reports/'phase09l7l_learning_final_fx_financial_validation.json'
    rp=reports/'phase09l8e_learning_corrected_business_readiness_review.json'
    bankp=reports/'phase09l7h_learning_fx_bank_reconciliation.json'
    sp=root/'data/data_dictionary/schema_contract.json'
    out=reports/'phase09l9f_learning_dataset_certification.json'
    backup_dir=root/'data/backups/learning'
    backup=backup_dir/'finance_analytics_learning_stage138.dump'
    require(not out.exists(),'Certification already exists; do not silently replace it')
    require(not backup.exists(),'Freeze backup already exists; review it before retrying')
    g,v,l,q,approval,f,review,bank,schema=map(load,(gp,vp,lp,qp,bp,fp,rp,bankp,sp))
    w=(root/g['plan_path']).resolve(); mp=(root/g['canonical_manifest_path']).resolve()
    require(w.is_relative_to((root/'data/calibration/learning').resolve()) and mp.is_relative_to(w),'Unsafe canonical path')
    m=load(mp)
    hashes={path:sha(path) for path in (gp,vp,lp,qp,bp,fp,rp,bankp,sp,mp,w/'manifest.json')}
    require(g==load(w/'manifest.json'),'Assembly report drift')
    require(all(r['validation_pass'] is True and r['profile']=='learning' for r in (g,v,l,q,approval,f,review,bank,m)),'Upstream validation failed')
    require(hashes[mp]==g['canonical_manifest_sha256']==v['canonical_manifest_sha256']==l['canonical_manifest_sha256']==q['canonical_manifest_sha256'],'Canonical manifest chain drift')
    require(hashes[vp]==l['structural_validation_sha256']==q['structural_validation_sha256'] and v['structural_validation_complete'] and not v['error_counts'],'Structural evidence mismatch')
    require(hashes[lp]==q['load_report_sha256'] and l['transaction_committed'] and l['database_loaded'] and l['database']==q['database']==TARGET,'Load report chain mismatch')
    require(hashes[bp]==g['business_approval_sha256']==m['business_approval_sha256']==l['business_approval_sha256']==q['business_approval_sha256'] and approval['business_approval_complete'],'Business approval mismatch')
    require(hashes[fp]==approval['final_fx_financial_validation_sha256']==m['financial_validation_sha256']==q['financial_validation_sha256'] and hashes[rp]==approval['business_review_sha256'] and hashes[bankp]==f['bank_reconciliation_sha256'],'Financial evidence mismatch')
    require(hashes[sp]==m['schema_sha256']==l['schema_sha256']==q['schema_sha256'],'Schema evidence mismatch')
    require(q['database_loaded'] and q['reconciliation_complete'] and q['difference_count']==0 and not q['differences'] and q['unresolved_catalog_differences']==l['unresolved_catalog_differences']==0,'Stage 137 not passed')
    require(q['budget_status']==l['budget_status']=='DRAFT' and q['monthly_periods']==60 and q['annual_years']==5 and q['budget_rows_checked']==22320 and q['trial_balance_accounts']==69 and q['monthly_party_and_bank_control_rows']==1080,'Reconciliation coverage mismatch')
    require(len(q['sql_violations'])==14 and all(x==0 for x in q['sql_violations'].values()),'Nonzero SQL controls')
    tables={t['table']:t for t in m['tables']};expected={n:t['rows'] for n,t in tables.items()}
    require(len(m['tables'])==len(tables)==m['table_count']==l['table_count']==q['table_count']==53 and sum(expected.values())==m['total_rows']==q['total_rows']==l['loaded_rows']==EXPECTED_ROWS,'Incorrect dataset coverage')
    require(expected==q['core_row_counts']==l['core_row_counts'] and set(l['source_value_comparison_tables'])==set(tables),'Incomplete loaded row evidence')
    for n,t in tables.items():
        path=(w/t['path']).resolve()
        require(path.is_relative_to(w) and path.stat().st_size==t['bytes'] and sha(path)==t['sha256'],'Source drift: '+n)
        hashes[path]=t['sha256']
    paths={n:(w/t['path']).resolve() for n,t in tables.items()}
    aux={}
    for e in m['auxiliary_evidence']:
        path=(w/e['path']).resolve()
        require(path.is_relative_to(w) and sha(path)==e['sha256'],'Auxiliary evidence drift: '+e['path'])
        hashes[path]=e['sha256'];aux[path.name]=path
    catalog_path=scripts/'81_validate_fx_live_schema.py'
    loader_path=scripts/'136_load_final_learning_database.py'
    recon_path=scripts/'137_reconcile_final_learning_database.py'
    for path in (catalog_path,loader_path,recon_path,Path(__file__).resolve()):
        hashes[path]=sha(path)
    catalog=module(catalog_path);loader=module(loader_path);recon=module(recon_path)
    evidence={k:recon.rows(aux[n]) for k,n in dict(
        monthly='final_financials_workspace_monthly_financial_statements.csv',
        annual='final_financials_workspace_annual_financial_statements.csv',
        trial='monthly_gl_workspace_trial_balance.csv',
        controls='final_financials_workspace_monthly_fx_control_validation.csv',
        budget='budget_workspace_budget_grain_variance.csv').items()}
    require([len(evidence[k]) for k in ('monthly','annual','trial','controls','budget')]==[60,5,69,1080,22320],'Auxiliary evidence coverage')
    env=os.environ.copy();env['PGCLIENTENCODING']='UTF8';env.pop('PGPASSWORD',None)
    conn=['-h',a.host,'-p',a.port,'-U',a.user,'-d',TARGET]
    psql=[a.psql,'-X','-w','-q','-A','-t','-v','ON_ERROR_STOP=1',*conn]
    def run_query(sql):
        proc=subprocess.run(psql+['-c',sql],env=env,stdout=subprocess.PIPE,encoding='utf-8')
        require(proc.returncode==0,'Read-only database query failed')
        return proc.stdout.strip()
    require(run_query('SELECT current_database();')==TARGET,'Wrong database')
    versions={}
    for key,binname in (('pg_dump',a.pg_dump),('pg_restore',a.pg_restore),('psql',a.psql)):
        result=subprocess.run([binname,'--version'],env=env,stdout=subprocess.PIPE,encoding='utf-8')
        require(result.returncode==0,'Could not run '+key)
        versions[key]=result.stdout.strip()
    backup_dir.mkdir(parents=True,exist_ok=True)
    print('Stage 138: verified successful load, reconciliation and approved evidence.',flush=True)
    print('Opening a read-only snapshot for final validation and database backup.',flush=True)
    with tempfile.TemporaryDirectory(prefix='stage138_',dir=backup_dir) as tmp:
        folder=Path(tmp);snapshot_file=folder/'snapshot.txt';candidate=folder/'snapshot.dump'
        redirect=snapshot_file.as_posix()
        require("'" not in redirect and '\n' not in redirect and '\r' not in redirect,'Unsafe snapshot path')
        # Keep the exporting transaction open until all importing transactions
        # and pg_dump have completed. Redirect the export to a closed file
        # rather than depending on stdout pipe buffering on Windows.
        holder=subprocess.Popen(psql,env=env,stdin=subprocess.PIPE,encoding='utf-8')
        try:
            holder.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
                               "SET LOCAL idle_in_transaction_session_timeout=0;\n"
                               "SET LOCAL statement_timeout=0;\n"
                               "\\o '"+redirect+"'\n"
                               "SELECT pg_export_snapshot();\n\\o\n")
            holder.stdin.flush()
            deadline=time.monotonic()+60
            snapshot=''
            while time.monotonic()<deadline:
                require(holder.poll() is None,'Snapshot session exited')
                if snapshot_file.exists():
                    snapshot=snapshot_file.read_text(encoding='utf-8').strip()
                    if re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+',snapshot):
                        break
                time.sleep(.2)
            require(re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+',snapshot) is not None,'Snapshot export timed out')
            def snapshot_query(sql):
                return json.loads(run_query(import_snapshot(sql,snapshot)),parse_float=Decimal)
            live_catalog=snapshot_query(catalog.SQL)
            errors,catalog_counts=catalog.compare(dict(schema,database=TARGET),live_catalog)
            residual=[e for e in errors if not loader.classify_equivalent_catalog_difference(e)]
            require(not residual and catalog_counts==q['catalog_checks'],'Live schema differs: '+json.dumps(residual[:10]))
            print('Rechecking financial controls in the backup snapshot...',flush=True)
            live=snapshot_query(recon.make_sql(tables))
            details=recon.reconcile(live,m,evidence,f,bank,review,paths)
            require(not details['differences'],'Fresh financial reconciliation failed: '+json.dumps(details['differences'][:10]))
            require(details['check_counts']==q['check_counts'] and live['row_counts']==expected and details['sql_violations']==q['sql_violations'],'Fresh reconciliation coverage differs')
            for group in ('financial_statements_gbp','cash_flow_statement_gbp','capital_and_inventory'):
                require(set(details[group])==set(q[group]),'Metric coverage changed: '+group)
                for k,val in details[group].items():
                    require(Decimal(val)==Decimal(q[group][k]),'Stage 137 financial result changed: '+k)
            print('All reconciliation controls passed in the exported snapshot.',flush=True)
            require(holder.poll() is None,'Snapshot connection was lost before backup')
            print('Creating PostgreSQL custom-format backup (no restore or database modification)...',flush=True)
            proc=subprocess.run([a.pg_dump,'-w',*conn,'-Fc','--snapshot='+snapshot,'-f',str(candidate)],env=env)
            require(proc.returncode==0 and candidate.is_file() and candidate.stat().st_size>0,'pg_dump failed')
        finally:
            # Closing stdin ends psql and releases the read-only transaction.
            if holder.poll() is None:
                try:
                    holder.stdin.write('ROLLBACK;\n\\q\n');holder.stdin.flush()
                except (BrokenPipeError,OSError):
                    pass
            holder.stdin.close()
            try:
                holder.wait(timeout=15)
            except subprocess.TimeoutExpired:
                holder.terminate();holder.wait()
        print('Verifying archive table coverage and readability...',flush=True)
        proc=subprocess.run([a.pg_restore,'--list',str(candidate)],env=env,stdout=subprocess.PIPE,encoding='utf-8')
        require(proc.returncode==0,'pg_restore TOC inspection failed')
        archive=archive_tables(proc.stdout)
        require(len(archive)==53 and set(archive)==set(expected),'Backup TABLE DATA coverage mismatch')
        # Read and decompress the complete archive to the operating system's
        # null device. No -d argument: SQL is generated but never executed.
        proc=subprocess.run([a.pg_restore,'--no-owner','--no-privileges','--file',os.devnull,str(candidate)],env=env)
        require(proc.returncode==0,'Backup archive content read failed')
        digest=sha(candidate);size=candidate.stat().st_size
        require(all(sha(path)==h for path,h in hashes.items()),'Input evidence changed during freeze')
        # Exclusive creation: never overwrite an older frozen dataset.
        try:
            with candidate.open('rb') as src,backup.open('xb') as dst:
                shutil.copyfileobj(src,dst,1024*1024)
        except FileExistsError:
            raise RuntimeError('Freeze backup already exists; will not overwrite')
        require(backup.stat().st_size==size and sha(backup)==digest,'Saved archive checksum mismatch; do not retry blindly')
    result=dict(
        validation_pass=True,profile='learning',database=TARGET,certified=True,
        learning_dataset_certified=True,phase2_complete=True,learning_analysis_ready=True,
        learning_generation_ready=True,load_ready=True,database_loaded=True,
        reconciliation_complete=True,budget_status='DRAFT',budget_workflow_approved=False,
        canonical_manifest_sha256=hashes[mp],assembly_report_sha256=hashes[gp],
        structural_validation_sha256=hashes[vp],load_report_sha256=hashes[lp],
        reconciliation_report_sha256=hashes[qp],business_approval_sha256=hashes[bp],
        financial_validation_sha256=hashes[fp],schema_sha256=hashes[sp],
        table_count=53,total_rows=EXPECTED_ROWS,core_row_counts=expected,
        catalog_checks=catalog_counts,unresolved_catalog_differences=0,
        difference_count=0,check_counts=details['check_counts'],
        checks_total=sum(details['check_counts'].values()),
        monthly_periods=details['monthly_periods'],annual_years=details['annual_years'],
        budget_rows_checked=details['budget_rows_checked'],trial_balance_accounts=details['trial_balance_accounts'],
        financial_statements_gbp=details['financial_statements_gbp'],
        cash_flow_statement_gbp=details['cash_flow_statement_gbp'],
        capital_and_inventory=details['capital_and_inventory'],sql_violations=details['sql_violations'],
        backup_path=str(backup.relative_to(root)),backup_bytes=size,backup_sha256=digest,
        backup_table_count=len(archive),backup_archive_readable=True,backup_restore_tested=False,
        backup_snapshot_financial_reconciliation=True,tool_versions=versions,
        certified_at_utc=datetime.now(timezone.utc).isoformat(),
        source_evidence_sha256={str(path.relative_to(root)):h for path,h in hashes.items()},
        freeze_policy='Logical dataset freeze: use SELECT queries on this database; preserve the SHA256-verified backup, canonical CSVs and reports. Execute write exercises in an isolated copy. No source or database permissions changed.',
        scope='Synthetic learning dataset only. Stage 136 exact source comparison followed by Stage 137 and same-snapshot financial reconciliation, schema and counts. Archive read/decompression verified but not restored into another database. Same-count changes outside rechecked financial controls are not independently compared to CSVs again. Monthly party controls are aggregate; no production, audit or tax-compliance certification.')
    with out.open('x',encoding='utf-8') as file:
        json.dump(result,file,indent=2,default=str);file.write('\n')
    console={k:v for k,v in result.items() if k not in ('core_row_counts','source_evidence_sha256')}
    print(json.dumps(console,indent=2,default=str))
    print('Backup:',backup)
    print('Report:',out)
    print('PHASE 2 COMPLETE: certified learning database ready for read-only SQL analytics.')


if __name__=='__main__':
    try:
        main()
    except (RuntimeError,OSError,ValueError,KeyError,ArithmeticError,subprocess.SubprocessError) as e:
        raise SystemExit('BLOCKED: '+str(e))
