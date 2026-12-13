"""Integrate cash events, preserve existing bank IDs, reconcile daily GL cash."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path
from generators.configuration import load_config
from generators.schema_contract import Schema
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers bank_reconciliations fixed_assets loans general_ledger budgets'.split()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:yield from csv.DictReader(f)
def build(cfg,banks,rows,events,headers,lines):
    banks={b['bank_account_id']:b for b in banks}; account_bank={b['account_id']:k for k,b in banks.items()}; require(len(account_bank)==len(banks),'Duplicate bank GL account')
    rows=[dict(r) for r in rows]; old=len(rows); ids={int(r['bank_transaction_id']) for r in rows}; require(len(ids)==old and old>0,'Invalid original IDs'); fields=list(rows[0]); next_id=max(ids)+1; counts=defaultdict(int); added=defaultdict(lambda:D(0)); event_cash={}
    for e in events:
        kind=e['event_type']; k=e['bank_account_id']; key=e['posting_event_key']; amount=D(e['amount_gbp']); require(amount>0,'Nonpositive event')
        if kind in ('DEPRECIATION','INTEREST_ACCRUAL'):
            require(not k,'Noncash event has bank');continue
        require(kind in ('ACQUISITION','DRAWDOWN','PRINCIPAL_REPAYMENT','INTEREST_PAYMENT') and k in banks,'Unexpected cash event'); require(key not in event_cash,'Duplicate cash event'); day=e['posting_date']; v=amount if kind=='DRAWDOWN' else -amount; event_cash[key]=(k,day,v); added[k]+=v; counts[kind]+=1
        batch=cfg['profile']+'-integrated-bank-v1'; r=dict(bank_transaction_id=next_id,bank_account_id=k,transaction_reference=key,statement_reference=f'SYN-{k}-{day[:4]}{day[5:7]}',transaction_date=day,value_date=day,transaction_type='ASSET_ACQUISITION' if kind=='ACQUISITION' else 'LOAN_'+kind,description='Synthetic '+kind.lower(),amount=v,currency_code='GBP',exchange_rate_to_gbp=1,statement_balance=0,external_reference=key,import_batch_id=batch,data_origin='SYNTHETIC',source_record_id=key,generation_batch_id=batch);require(set(r)<=set(fields),'Unexpected bank header');rows.append({f:r.get(f) for f in fields});next_id+=1
    h={r['journal_entry_id']:r for r in headers}; gl=defaultdict(lambda:D(0)); opening_gl=defaultdict(lambda:D(0)); matched={}
    for l in lines:
        k=account_bank.get(l['account_id']);
        if k is None:continue
        require(l['bank_account_id']==k,'GL bank dimension mismatch'); j=h[l['journal_entry_id']]; v=D(l['debit_amount_gbp'])-D(l['credit_amount_gbp']); day=j['entry_date']; key=j['posting_event_key']
        if key.startswith('OPENING:'):opening_gl[k]+=v
        else:gl[k,day]+=v
        if key in event_cash:require(key not in matched,'Multiple cash lines for event');matched[key]=(k,day,v)
    require(matched==event_cash,'Asset/loan event-to-GL mismatch')
    opening={k:D(b['opening_balance']) for k,b in banks.items()};require(all(opening_gl[k]==v for k,v in opening.items()),'Opening GL mismatch'); balances=opening.copy(); minimum=opening.copy(); daily=defaultdict(lambda:D(0)); refs=set()
    rows.sort(key=lambda r:(r['transaction_date'],int(r['bank_transaction_id'])))
    for r in rows:
        k=r['bank_account_id'];day=r['transaction_date'];v=D(r['amount']);ref=(k,r['transaction_reference']);require(ref not in refs,'Duplicate bank reference');refs.add(ref);require(k in banks and r['currency_code']=='GBP' and D(r['exchange_rate_to_gbp'])==1 and v!=0 and max(cfg['start_date'],banks[k]['opening_balance_date'])<=day<=cfg['end_date'],'Invalid bank transaction');balances[k]+=v;minimum[k]=min(minimum[k],balances[k]);daily[k,day]+=v;r['statement_balance']=balances[k]
    require(all(daily[k]==gl[k] for k in set(daily)|set(gl)),'Daily bank-to-GL mismatch');require(all(v>=0 for v in minimum.values()),'Negative running bank balance')
    for r in rows:
        for f,v in r.items():
            if v==r'\N':r[f]=None
    return rows,dict(original_transactions=old,additional_transactions=len(rows)-old,additional_counts=dict(counts),opening_gbp=str(sum(opening.values())),closing_gbp=str(sum(balances.values())),net_additional_cash_gbp=str(sum(added.values())),difference_gbp='0.00',daily_gl_reconciliation=True,accounts={k:dict(closing_gbp=str(v),minimum_gbp=str(minimum[k]),additional_cash_gbp=str(added[k])) for k,v in balances.items()})
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'integrated_bank_transactions';require(not out.exists(),'Output already exists');deps={}; manifests={}
    for folder in FOLDERS:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest '+folder);require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ('reference','organisation'):
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        for name,h in a['sha256'].items():require(digest(p.parent/(name+'.csv'))==h,'Checksum mismatch '+name)
        for name,h in a.items():
            if name.endswith('_sha256') and isinstance(h,str) and (p.parent/(name[:-7]+'.csv')).exists():require(digest(p.parent/(name[:-7]+'.csv'))==h,'Event checksum mismatch '+name)
        deps[folder]=digest(p);manifests[folder]=a
    def source(folder,name):return read(base/folder/(name+'.csv'))
    from itertools import chain
    rows,totals=build(cfg,source('opening_balances','bank_accounts'),source('bank_transfers','bank_transactions'),chain(source('fixed_assets','fixed_asset_accounting_events'),source('loans','loan_accounting_events')),source('general_ledger','journal_entries'),source('general_ledger','journal_entry_lines'))
    require(D(totals['closing_gbp'])==D(manifests['general_ledger']['trial_balance']['cash_gbp']),'Closing GL mismatch')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();f=stage/'bank_transactions.csv';n=schema.write_csv('bank_transactions',f,list(rows[0]),rows);report=dict(validation_pass=True,profile=profile,rows={'bank_transactions':n},total_rows=n,sha256={'bank_transactions':digest(f)},upstream_manifest_sha256=deps,bank_reconciliation=totals,supersedes_bank_transactions=True,additional_accounting_events=0,bank_reconciliation_regeneration_pending=True,database_loaded=False,semantic_mapping_complete=False);(stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09j1_{profile}_integrated_bank_transactions_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
