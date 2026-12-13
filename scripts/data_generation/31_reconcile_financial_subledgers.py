"""Independent closing-account reconstruction from canonical operational CSVs (GBP model)."""
import argparse,csv,json,hashlib
from pathlib import Path
from collections import defaultdict
from decimal import Decimal as D
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers bank_reconciliations fixed_assets loans general_ledger budgets integrated_bank_transactions integrated_bank_reconciliations'.split()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:yield from csv.DictReader(f)
def build(paths):
    def rows(t):return read(paths[t])
    def total(t,k):return sum((D(r[k]) for r in rows(t)),D(0))
    codes={r['account_id']:r['account_code'] for r in rows('accounts')}; expected=defaultdict(lambda:D(0)); actual=defaultdict(lambda:D(0))
    banks={r['bank_account_id']:codes[r['account_id']] for r in rows('bank_accounts')}
    opening=total('bank_accounts','opening_balance')
    for r in rows('bank_accounts'):expected[banks[r['bank_account_id']]]+=D(r['opening_balance'])
    for r in rows('bank_transactions'):expected[banks[r['bank_account_id']]]+=D(r['amount'])
    stock=defaultdict(lambda:[D(0),D(0)]); opening_stock=D(0)
    for r in rows('inventory_movements'):
        k=(r['product_id'],r['warehouse_id']); q=D(r['quantity_change']); v=D(r['total_cost_gbp']);stock[k][0]+=q;stock[k][1]+=v;kind=r['movement_type'];expected['1300']+=v
        if kind=='OPENING_BALANCE':opening_stock+=v
        elif kind=='PURCHASE_RECEIPT':expected['2500']-=v
        elif kind=='SALES_ISSUE':expected['5100']-=v
        else:raise ValueError('Unsupported inventory movement '+kind)
    snapshots=set()
    for r in rows('inventory_balances'):
        k=(r['product_id'],r['warehouse_id']);require(k not in snapshots and stock[k]==[D(r['quantity_on_hand']),D(r['inventory_value_gbp'])],'Inventory snapshot mismatch '+str(k));snapshots.add(k)
    require(snapshots==set(stock),'Inventory snapshot coverage mismatch')
    expected['3100']=-opening-opening_stock
    orders={r['sales_order_id']:r['order_type'] for r in rows('sales_orders')}
    for side in ('customer','supplier'):
        customer=side=='customer'; control='1200' if customer else '2100'; advance='2400' if customer else '1510'; sign=D(1) if customer else D(-1)
        outstanding={}; available={}; credits={}
        for r in rows(side+'_invoices'):
            net=D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount']);tax=D(r['tax_amount']);gross=net+tax;outstanding[r[side+'_invoice_id']]=gross;expected[control]+=sign*gross
            if customer:expected['4100' if orders[r['sales_order_id']]=='RETAIL' else '4200']-=net;expected['2200']-=tax
            else:expected['2500']+=net;expected['1400']+=tax
        for r in rows(side+'_payments'):
            v=D(r['amount']);available[r[side+'_payment_id']]=v;expected[advance]-=sign*v
        for r in rows(side+'_credit_notes'):
            net=D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount']);tax=D(r['tax_amount']);credits[r[side+'_credit_note_id']]=net+tax;expected[advance]-=sign*(net+tax)
            if customer:expected['4400']+=net;expected['2200']+=tax
            else:expected['5300']-=net;expected['1400']-=tax
        for kind,pool in [('payment',available),('credit_note',credits)]:
            for r in rows(side+'_'+kind+'_allocations'):
                require(r['allocation_type']=='APPLICATION','Unsupported allocation');v=D(r['allocated_amount']);pool[r[side+'_'+kind+'_id']]-=v;outstanding[r[side+'_invoice_id']]-=v;expected[control]-=sign*v;expected[advance]+=sign*v
        for r in rows(side+'_refunds'):
            v=D(r['amount']);pid=r[side+'_payment_id'];cid=r[side+'_credit_note_id'];require((pid not in ('','\\N'))!=(cid not in ('','\\N')),'Invalid refund source');pool,key=(available,pid) if pid not in ('','\\N') else (credits,cid);pool[key]-=v;expected[advance]+=sign*v
        require(all(v>=0 for pool in (outstanding,available,credits) for v in pool.values()),'Negative document residual '+side)
        require(expected[control]==sign*sum(outstanding.values(),D(0)) and expected[advance]==-sign*(sum(available.values(),D(0))+sum(credits.values(),D(0))),'Residual mismatch '+side)
    for r in rows('expenses'):
        net=D(r['net_amount']);tax=D(r['tax_amount']);recover=D(r['recoverable_tax_amount']);expected[codes[r['account_id']]]+=net+tax-recover;expected['1400']+=recover
        if r['payment_date'] in ('','\\N'):expected['2300']-=net+tax
    expected['1600']=total('fixed_asset_transactions','gross_cost_change_gbp');expected['1700']=-total('fixed_asset_transactions','accumulated_depreciation_change_gbp');expected['6800']=-expected['1700'];require(expected['1600']==total('fixed_assets','capitalised_cost_gbp'),'Asset cost mismatch')
    expected['2700']=-total('loan_transactions','principal_change');expected['2800']=-total('loan_transactions','interest_payable_change');expected['7200']=total('loan_transactions','interest_expense_amount');require(total('loan_transactions','fee_expense_amount')==0,'Unsupported loan fees')
    journals={r['journal_entry_id']:D(0) for r in rows('journal_entries')}; counts=defaultdict(int);dr=cr=D(0)
    for r in rows('journal_entry_lines'):
        a=D(r['debit_amount_gbp']);b=D(r['credit_amount_gbp']);require(a>=0 and b>=0 and (a>0)!=(b>0),'Invalid journal line');dr+=a;cr+=b;actual[codes[r['account_id']]]+=a-b;journals[r['journal_entry_id']]+=a-b;counts[r['journal_entry_id']]+=1
    require(all(v==0 and counts[k]>=2 for k,v in journals.items()),'Unbalanced or empty journal')
    checks=[dict(account_code=k,expected_signed_gbp=str(expected[k]),actual_signed_gbp=str(actual[k]),difference_gbp=str(actual[k]-expected[k])) for k in sorted(set(codes.values())|set(expected)|set(actual))]
    failures=[r for r in checks if D(r['difference_gbp'])!=0];return checks,dict(validation_pass=not failures,accounts_checked=len(checks),failed_accounts=len(failures),trial_balance_debit_gbp=str(dr),trial_balance_credit_gbp=str(cr),trial_balance_difference_gbp=str(dr-cr),cash_gbp=str(sum((actual[k] for k in banks.values()),D(0))),database_loaded=False,semantic_mapping_complete=False,scope='Closing account balances; not full transaction-level validation')
def main(root,profile):
    base=root/'data/generated'/profile;paths={};deps={}
    for folder in FOLDERS:
        p=base/folder/'manifest.json';m=json.loads(p.read_text(encoding='utf-8'));require(m['profile']==profile and m['validation_pass'],'Invalid manifest '+folder);require('upstream_manifest_sha256' not in m or m['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ('reference','organisation'):
            if key+'_manifest_sha256' in m:require(m[key+'_manifest_sha256']==deps[key],'Dependency mismatch '+folder)
        deps[folder]=digest(p)
        for name,h in m['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name);paths[name]=f
    checks,report=build(paths);report.update(profile=profile,upstream_manifest_sha256=deps,additional_database_records=0,account_checks=checks)
    out=root/'reports'/f'phase09j3_{profile}_financial_subledger_validation.json';out.write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2));require(report['validation_pass'],'Account reconciliation failed; inspect report')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
