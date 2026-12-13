"""Deterministic GBP customer receipts and allocations; load parents as posted first."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict,Counter
from datetime import date,timedelta
from decimal import Decimal as D
from pathlib import Path
from generators.common import rounded,provenance,rng
from generators.configuration import load_config
from generators.schema_contract import Schema

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def require(ok,msg):
    if not ok:raise ValueError(msg)
def build(cfg,m):
    r=rng(cfg['seed'],'customer-payments-v1'); cutoff=date.fromisoformat(cfg['end_date']); customers={x['customer_id']:x for x in m['customers']}; banks=defaultdict(list); accounts={x['account_id']:x['account_code'] for x in m['accounts']}
    for b in m['bank_accounts']:
        if b['currency_code']=='GBP' and b['is_active'].lower() in ('true','1'):banks[b['branch_id']].append(dict(b,gl_code=accounts[b['account_id']]))
    methods={x['method_code']:x['payment_method_id'] for x in m['payment_methods']}; plans=[]; balances={}; total=D(0); batch=cfg['profile']+'-customer-payments-v1'
    for h in sorted(m['customer_invoices'],key=lambda x:int(x['customer_invoice_id'])):
        iid=h['customer_invoice_id']; c=customers[h['customer_id']]; day=date.fromisoformat(h['invoice_date']); due=date.fromisoformat(h['due_date']); amt=D(h['subtotal_amount'])-D(h['discount_amount'])+D(h['shipping_amount'])+D(h['tax_amount']); require(amt>0 and h['currency_code']=='GBP','Invalid invoice'); balances[iid]=amt;total+=amt
        u=r.random(); terms=int(h['payment_terms_days']); method='CARD' if not terms else 'BANK_TRANSFER'
        if not terms:
            schedule=[] if u<.02 else [(day,amt)]
        else:
            risk={'LOW':.03,'MEDIUM':.07,'HIGH':.15}.get(c['credit_risk_rating'],.07); late=cfg['assumptions']['late_credit_payment_probability'];
            if u<risk:schedule=[]
            elif u<risk+.10:schedule=[(due,rounded(amt*D('.5')))]
            elif u<risk+.20:
                half=rounded(amt*D('.5'));schedule=[(due,half),(due+timedelta(days=30),amt-half)]
            elif u<risk+.20+late:schedule=[(due+timedelta(days=r.randint(1,120)),amt)]
            else:schedule=[(max(day,due-timedelta(days=r.randint(0,10))),amt)]
        for dt,a in schedule:
            if dt<=cutoff and a>0:plans.append((dt,int(iid),h,a,a,method))
        if terms and r.random()<.04 and day<=cutoff:plans.append((day,int(iid),h,D('10.00'),D(0),'BANK_TRANSFER'))
    payments=[];alloc=[];events=[];received=applied=D(0)
    for dt,_,h,a,used,method in sorted(plans,key=lambda x:(x[0],x[1],x[4])):
        iid=h['customer_invoice_id']; pid=len(payments)+1; b=r.choice(banks[h['branch_id']]); require(used<=a and used<=balances[iid],'Overallocation');balances[iid]-=used;received+=a;applied+=used
        payments.append(dict(customer_payment_id=pid,payment_reference=f'CP-{pid:09}',customer_id=h['customer_id'],branch_id=h['branch_id'],payment_date=dt,accounting_date=dt,payment_method_id=methods[method],bank_account_id=b['bank_account_id'],currency_code='GBP',exchange_rate_to_gbp=D(1),amount=a,document_status='DRAFT',**provenance('SYNTHETIC',batch)))
        events.append(dict(posting_event_key=f'CUSTOMER_PAYMENT:{pid}',event_type='RECEIPT',customer_payment_id=pid,customer_payment_allocation_id='',customer_invoice_id='',posting_date=dt,branch_id=h['branch_id'],customer_id=h['customer_id'],bank_account_id=b['bank_account_id'],debit_account_code=b['gl_code'],credit_account_code='2400',amount_gbp=a))
        if used:
            aid=len(alloc)+1;alloc.append(dict(customer_payment_allocation_id=aid,allocation_reference=f'CPA-{aid:09}',customer_payment_id=pid,customer_invoice_id=iid,customer_id=h['customer_id'],currency_code='GBP',allocation_date=dt,allocation_type='APPLICATION',allocated_amount=used));events.append(dict(posting_event_key=f'CUSTOMER_PAYMENT_ALLOCATION:{aid}',event_type='ALLOCATION',customer_payment_id=pid,customer_payment_allocation_id=aid,customer_invoice_id=iid,posting_date=dt,branch_id=h['branch_id'],customer_id=h['customer_id'],bank_account_id='',debit_account_code='2400',credit_account_code='1200',amount_gbp=used))
    ageing=defaultdict(lambda:D(0));status=Counter()
    for h in m['customer_invoices']:
        v=balances[h['customer_invoice_id']]; original=D(h['subtotal_amount'])-D(h['discount_amount'])+D(h['shipping_amount'])+D(h['tax_amount']);status['PAID' if not v else 'UNPAID' if v==original else 'PARTIAL']+=1
        days=(cutoff-date.fromisoformat(h['due_date'])).days; bucket='CURRENT' if days<=0 else '1-30' if days<=30 else '31-60' if days<=60 else '61-90' if days<=90 else '91-180' if days<=180 else '181+';ageing[bucket]+=v
    outstanding=sum(balances.values(),D(0));require(total-applied==outstanding==sum(ageing.values()) and received>=applied,'Reconciliation failed')
    return payments,alloc,events,dict(invoiced_gbp=str(total),received_gbp=str(received),allocated_gbp=str(applied),unallocated_gbp=str(received-applied),outstanding_gbp=str(outstanding),difference_gbp=str(total-applied-outstanding),invoice_status_counts=dict(status),ageing_gbp={k:str(v) for k,v in ageing.items()})

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'customer_payments';require(not out.exists(),'Output already exists');m={};deps={};reports={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory','customer_invoices']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest');require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p);reports[folder]=a
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in ['customers','bank_accounts','payment_methods','customer_invoices','accounts']:m[name]=read(f)
        for name in ['receipt_events','fulfilment_events','inventory_accounting_events','customer_invoice_accounting_events']:
            if name+'_sha256' in a:require(digest(p.parent/(name+'.csv'))==a[name+'_sha256'],'Event checksum mismatch')
    heads,items,events,totals=build(cfg,m);require(D(totals['invoiced_gbp'])==D(reports['customer_invoices']['invoice_reconciliation']['receivable_gbp']),'Upstream invoice mismatch')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'customer_payments';stage.mkdir();counts={};hashes={}
        for name,rows in [('customer_payments',heads),('customer_payment_allocations',items)]:
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'customer_payment_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,payment_reconciliation=totals,customer_payment_accounting_events=len(events),customer_payment_accounting_events_sha256=digest(f),document_status='DRAFT',allocations_require_posted_parents=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09f2_{profile}_customer_payments_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
