"""Integrate source cash movements; no additional GL postings."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict
from datetime import date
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
SOURCES=[('customer_payments','customer_payment','payment_date',1),('supplier_payments','supplier_payment','payment_date',-1),('customer_refunds','customer_refund','refund_date',-1),('supplier_refunds','supplier_refund','refund_date',1),('expenses','expense','payment_date',-1)]
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses'.split()
def build(cfg,m,expected):
    banks={b['bank_account_id']:b for b in m['bank_accounts']}; require(len(banks)==len(m['bank_accounts']),'Duplicate bank IDs'); balances={k:D(b['opening_balance']) for k,b in banks.items()}; opening=sum(balances.values(),D(0)); minimum=balances.copy(); pending=[]; keys=set(); totals=defaultdict(lambda:D(0)); counts=defaultdict(int)
    for table,kind,dt,sign in SOURCES:
        for h in m[table]:
            if table=='expenses' and h[dt] in ('',r'\N',None):continue
            k=h[kind+'_id']; ref=kind.upper()+':'+k; b=banks[h['bank_account_id']]; day=date.fromisoformat(h[dt]); require(ref not in keys,'Duplicate source '+ref);keys.add(ref)
            require(b['branch_id']==h['branch_id'] and b['currency_code']==h['currency_code']=='GBP' and D(h['exchange_rate_to_gbp'])==1 and str(b['is_active']).lower() in ('true','1'),'Invalid bank linkage '+ref)
            require(cfg['start_date']<=day.isoformat()<=cfg['end_date'] and day>=date.fromisoformat(b['opening_balance_date']),'Invalid date '+ref)
            if table=='expenses':require(day>=date.fromisoformat(h['expense_date']),'Expense paid before recognition')
            v=D(h['net_amount'])+D(h['tax_amount']) if table=='expenses' else D(h['amount']);require(v>0 and v==v.quantize(D('.01')),'Invalid cash amount '+ref);v*=sign;totals[table]+=v;counts[table]+=1;pending.append((day,kind,int(k),b['bank_account_id'],ref,v))
        require(totals[table]==expected[table],'Source reconciliation failed '+table)
    rows=[]
    for i,(day,kind,k,b,ref,v) in enumerate(sorted(pending),1):
        balances[b]+=v;minimum[b]=min(minimum[b],balances[b]);rows.append(dict(bank_transaction_id=i,bank_account_id=b,transaction_reference=ref,statement_reference=f'SYN-{b}-{day:%Y%m}',transaction_date=day,value_date=day,transaction_type=kind.upper(),description='Synthetic '+kind.replace('_',' '),amount=v,currency_code='GBP',exchange_rate_to_gbp=D(1),statement_balance=balances[b],external_reference=ref,import_batch_id=cfg['profile']+'-bank-v1',data_origin='SYNTHETIC',source_record_id=ref,generation_batch_id=cfg['profile']+'-bank-v1'))
    inflow=sum((r['amount'] for r in rows if r['amount']>0),D(0));outflow=-sum((r['amount'] for r in rows if r['amount']<0),D(0));closing=sum(balances.values(),D(0));require(opening+inflow-outflow==closing,'Bank reconciliation failed');require(rows,'No bank transactions')
    return rows,dict(opening_gbp=str(opening),inflow_gbp=str(inflow),outflow_gbp=str(outflow),closing_gbp=str(closing),difference_gbp=str(opening+inflow-outflow-closing),source_totals_gbp={k:str(v) for k,v in totals.items()},source_counts=dict(counts),accounts={k:dict(closing_gbp=str(v),minimum_gbp=str(minimum[k])) for k,v in balances.items()},negative_balance_accounts=[k for k,v in minimum.items() if v<0])
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'bank_transactions';require(not out.exists(),'Output already exists');m={};deps={};expected={};wanted={'bank_accounts',*(s[0] for s in SOURCES)}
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
        if folder=='customer_payments':expected[folder]=D(a['payment_reconciliation']['received_gbp'])
        if folder=='supplier_payments':expected[folder]=-D(a['payment_reconciliation']['paid_gbp'])
        if folder=='credit_notes_refunds':
            for side,sign in [('customer',-1),('supplier',1)]:
                x=a['adjustment_reconciliation'][side];expected[side+'_refunds']=sign*(D(x['credit_refunds_gbp'])+D(x['payment_refunds_gbp']))
        if folder=='expenses':expected[folder]=-D(a['expense_reconciliation']['paid_gbp'])
    rows,totals=build(cfg,m,expected)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();f=stage/'bank_transactions.csv';n=schema.write_csv('bank_transactions',f,list(rows[0]),rows);report=dict(validation_pass=True,profile=profile,rows={'bank_transactions':n},total_rows=n,sha256={'bank_transactions':digest(f)},upstream_manifest_sha256=deps,bank_reconciliation=totals,additional_accounting_events=0,synthetic_statement_balances=True,database_loaded=False,semantic_mapping_complete=False);(stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09g2_{profile}_bank_transactions_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
