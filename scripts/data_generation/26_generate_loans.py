"""Generate fixed-rate equal-principal term loans."""
import calendar
from generators.common import rng, rounded, provenance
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
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers bank_reconciliations fixed_assets'.split()
def build(cfg,m):
    r=rng(cfg['seed'],'loans-v1'); start=date.fromisoformat(cfg['start_date']); end=date.fromisoformat(cfg['end_date']); n=cfg['targets']['loans']
    accounts={a['account_code']:a['account_id'] for a in m['accounts']}; codes={v:k for k,v in accounts.items()}; periods={p['start_date'][:7]:p['fiscal_period_id'] for p in m['fiscal_periods']}
    banks=[b for b in m['bank_accounts'] if b['currency_code']=='GBP' and str(b['is_active']).lower() in ('true','1')]; require(banks and n>0,'Missing loan inputs')
    loans=[]; schedules=[]; tx=[]; events=[]; batch=cfg['profile']+'-loans-v1'; drawn=repaid=interest=paid=D(0); future_principal=future_interest=D(0); cash=defaultdict(lambda:D(0))
    def month_end(day,offset):
        y,mo=divmod(day.year*12+day.month-1+offset,12); mo+=1; return date(y,mo,calendar.monthrange(y,mo)[1])
    def emit(a,b,day,kind,amount,s=None):
        k=len(tx)+1; principal=amount if kind=='DRAWDOWN' else -amount if kind=='PRINCIPAL_REPAYMENT' else D(0); payable=amount if kind=='INTEREST_ACCRUAL' else -amount if kind=='INTEREST_PAYMENT' else D(0); movement=principal if principal else -amount if kind=='INTEREST_PAYMENT' else D(0)
        tx.append(dict(loan_transaction_id=k,transaction_reference=f'LT-{k:09}',payment_group_reference=f'LP-{s}' if s else None,loan_id=a['loan_id'],schedule_id=s,fiscal_period_id=periods[day.isoformat()[:7]],transaction_date=day,transaction_type=kind,transaction_status='DRAFT',bank_account_id=b['bank_account_id'] if movement else None,currency_code='GBP',principal_change=principal,interest_payable_change=payable,interest_expense_amount=amount if kind=='INTEREST_ACCRUAL' else D(0),fee_expense_amount=D(0),cash_amount=movement,**provenance('SYNTHETIC',batch)))
        bankcode=codes[b['account_id']]; debit,credit={'DRAWDOWN':(bankcode,'2700'),'PRINCIPAL_REPAYMENT':('2700',bankcode),'INTEREST_ACCRUAL':('7200','2800'),'INTEREST_PAYMENT':('2800',bankcode)}[kind]
        events.append(dict(posting_event_key=f'LOAN:{k}',event_type=kind,loan_transaction_id=k,loan_id=a['loan_id'],posting_date=day,branch_id=a['branch_id'],bank_account_id=b['bank_account_id'] if movement else '',debit_account_code=debit,credit_account_code=credit,amount_gbp=amount)); cash[b['bank_account_id']]+=movement
    for i in range(n):
        b=r.choice(banks); day=month_end(start,r.randrange(12,60)); require(start<=day<=end,'Loan date outside profile'); term=r.choice([36,48,60]); amount=D(r.randint(5,20)*1000); rate=D(r.randint(4,8)); a=dict(loan_id=i+1,loan_reference=f'LN-{i+1:06}',loan_name=f'Term financing {i+1}',lender_name='Synthetic Commercial Bank',loan_type='TERM',loan_purpose='Working capital and equipment',branch_id=b['branch_id'],bank_account_id=b['bank_account_id'],loan_liability_account_id=accounts['2700'],interest_expense_account_id=accounts['7200'],interest_payable_account_id=accounts['2800'],currency_code='GBP',approved_principal=amount,contract_date=day,drawdown_start_date=day,first_repayment_date=month_end(day,1),maturity_date=month_end(day,term),interest_rate_type='FIXED',annual_interest_rate_pct=rate,repayment_method='EQUAL_PRINCIPAL',repayment_frequency='MONTHLY',term_months=term,loan_status='ACTIVE',**provenance('SYNTHETIC',batch)); loans.append(a); emit(a,b,day,'DRAWDOWN',amount); drawn+=amount; balance=amount; prev=day; installment=rounded(amount/term)
        for j in range(1,term+1):
            due=month_end(day,j); principal=balance if j==term else min(balance,installment); charge=rounded(balance*rate/1200); sid=len(schedules)+1
            schedules.append(dict(schedule_id=sid,loan_id=a['loan_id'],version_effective_date=day,installment_number=j,due_date=due,interest_period_start=prev,interest_period_end=due,currency_code='GBP',opening_principal=balance,applied_interest_rate_pct=rate,scheduled_principal=principal,scheduled_interest=charge,closing_principal=balance-principal,schedule_status='SCHEDULED'))
            if due<=end:
                if charge:emit(a,b,due,'INTEREST_ACCRUAL',charge,sid);emit(a,b,due,'INTEREST_PAYMENT',charge,sid);interest+=charge;paid+=charge
                emit(a,b,due,'PRINCIPAL_REPAYMENT',principal,sid);repaid+=principal
            else:future_principal+=principal;future_interest+=charge
            balance-=principal;prev=due
        require(balance==0,'Schedule does not amortise')
    require(drawn-repaid==future_principal and interest==paid and sum(cash.values(),D(0))==drawn-repaid-paid,'Loan reconciliation failed')
    return dict(loans=loans,loan_repayment_schedules=schedules,loan_transactions=tx),events,dict(drawdown_gbp=str(drawn),principal_repaid_gbp=str(repaid),outstanding_principal_gbp=str(drawn-repaid),interest_expense_gbp=str(interest),interest_paid_gbp=str(paid),interest_payable_gbp=str(interest-paid),future_scheduled_interest_gbp=str(future_interest),net_cash_gbp=str(sum(cash.values(),D(0))),net_cash_by_bank_gbp={k:str(v) for k,v in cash.items()},difference_gbp='0.00')
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'loans';require(not out.exists(),'Output already exists');m={};deps={};wanted={'bank_accounts','employees','accounts','fiscal_periods'}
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
    tables,events,totals=build(cfg,m)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();counts={};hashes={}
        for name,data in tables.items():
            require(bool(data),'Empty '+name);f=stage/(name+'.csv');counts[name]=schema.write_csv(name,f,list(data[0]),data);hashes[name]=digest(f)
        f=stage/'loan_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,loan_reconciliation=totals,loan_accounting_events=len(events),loan_accounting_events_sha256=digest(f),transaction_status="DRAFT",bank_integration_pending=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09h2_{profile}_loans_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
