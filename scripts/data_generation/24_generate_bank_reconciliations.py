"""Generate fee-free GBP transfers and canonical replacement bank ledger."""
import argparse,csv,json,hashlib,tempfile,os,random
from collections import defaultdict
from datetime import date,timedelta
from decimal import Decimal as D
from pathlib import Path
from generators.configuration import load_config
from generators.schema_contract import Schema

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def require(ok,msg):
    if not ok:raise ValueError(msg)
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers'.split()
def build(cfg,m,prior):
    banks={r['bank_account_id']:r for r in m['bank_accounts']}
    periods=sorted(m['fiscal_periods'],key=lambda r:r['start_date'])
    require(bool(periods),'No fiscal periods')
    staff=defaultdict(list)
    for e in m['employees']:staff[e['branch_id']].append(e['employee_id'])
    groups=defaultdict(list); seen=set()
    for r in m['bank_transactions']:
        k=r['bank_account_id']; i=r['bank_transaction_id']; day=r['transaction_date']
        require(k in banks and i not in seen and r['currency_code']=='GBP' and D(r['amount'])!=0,'Invalid bank transaction')
        seen.add(i);groups[k,day[:7]].append(r)
    headers=[];items=[];closing={};used=set()
    for k,b in sorted(banks.items(),key=lambda x:int(x[0])):
        require(b['currency_code']=='GBP' and b['opening_balance_date']<=periods[0]['start_date'],'Unsupported bank opening')
        require(bool(staff[b['branch_id']]),'Missing preparer')
        employee=staff[b['branch_id']][0]; balance=D(b['opening_balance']); previous=None
        for p in periods:
            start,end=p['start_date'],p['end_date']; require(start[:7]==end[:7] and (previous is None or date.fromisoformat(start)==date.fromisoformat(previous)+timedelta(days=1)),'Invalid monthly period continuity');previous=end
            opening=balance; rid=len(headers)+1
            for r in sorted(groups[k,start[:7]],key=lambda r:(r['transaction_date'],int(r['bank_transaction_id']))):
                require(start<=r['transaction_date']<=end,'Transaction outside period');balance+=D(r['amount']);require(balance==D(r['statement_balance']),'Statement running balance mismatch');used.add(r['bank_transaction_id'])
                items.append(dict(bank_reconciliation_item_id=len(items)+1,bank_reconciliation_id=rid,bank_transaction_id=r['bank_transaction_id'],item_type='BANK_ONLY',bank_amount=D(r['amount']),matching_status='UNMATCHED',exception_reason='Awaiting posted journal line matching'))
            headers.append(dict(bank_reconciliation_id=rid,reconciliation_reference=f'RECON-{k}-{start[:7]}',bank_account_id=k,fiscal_period_id=p['fiscal_period_id'],statement_start_date=start,statement_end_date=end,statement_opening_balance=opening,statement_closing_balance=balance,ledger_closing_balance=balance,reconciliation_status='DRAFT',prepared_by_employee_id=employee,prepared_at=end+'T23:59:59+00:00',notes='Provisional synthetic statement; ledger balance is a cash-ledger estimate, not verified GL'))
        require(balance==D(prior['accounts'][k]['closing_gbp']),'Closing balance mismatch');closing[k]=str(balance)
    require(used==seen,'Unassigned transactions');total=sum(map(D,closing.values()),D(0));require(total==D(prior['closing_gbp']),'Consolidated mismatch')
    return headers,items,dict(closing_gbp=str(total),accounts=closing,statement_arithmetic_difference_gbp='0.00',matched_items=0,unmatched_items=len(items),closed_reconciliations=0)
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'bank_reconciliations';require(not out.exists(),'Output already exists');m={};deps={};wanted={'bank_accounts','employees','bank_transactions','fiscal_periods'}
    for folder in FOLDERS:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest '+folder);require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p)
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in wanted:m[name]=read(f)
        for name,h in a.items():
            if name.endswith('_sha256') and isinstance(h,str) and (p.parent/(name[:-7]+'.csv')).exists():require(digest(p.parent/(name[:-7]+'.csv'))==h,'Event checksum mismatch')
    headers,items,totals=build(cfg,m,a['transfer_reconciliation'])
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();counts={};hashes={}
        for name,data in [('bank_reconciliations',headers),('bank_reconciliation_items',items)]:
            require(bool(data),'Empty '+name);f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(data[0]),data);hashes[name]=digest(f)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,reconciliation=totals,provisional=True,gl_matching_complete=False,additional_accounting_events=0,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09g4_{profile}_bank_reconciliations_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
