"""Synthetic operating expense sample, not a complete payroll ledger."""
import argparse,csv,json,hashlib,tempfile,os
from collections import defaultdict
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
def active(v):return str(v).lower() in ('true','1')

def build(cfg,m,revenue):
    r=rng(cfg['seed'],'expenses-v1'); start=date.fromisoformat(cfg['start_date']); end=date.fromisoformat(cfg['end_date']); n=cfg['targets']['expenses']; nc=cfg['targets']['expense_categories']; require(n>=6 and nc>=12 and revenue>0,'Invalid expense targets or revenue')
    accounts={a['account_code']:a for a in m['accounts']}; codes=['6100','6200','6300','6400','6500','6600']; names=['Personnel','Rent and premises','Marketing','Technology','Logistics','Administration']; children=[['Staff training','Recruitment','Staff welfare','Protective clothing','Travel allowance','Occupational health','Temporary staffing','Professional development'],['Premises rent','Storage rental','Cleaning','Utilities','Repairs','Security','Waste collection','Property services'],['Advertising','Campaign design','Printing','Market research','Promotions','Photography','Events','Digital media'],['Software subscriptions','Hosting','IT support','Telecommunications','Equipment repairs','Data services','Licences','Cybersecurity'],['Delivery services','Courier charges','Freight','Packaging','Vehicle hire','Fuel','Distribution services','Handling'],['Office supplies','Professional fees','Postage','Insurance','Audit fees','Legal services','Stationery','Business services']]; behaviours=['MIXED','FIXED','VARIABLE','FIXED','VARIABLE','MIXED']; cats=[]
    for i in range(nc):
        g=i%6; j=i//6-1; require(j<len(children[g]),'Category target too high'); a=accounts[codes[g]]; require(active(a['is_active']) and active(a['is_postable']),'Invalid expense account'); cats.append(dict(expense_category_id=i+1,category_code=f'EXP-{i+1:03}',category_name=names[g] if i<6 else children[g][j],parent_category_id=None if i<6 else g+1,default_account_id=a['account_id'],expense_type=names[g].upper().replace(' ','_'),cost_behaviour=behaviours[g],requires_approval=True,is_active=True))
    banks=defaultdict(list)
    for b in m['bank_accounts']:
        if b['currency_code']=='GBP' and active(b['is_active']):banks[b['branch_id']].append(b)
    employees=[e for e in m['employees'] if e['employment_status']=='ACTIVE' and e['branch_id'] in banks]; require(employees,'No eligible employees'); methods={x['method_code']:x['payment_method_id'] for x in m['payment_methods']}; taxes={x['tax_code']:x for x in m['tax_rates']}; bankcodes={a['account_id']:a['account_code'] for a in m['accounts']}; require('2300' in accounts and '1400' in accounts,'Missing control accounts')
    # Target sampled overhead at 30% of adjusted revenue; not actual payroll.
    budget=rounded(revenue*D('.30')); weights=[r.randint(50,150) for _ in range(n)]; remaining=budget; weightleft=sum(weights); days=sorted(start+timedelta(days=r.randrange((end-start).days+1)) for _ in range(n)); rows=[]; events=[]; cost=vat=paid=accrued=D(0)
    def event(key,kind,dt,row,dr,cr,amount,bank=''):
        if amount:events.append(dict(posting_event_key=f'EXPENSE:{key}:{kind}',event_type=kind,expense_id=key,posting_date=dt,branch_id=row['branch_id'],department_id=row['department_id'],bank_account_id=bank,debit_account_code=dr,credit_account_code=cr,amount_gbp=amount))
    for i,day in enumerate(days):
        key=i+1; c=cats[6+i%(nc-6)]; g=(c['expense_category_id']-1)%6; e=r.choice(employees); b=r.choice(banks[e['branch_id']]); amount=remaining if key==n else rounded(remaining*weights[i]/weightleft); remaining-=amount;weightleft-=weights[i];require(amount>0,'Expense budget too small for target count'); tax=taxes['VAT_STANDARD'] if g in (2,3,4,5) else None; t=rounded(amount*D(tax['tax_rate'])/100) if tax else D('0.00'); gross=amount+t; dt=day+timedelta(days=r.choice([0,0,7,30])); dt=dt if dt<=end and r.random()>=.05 else None
        row=dict(expense_id=key,expense_reference=f'EXP-{key:09}',expense_category_id=c['expense_category_id'],account_id=c['default_account_id'],branch_id=e['branch_id'],department_id=e['department_id'],employee_id=e['employee_id'],expense_date=day,payment_date=dt,expense_description=c['category_name']+' — synthetic operating cost',expense_status='DRAFT',payment_method_id=methods['BANK_TRANSFER'] if dt else None,bank_account_id=b['bank_account_id'] if dt else None,currency_code='GBP',exchange_rate_to_gbp=D(1),net_amount=amount,tax_rate_id=tax['tax_rate_id'] if tax else None,tax_amount=t,recoverable_tax_amount=t,receipt_reference=f'REC-EXP-{key:09}',**provenance('SYNTHETIC',cfg['profile']+'-expenses-v1')); rows.append(row);cost+=amount;vat+=t
        event(key,'RECOGNITION_NET',day,row,codes[g],'2300',amount);event(key,'RECOGNITION_VAT',day,row,'1400','2300',t)
        if dt:paid+=gross;event(key,'SETTLEMENT',dt,row,'2300',bankcodes[b['account_id']],gross,b['bank_account_id'])
        else:accrued+=gross
    require(cost==budget and cost+vat==paid+accrued and len({x['posting_event_key'] for x in events})==len(events),'Expense reconciliation failed')
    return {'expense_categories':cats,'expenses':rows},events,{k:str(v) for k,v in dict(adjusted_revenue_gbp=revenue,recognised_cost_gbp=cost,recoverable_vat_gbp=vat,gross_expenses_gbp=cost+vat,paid_gbp=paid,accrued_gbp=accrued,difference_gbp=cost+vat-paid-accrued).items()}

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'expenses';require(not out.exists(),'Output already exists');m={};deps={};wanted={'accounts','bank_accounts','employees','payment_methods','tax_rates'}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory','customer_invoices','customer_payments','supplier_invoices','supplier_payments','credit_notes_refunds']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest');require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch')
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p)
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in wanted:m[name]=read(f)
        for name,h in a.items():
            if name.endswith('_sha256') and isinstance(h,str) and (p.parent/(name[:-7]+'.csv')).exists():require(digest(p.parent/(name[:-7]+'.csv'))==h,'Event checksum mismatch')
        if folder=='customer_invoices':revenue=D(a['invoice_reconciliation']['revenue_gbp'])
        if folder=='credit_notes_refunds':revenue-=D(a['adjustment_reconciliation']['customer']['credit_net_gbp'])
    tables,events,totals=build(cfg,m,revenue)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();counts={};hashes={}
        for name,rows in tables.items():
            f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(rows[0]),rows);hashes[name]=digest(f)
        f=stage/'expense_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,expense_reconciliation=totals,expense_accounting_events=len(events),expense_accounting_events_sha256=digest(f),expense_status='DRAFT',complete_payroll=False,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09g1_{profile}_expenses_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
