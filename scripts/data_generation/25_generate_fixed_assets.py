"""Generate cash-funded fixed assets and monthly straight-line depreciation."""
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
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers bank_reconciliations'.split()
def build(cfg,m):
    r=rng(cfg['seed'],'fixed-assets-v1'); start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);n=cfg['targets']['fixed_assets'];nc=cfg['targets']['fixed_asset_categories']
    accounts={a['account_code']:a['account_id'] for a in m['accounts']};bankcodes={v:k for k,v in accounts.items()};periods={p['start_date'][:7]:p['fiscal_period_id'] for p in m['fiscal_periods']};banks=defaultdict(list)
    for b in m['bank_accounts']:
        if b['currency_code']=='GBP' and str(b['is_active']).lower() in ('true','1'):banks[b['branch_id']].append(b)
    staff=[e for e in m['employees'] if e['employment_status']=='ACTIVE' and e['branch_id'] in banks];require(staff and n>0 and nc>0,'Missing asset inputs')
    names=['IT equipment','Warehouse equipment','Office furniture','Delivery equipment','Retail fixtures'];lives=[36,60,60,48,60];cats=[];assets=[];tx=[];events=[];gross=dep=D(0);cash=defaultdict(lambda:D(0));batch=cfg['profile']+'-assets-v1'
    for i in range(nc):
        j=i%5;cats.append(dict(asset_category_id=i+1,category_code=f'FAC-{i+1:03}',category_name=names[j]+(f' class {i//5+1}' if i>=5 else ''),asset_account_id=accounts['1600'],accumulated_depreciation_account_id=accounts['1700'],depreciation_expense_account_id=accounts['6800'],impairment_expense_account_id=accounts['6900'],accumulated_impairment_account_id=accounts['1710'],disposal_gain_account_id=accounts['7500'],disposal_loss_account_id=accounts['7600'],default_depreciation_method='STRAIGHT_LINE',default_useful_life_months=lives[j],default_residual_value_pct=D(10),capitalisation_threshold_gbp=D(100),is_depreciable=True))
    def emit(a,day,kind,amount,bank=None):
        k=len(tx)+1;acq=kind=='ACQUISITION';tx.append(dict(asset_transaction_id=k,transaction_reference=f'FAT-{k:09}',asset_id=a['asset_id'],fiscal_period_id=periods[day.isoformat()[:7]],transaction_date=day,transaction_type=kind,transaction_status='DRAFT',branch_id=a['branch_id'],department_id=a['department_id'],currency_code='GBP',transaction_amount=amount,gross_cost_change_gbp=amount if acq else D(0),accumulated_depreciation_change_gbp=D(0) if acq else amount,**provenance('SYNTHETIC',batch)))
        events.append(dict(posting_event_key=f'FIXED_ASSET:{k}',event_type=kind,asset_transaction_id=k,asset_id=a['asset_id'],posting_date=day,branch_id=a['branch_id'],department_id=a['department_id'],bank_account_id=bank['bank_account_id'] if bank else '',debit_account_code='1600' if acq else '6800',credit_account_code=bankcodes[bank['account_id']] if acq else '1700',amount_gbp=amount))
    for i in range(n):
        c=cats[i%nc];e=r.choice(staff);b=r.choice(banks[e['branch_id']]);day=start+timedelta(days=r.randrange((end-start).days+1));cost=D(r.randint(500,2000));res=rounded(cost/10);life=c['default_useful_life_months'];a=dict(asset_id=i+1,asset_code=f'FA-{i+1:09}',asset_name=c['category_name']+f' {i+1}',asset_category_id=c['asset_category_id'],branch_id=e['branch_id'],department_id=e['department_id'],responsible_employee_id=e['employee_id'],acquisition_date=day,available_for_use_date=day,currency_code='GBP',acquisition_cost=cost,capitalised_cost_gbp=cost,residual_value_gbp=res,useful_life_months=life,depreciation_method='STRAIGHT_LINE',depreciation_start_date=day,asset_status='ACTIVE',**provenance('SYNTHETIC',batch));assets.append(a);emit(a,day,'ACQUISITION',cost,b);gross+=cost;cash[b['bank_account_id']]+=cost
        remaining=cost-res; monthly=rounded(remaining/life); y,mo=day.year,day.month
        for j in range(life):
            dt=date(y,mo,calendar.monthrange(y,mo)[1]);
            if dt>end:break
            amount=remaining if j==life-1 else min(remaining,monthly)
            if amount>0:emit(a,dt,'DEPRECIATION',amount);remaining-=amount;dep+=amount
            y,mo=(y+1,1) if mo==12 else (y,mo+1)
        require(remaining>=0,'Residual floor breached')
    require(sum(cash.values(),D(0))==gross and sum((t['gross_cost_change_gbp']-t['accumulated_depreciation_change_gbp'] for t in tx),D(0))==gross-dep,'Asset reconciliation failed')
    return dict(fixed_asset_categories=cats,fixed_assets=assets,fixed_asset_transactions=tx),events,dict(capex_gbp=str(gross),depreciation_gbp=str(dep),closing_net_book_value_gbp=str(gross-dep),cash_outflow_gbp=str(gross),cash_outflow_by_bank_gbp={k:str(v) for k,v in cash.items()},difference_gbp='0.00')
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'fixed_assets';require(not out.exists(),'Output already exists');m={};deps={};wanted={'bank_accounts','employees','accounts','fiscal_periods'}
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
        f=stage/'fixed_asset_accounting_events.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            w=csv.DictWriter(stream,fieldnames=list(events[0]));w.writeheader();w.writerows(events)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,asset_reconciliation=totals,fixed_asset_accounting_events=len(events),fixed_asset_accounting_events_sha256=digest(f),transaction_status="DRAFT",bank_integration_pending=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09h1_{profile}_fixed_assets_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
