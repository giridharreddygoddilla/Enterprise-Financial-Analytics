"""Generate time-aware monthly financial plans."""
import argparse,csv,json,hashlib,tempfile,os
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
from generators.configuration import load_config
from generators.schema_contract import Schema
FOLDERS='reference organisation commercial accounting_foundation opening_balances procurement sales inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transactions bank_transfers bank_reconciliations fixed_assets loans'.split()
EVENTS=dict(zip('inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transfers fixed_assets loans'.split(),'inventory customer_invoice customer_payment supplier_invoice supplier_payment credit_refund expense bank_transfer fixed_asset loan'.split()))
def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f:
        for row in csv.DictReader(f):yield {k:None if v==r'\N' else v for k,v in row.items()}
def money(v):
    x=D(v);require(x.is_finite() and x>=0 and x==x.quantize(D('.01')) and x<D('1e16'),'Invalid amount');return x

from decimal import ROUND_HALF_UP
CODES='4100 4200 4400 5100 5300 6100 6200 6300 6400 6500 6600 6800 7200'.split()
OPEX=set(CODES[5:11])
def build(cfg,accounts,branches,depts,periods,employees,actual):
    versions=[]; rows=[]; preparer=employees[0]['employee_id']; years=sorted({int(p['fiscal_year']) for p in periods}); scale=D(cfg['targets']['sales_orders'])/D(1000)
    seeds=dict(zip(CODES,map(D,['3000','3000','20','3500','80','320','270','290','320','300','300','2400','180'])))
    grains=[]
    for b in branches:
        bid=b['branch_id']; ds=[d['department_id'] for d in depts if d['branch_id']==bid];require(ds,'Branch has no department')
        for code in CODES:
            for did in (ds+[None] if code in OPEX else [None]):grains.append((code,bid,did))
    grain_counts={c:sum(1 for g in grains if g[0]==c) for c in CODES}
    for year in years:
        for number,kind in enumerate(['ORIGINAL','REVISED','FORECAST'],1):
            vid=len(versions)+1; cutoff=f'{year-1}-12-31' if number==1 else f'{year}-06-30' if number==2 else f'{year}-09-30'; month_cut=0 if number==1 else 6 if number==2 else 9
            versions.append(dict(budget_version_id=vid,budget_version_code=f'{year}-{kind}',budget_version_name=f'{year} {kind.title()}',fiscal_year=year,version_number=number,budget_type='FORECAST' if number==3 else 'BUDGET',scenario_type='BASE',forecast_as_of_date=cutoff if number==3 else None,parent_budget_version_id=None if number==1 else vid-1,budget_status='DRAFT',currency_code='GBP',is_baseline=number==1,prepared_by_employee_id=preparer,description=f'Planning information cutoff {cutoff}; synthetic plan'))
            for code,bid,did in grains:
                key=(code,bid,did); prior=sum((actual.get((year-1,m,*key),D(0)) for m in range(1,13)),D(0)); ytd=sum((actual.get((year,m,*key),D(0)) for m in range(1,month_cut+1)),D(0)); n=grain_counts[code]
                annual=seeds[code]*scale/D(n) if year==years[0] else prior*D('1.08' if code in ('4100','4200') else '1.03')
                for p in periods:
                    if int(p['fiscal_year'])!=year:continue
                    m=int(p['period_number']); weight=D(str(cfg['assumptions']['monthly_seasonality_weights'][m-1])); denom=sum(map(lambda x:D(str(x)),cfg['assumptions']['monthly_seasonality_weights'])); amount=annual*weight/denom if code in ('4100','4200','4400','5100','5300') else annual/12; method='PRIOR_YEAR' if year!=years[0] else 'SEED_PLAN'
                    if month_cut:
                        if m<=month_cut:amount=actual.get((year,m,*key),D(0));method='ACTUAL_TO_DATE'
                        else:amount=(amount+ytd/month_cut)/2;method='BLENDED_RUN_RATE'
                    amount=amount.quantize(D('.01'),rounding=ROUND_HALF_UP)
                    rows.append(dict(budget_id=len(rows)+1,budget_version_id=vid,fiscal_period_id=p['fiscal_period_id'],account_id=accounts[code]['account_id'],branch_id=bid,department_id=did,budget_amount_gbp=amount,planning_method=method,assumption_notes=f'Information cutoff {cutoff}; natural reporting sign',created_by_employee_id=preparer))
    require(len({(r['budget_version_id'],r['fiscal_period_id'],r['account_id'],r['branch_id'],r['department_id']) for r in rows})==len(rows),'Duplicate budget grain')
    return versions,rows

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'budgets';require(not out.exists(),'Output already exists');deps={};paths={}
    for folder in FOLDERS+['general_ledger']:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest '+folder);require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p)
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name);paths[name]=f
        for name,h in a.items():
            if name.endswith('_sha256') and isinstance(h,str) and (p.parent/(name[:-7]+'.csv')).exists():require(digest(p.parent/(name[:-7]+'.csv'))==h,'Event checksum mismatch')
    accounts={r['account_code']:r for r in read(paths['accounts'])}; ids={r['account_id']:c for c,r in accounts.items()};require(all(accounts[c]['is_active'].lower()=='true' and accounts[c]['is_postable'].lower()=='true' for c in CODES),'Invalid budget account'); branches=list(read(paths['branches']));depts=list(read(paths['departments']));periods=list(read(paths['fiscal_periods']));employees=list(read(paths['employees']));headers={r['journal_entry_id']:r['entry_date'] for r in read(paths['journal_entries'])};actual=defaultdict(lambda:D(0));bids={b['branch_id'] for b in branches};dmap={d['department_id']:d['branch_id'] for d in depts}
    for l in read(paths['journal_entry_lines']):
        c=ids[l['account_id']]
        if c not in CODES:continue
        day=headers[l['journal_entry_id']];bid=l['branch_id'];did=l.get('department_id') if c in OPEX else None;require(bid in bids and (did is None or dmap[did]==bid),'Invalid actual grain');v=D(l['debit_amount_gbp'])-D(l['credit_amount_gbp']);actual[(int(day[:4]),int(day[5:7]),c,bid,did)]+= -v if c in ('4100','4200','5300') else v
    versions,rows=build(cfg,accounts,branches,depts,periods,employees,actual);data={'budget_versions':versions,'budgets':rows}
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();counts={k:schema.write_csv(k,stage/(k+'.csv'),list(v[0]),v) for k,v in data.items()};report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256={k:digest(stage/(k+'.csv')) for k in counts},upstream_manifest_sha256=deps,configured_targets={k:cfg['targets'][k] for k in counts},budget_status='DRAFT',actual_source='DRAFT_GL',budget_sign='positive revenue, costs, returns and favourable purchase variance; negative values allowed',database_loaded=False,semantic_mapping_complete=False);(stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09i2_{profile}_budgets_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
