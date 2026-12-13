"""Consolidate development evidence; never certify database load readiness."""
import argparse,csv,hashlib,json,os,re
from pathlib import Path
from decimal import Decimal as D

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8'))
def main(root,profile):
    reports=root/'reports'; base=root/'data/generated'/profile
    lock=reports/f'.generation_{profile}.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    out=reports/f'phase09k6_{profile}_development_readiness.json'; fingerprints={}
    def verify(p,h=None):
        actual=digest(p); require(h is None or actual==h,'Checksum mismatch: '+str(p)); fingerprints[p]=actual
    def read(p,h=None):
        verify(p,h); return load(p)
    try:
        out.unlink(missing_ok=True)
        mp=base/'canonical_dataset_manifest.json'; m=read(mp); mh=fingerprints[mp]
        require(m['validation_pass'] is True and m['profile']==profile,'Invalid manifest')
        schema=read(root/'data/data_dictionary/schema_contract.json',m['schema_sha256'])
        for folder,h in m['upstream_manifest_sha256'].items():
            p=base/folder/'manifest.json'; u=read(p,h)
            require(u['validation_pass'] is True and u['profile']==profile,'Invalid upstream manifest')
            for name,ch in u['sha256'].items():
                require(re.fullmatch('[a-z_]+',name),'Invalid CSV name'); verify(p.parent/(name+'.csv'),ch)
        names=set(); counts={}; cells=0
        for t in m['tables']:
            name=t['table']; require(name not in names,'Duplicate table'); names.add(name)
            p=root/t['path']; verify(p,t['sha256'])
            with p.open(encoding='utf-8',newline='') as f:
                r=csv.reader(f,strict=True); header=next(r); require(header==t['columns'],'Header mismatch '+name); n=0
                for row in r:
                    require(len(row)==len(header),'Width mismatch '+name); n+=1
            require(n==t['rows'],'Row count mismatch '+name); counts[name]=n; cells+=n*len(header)
        total=sum(counts.values()); require(names=={t['table_name'] for t in schema['tables']} and len(names)==m['table_count'] and total==m['total_rows'],'Dataset coverage mismatch')
        evidence={}
        def report(stage,suffix,bound=True):
            p=reports/f'phase09{stage}_{profile}_{suffix}.json'; v=read(p)
            require(v['validation_pass'] is True and v['profile']==profile,'Failed evidence '+stage)
            if bound: require(v['manifest_sha256']==mh,'Stale evidence '+stage)
            evidence[stage]={'file':p.name,'sha256':fingerprints[p],'manifest_bound':bound}; return v
        j4=report('j4','canonical_manifest_validation'); j5=report('j5','integrated_validation')
        sub=report('j3','financial_subledger_validation',False); require(fingerprints[reports/f'phase09j3_{profile}_financial_subledger_validation.json']==m['financial_validation_sha256'],'Stale subledger')
        evidence['j3']['manifest_bound']=True
        rep=report('k2','reproducibility_validation'); require(rep['financial_controls_identical'] is True and rep['baseline_files']==rep['current_files']==rep['identical_files'] and all(not rep[k] for k in ('missing_files','additional_files','changed_files','changed_or_missing_stage_reports')),'Reproducibility mismatch')
        rid=rep['run_id']; require(re.fullmatch(r'[A-Za-z0-9_-]+',rid),'Invalid run ID')
        p=reports/'pipeline_runs'/profile/rid/'pipeline_report.json'; run=read(p); require(run['validation_pass'] is True and run['status']=='PASS' and run['profile']==profile and run['run_id']==rid and run['manifest_sha256']==mh and run['stages_passed']==26,'Pipeline evidence mismatch'); evidence['k1']={'file':str(p.relative_to(reports)),'sha256':fingerprints[p],'manifest_bound':True}
        neg=report('k3','negative_testing',False); require(neg['positive_control_pass'] is True and neg['original_dataset_unchanged'] is True and neg['tests_total']==neg['tests_passed']==20 and neg['tests_failed']==0,'Negative testing failure')
        realism=report('k4','business_realism'); a=report('k5a','accounting_event_traceability'); b=report('k5b','inventory_costing_replay'); c=report('k5c','extended_financial_controls'); d=report('k5d','semantic_mapping_validation')
        for v in (j4,j5,rep,realism,run): require(v['table_count']==len(names) and v['total_rows']==total,'Evidence count mismatch')
        require(j5['primary_keys_checked']==total and j5['foreign_key_constraints']==len(m['foreign_keys']) and j5['accounts_reconciled']==sub['accounts_checked'] and sub['failed_accounts']==0,'Integrated controls mismatch')
        require(a['journal_entries_checked']==counts['journal_entries']==a['operational_events']+a['opening_journals'] and a['journal_lines_checked']==counts['journal_entry_lines'] and a['missing_events']==a['unexpected_journals']==0,'Journal coverage mismatch')
        require(b['movements_checked']==counts['inventory_movements'] and b['closing_positions']==counts['inventory_balances'] and b['inventory_events_checked']==a['event_counts']['inventory'],'Inventory coverage mismatch')
        require(D(b['opening_units'])+D(b['received_units'])-D(b['issued_units'])==D(b['closing_units']) and D(b['opening_gbp'])+D(b['receipts_gbp'])-D(b['cogs_gbp'])==D(b['closing_gbp']) and D(b['quantity_difference'])==D(b['valuation_difference_gbp'])==0,'Inventory bridge mismatch')
        s=j5['financial_statements_gbp']; require(s==run['financial_statements_gbp']==realism['financial_statements_gbp'],'Financial statement evidence mismatch')
        require(D(s['assets'])==D(s['liabilities'])+D(s['equity']) and D(s['opening_cash'])+sum(D(s[k]) for k in ('operating_cash_flow','investing_cash_flow','financing_cash_flow'))==D(s['closing_cash']) and D(s['closing_trial_balance_debit'])==D(s['closing_trial_balance_credit']),'Financial bridge mismatch')
        require(c['banking']['transactions']==c['banking']['matched_items']==counts['bank_transactions']==j5['matched_bank_transactions'] and D(c['banking']['closing_gbp'])==D(s['closing_cash']),'Bank evidence mismatch')
        for side in ('customer','supplier'):
            require(c[side]['invoices']==counts[side+'_invoices'] and c[side]['credit_notes']==counts[side+'_credit_notes'] and D(c[side]['outstanding_gbp'])==D(realism[side+'_credit']['outstanding_gbp']),'Document evidence mismatch '+side)
        require(D(c['fixed_assets']['capex_gbp'])-D(c['fixed_assets']['depreciation_gbp'])==D(c['fixed_assets']['net_book_value_gbp']) and D(c['loans']['drawdown_gbp'])-D(c['loans']['principal_repaid_gbp'])==D(c['loans']['outstanding_gbp']),'Asset or loan bridge mismatch')
        fields=sum(len(t['columns']) for t in schema['tables']); require(d['tables_checked']==len(names) and d['fields_checked']==fields and d['rows_checked']==total and d['cells_checked']==cells and sum(d['field_coverage'].values())==sum(d['original_review_status'].values())==fields,'Mapping coverage mismatch')
        detail=reports/f'phase09k5d_{profile}_field_coverage.csv'; verify(detail,d['field_coverage_sha256'])
        with detail.open(encoding='utf-8',newline='') as f: require(sum(1 for _ in csv.DictReader(f))==fields,'Field report count mismatch')
        require(all(digest(p)==h for p,h in fingerprints.items()),'Inputs changed during validation')
        result=dict(validation_pass=True,profile=profile,manifest_sha256=mh,development_validation_gate_pass=True,table_count=len(names),total_rows=total,fields_checked=fields,cells_checked=cells,evidence_reports=len(evidence),evidence=evidence,negative_tests_passed=neg['tests_passed'],negative_test_manifest_binding=False,financial_statements_gbp=s,business_realism_warnings=realism['warnings'],review_required_fields=d['original_review_status']['REVIEW_REQUIRED'],database_load_ready=False,database_loaded=False,semantic_mapping_complete=False,load_order_is_executable=False,realism_certified=False,blockers=['Resolve or explicitly accept business realism warnings before scaling','Review field semantics and controlled loading rules','Implement and test PostgreSQL loading, constraints, posting and replay','Full operational source-to-event reconstruction remains incomplete'],scope='Consolidated historical evidence and current file integrity; negative test report has no manifest fingerprint; no rerun of underlying validators or PostgreSQL execution')
        tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8'); tmp.replace(out); print(json.dumps(result,indent=2))
    finally: lock.unlink(missing_ok=True)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--profile',choices=['development'],default='development'); main(Path(__file__).resolve().parents[2],p.parse_args().profile)
