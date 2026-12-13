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
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions'.split()
def build(cfg,m,prior):
    banks={r['bank_account_id']:r for r in m['bank_accounts']}; accounts={r['account_id']:r['account_code'] for r in m['accounts']}; employees=defaultdict(list)
    for e in m['employees']:employees[e['branch_id']].append(e['employee_id'])
    balances={k:D(b['opening_balance']) for k,b in banks.items()}; minimum=balances.copy(); opening=sum(balances.values(),D(0)); rows=[dict(r) for r in m['bank_transactions']]; old_count=len(rows); ids={int(r['bank_transaction_id']) for r in rows}; require(len(ids)==old_count,'Duplicate bank transaction IDs'); next_id=max(ids,default=0)+1
    start=date.fromisoformat(cfg['start_date']); end=date.fromisoformat(cfg['end_date']); rng=random.Random(str(cfg['seed'])+':bank-transfers-v1'); n=cfg['targets']['bank_transfers']; require(n>0,'Positive transfer target required'); days=sorted(start+timedelta(days=rng.randrange((end-start).days+1)) for _ in range(n)); schedule=defaultdict(int)
    for day in days:schedule[day.isoformat()]+=1
    by_day=defaultdict(list)
    for r in rows:by_day[r['transaction_date']].append(r)
    transfers=[]; events=[]; external=defaultdict(lambda:D(0)); movement=defaultdict(lambda:D(0)); eligible=sorted(k for k,b in banks.items() if b['currency_code']=='GBP' and str(b['is_active']).lower() in ('true','1') and b['opening_balance_date']<=start.isoformat() and b.get('closed_date',r'\N') in ('',r'\N',None)); require(len(eligible)>=2,'Need two active GBP accounts')
    for day in sorted(set(by_day)|set(schedule)):
        for r in sorted(by_day[day],key=lambda r:int(r['bank_transaction_id'])):
            k=r['bank_account_id']; v=D(r['amount']); balances[k]+=v;external[k]+=v;minimum[k]=min(minimum[k],balances[k]);r['statement_balance']=balances[k]
        for _ in range(schedule[day]):
            src=max(eligible,key=lambda k:(balances[k],k)); dst=min((k for k in eligible if k!=src),key=lambda k:(balances[k],k)); gap=balances[src]-balances[dst]; cap=min(D(5000),balances[src]-D(10000),max(D(100),gap/2)); require(cap>=100,'Insufficient liquidity for transfer'); amount=min(D(rng.randrange(100,5001)),cap.quantize(D('.01'),rounding='ROUND_DOWN')); i=len(transfers)+1; ref=f'BANK-TRANSFER:{i}'; staff=employees[banks[src]['branch_id']]; require(len(staff)>=2,'Need distinct transfer approver'); requester,approver=staff[:2]; leg_ids=[]
            for k,v,suffix in [(src,-amount,'OUT'),(dst,amount,'IN')]:
                balances[k]+=v;movement[k]+=v;minimum[k]=min(minimum[k],balances[k]); leg_ids.append(next_id); legref=ref+'-'+suffix; rows.append(dict(bank_transaction_id=next_id,bank_account_id=k,transaction_reference=legref,statement_reference=f'SYN-{k}-{day[:4]}{day[5:7]}',transaction_date=day,value_date=day,transaction_type='TRANSFER_'+suffix,description='Synthetic internal transfer',amount=v,currency_code='GBP',exchange_rate_to_gbp=D(1),statement_balance=balances[k],external_reference=ref,import_batch_id=cfg['profile']+'-transfer-v1',data_origin='SYNTHETIC',source_record_id=legref,generation_batch_id=cfg['profile']+'-transfer-v1'));next_id+=1
            stamp=day+'T23:00:00+00:00'; transfers.append(dict(bank_transfer_id=i,transfer_reference=ref,from_bank_account_id=src,to_bank_account_id=dst,transfer_date=day,from_currency_code='GBP',to_currency_code='GBP',amount_sent=amount,amount_received=amount,transfer_exchange_rate=D(1),sent_value_gbp=amount,received_value_gbp=amount,transfer_fee=D(0),fee_value_gbp=D(0),transfer_status='COMPLETED',outgoing_bank_transaction_id=leg_ids[0],incoming_bank_transaction_id=leg_ids[1],requested_by_employee_id=requester,approved_by_employee_id=approver,posted_at=stamp,completed_at=stamp,notes='Synthetic fee-free GBP transfer'));events.append(dict(posting_event_key=ref,bank_transfer_id=i,posting_date=day,from_bank_account_id=src,to_bank_account_id=dst,from_branch_id=banks[src]['branch_id'],to_branch_id=banks[dst]['branch_id'],debit_account_code=accounts[banks[dst]['account_id']],credit_account_code=accounts[banks[src]['account_id']],amount_gbp=amount))
    closing=sum(balances.values(),D(0)); require(closing==D(prior['closing_gbp']) and sum(movement.values(),D(0))==0,'Cash conservation failure'); require(all(v>=0 for v in minimum.values()),'Negative historical balance'); require(len(rows)==old_count+2*n,'Leg count mismatch')
    for k in banks:require(D(banks[k]['opening_balance'])+external[k]==D(prior['accounts'][k]['closing_gbp']) and balances[k]==D(prior['accounts'][k]['closing_gbp'])+movement[k],'Account reconciliation failed')
    rows.sort(key=lambda r:(r['transaction_date'],int(r['bank_transaction_id'])))
    return rows,transfers,events,dict(opening_gbp=str(opening),closing_gbp=str(closing),difference_gbp='0.00',transfer_value_gbp=str(sum((r['amount_sent'] for r in transfers),D(0))),original_bank_transactions=old_count,additional_bank_transactions=2*n,accounts={k:dict(closing_gbp=str(v),minimum_gbp=str(minimum[k]),net_transfer_gbp=str(movement[k])) for k,v in balances.items()},negative_balance_accounts=[])
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'bank_transfers';require(not out.exists(),'Output already exists');m={};deps={};wanted={'bank_accounts','accounts','employees','bank_transactions'}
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
    rows,transfers,events,totals=build(cfg,m,a['bank_reconciliation'])
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();counts={};hashes={}
        for name,data in [('bank_transactions',rows),('bank_transfers',transfers)]:
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(data[0]),data);hashes[name]=digest(f)
        f=stage/'bank_transfer_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),net_new_rows=len(transfers)*3,sha256=hashes,upstream_manifest_sha256=deps,transfer_reconciliation=totals,bank_transfer_accounting_events=len(events),bank_transfer_accounting_events_sha256=digest(f),supersedes_bank_transactions=True,transfer_status='COMPLETED',database_loaded=False,semantic_mapping_complete=False);(stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09g3_{profile}_bank_transfers_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
