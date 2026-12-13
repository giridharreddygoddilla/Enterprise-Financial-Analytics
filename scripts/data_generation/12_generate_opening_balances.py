import argparse,csv,json,hashlib,tempfile,os
from pathlib import Path
from decimal import Decimal as D
from generators.configuration import load_config
from generators.schema_contract import Schema
from generators.common import rng,rounded,provenance

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def build(cfg,masters):
    t=cfg['targets']; day=cfg['start_date']; stamp=day+'T00:00:00+00:00'; r=rng(cfg['seed'],'opening'); batch=cfg['profile']+'-opening-v1'
    accounts={a['account_code']:a for a in masters['accounts']}; branches=masters['branches']; products=masters['products']; warehouses=masters['warehouses']; employees=masters['employees']; periods=[p for p in masters['fiscal_periods'] if p['start_date']<=day<=p['end_date'] and p['period_status']=='OPEN']
    if len(periods)!=1 or len(employees)<2: raise ValueError('Opening prerequisites')
    banks=[]; balances=[]; movements=[]; headers=[]; lines=[]
    def journal(code,amount,credit,**dims):
        if amount<=0: raise ValueError('Nonpositive opening amount')
        j=len(headers)+1; headers.append(dict(journal_entry_id=j,journal_reference=f'JE-OPEN-{j:09}',fiscal_period_id=int(periods[0]['fiscal_period_id']),entry_date=day,journal_type='OPENING',journal_status='DRAFT',functional_currency_code='GBP',posting_event_key=f'OPENING:{j}',description='Opening capital contribution',prepared_by_employee_id=int(employees[0]['employee_id']),is_system_generated=True))
        for n,(ac,de,cr,dim) in enumerate([(code,amount,D(0),dims),(credit,D(0),amount,{})],1):
            a=accounts[ac]
            if str(a['is_postable']).lower()!='true' or str(a['is_active']).lower()!='true': raise ValueError('Invalid posting account')
            lines.append(dict(journal_entry_line_id=len(lines)+1,journal_entry_id=j,line_number=n,account_id=int(a['account_id']),branch_id=dim.get('branch_id'),bank_account_id=dim.get('bank_account_id'),warehouse_id=dim.get('warehouse_id'),currency_code='GBP',exchange_rate_to_gbp=D(1),debit_amount=de,credit_amount=cr,debit_amount_gbp=de,credit_amount_gbp=cr))
    for i in range(1,t['bank_accounts']+1):
        b=int(branches[(i-1)%len(branches)]['branch_id']); code=f'1100-{i:04}'; cash=D(125000)
        banks.append(dict(bank_account_id=i,account_code=f'BANK-{i:04}',account_name=f'Operating bank {i}',bank_name='Fictional Enterprise Bank',account_type='CURRENT',branch_id=b,account_id=int(accounts[code]['account_id']),currency_code='GBP',opening_balance=cash,opening_balance_date=day,opened_date='2020-12-01',is_active=True))
        journal(code,cash,'3100',branch_id=b,bank_account_id=i)
    # Spread configured stock positions across warehouses; no full Cartesian materialisation.
    n=t['inventory_balances']; w=len(warehouses); p=len(products)
    if not p or not w or not p<=n<=p*w: raise ValueError('Invalid stock target')
    warehouse_totals={}
    for k in range(n):
        prod=products[k%p]; wh=warehouses[(k%p+k//p)%w]; i=k+1; pid=int(prod['product_id']); wid=int(wh['warehouse_id']); qty=D(r.randint(60,200)); val=rounded(qty*D(prod['standard_unit_cost'])); avg=rounded(val/qty,4)
        balances.append(dict(inventory_balance_id=i,product_id=pid,warehouse_id=wid,quantity_on_hand=qty,quantity_reserved=D(0),average_unit_cost_gbp=avg,inventory_value_gbp=val,reorder_level=D(prod['default_reorder_level']),reorder_quantity=D(prod['default_reorder_quantity']),safety_stock_quantity=D(0),last_movement_at=stamp))
        movements.append(dict(inventory_movement_id=i,movement_reference=f'IM-OPEN-{i:09}',product_id=pid,warehouse_id=wid,movement_type='OPENING_BALANCE',movement_date=stamp,quantity_change=qty,unit_cost_gbp=avg,total_cost_gbp=val,quantity_before=D(0),average_cost_before_gbp=D(0),average_cost_after_gbp=avg,performed_by_employee_id=int(wh['manager_id']),**provenance('SYNTHETIC',batch)))
        warehouse_totals[wid]=warehouse_totals.get(wid,D(0))+val
    for wh in warehouses:
        wid=int(wh['warehouse_id']); val=warehouse_totals.get(wid,D(0))
        if val: journal('1300',val,'3100',branch_id=int(wh['branch_id']),warehouse_id=wid)
    cash=sum(b['opening_balance'] for b in banks); stock=sum(b['inventory_value_gbp'] for b in balances); deb=sum(l['debit_amount_gbp'] for l in lines); cre=sum(l['credit_amount_gbp'] for l in lines)
    if len({(b['product_id'],b['warehouse_id']) for b in balances})!=n or stock!=sum(m['total_cost_gbp'] for m in movements) or deb!=cre or deb!=cash+stock: raise ValueError('Opening reconciliation failed')
    return dict(bank_accounts=banks,inventory_balances=balances,inventory_movements=movements,journal_entries=headers,journal_entry_lines=lines),dict(cash_gbp=str(cash),inventory_gbp=str(stock),equity_gbp=str(cre),debits_gbp=str(deb),credits_gbp=str(cre))
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json'); cfg=load_config(root,profile,schema.tables); base=root/'data/generated'/profile; out=base/'opening_balances'
    if out.exists(): raise FileExistsError(out)
    masters={}; deps={}
    for folder,names in [('reference','currencies exchange_rates tax_rates fiscal_periods payment_methods'),('organisation','branches departments employees warehouses'),('commercial','customers suppliers product_categories products'),('accounting_foundation','accounts')]:
        p=base/folder/'manifest.json'; m=json.loads(p.read_text(encoding='utf-8')); deps[folder]=digest(p)
        if m['profile']!=profile or not m['validation_pass'] or set(m['sha256'])!=set(names.split()): raise ValueError('Invalid manifest')
        for name,h in m['sha256'].items():
            f=p.parent/(name+'.csv')
            if digest(f)!=h: raise ValueError('Checksum mismatch '+name)
            if name in ('accounts','branches','products','warehouses','employees','fiscal_periods'): masters[name]=read(f)
        for key in ('reference','organisation'):
            if key!=folder and key in deps and folder!='accounting_foundation' and m.get(key+'_manifest_sha256')!=deps[key]: raise ValueError('Dependency chain mismatch')
        if folder=='accounting_foundation' and m['upstream_manifest_sha256']!={k:v for k,v in deps.items() if k!=folder}: raise ValueError('Accounting dependency mismatch')
    rows,totals=build(cfg,masters)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'opening_balances'; stage.mkdir(); counts={}; hashes={}
        for name,records in rows.items():
            f=stage/(name+'.csv'); counts[name]=schema.write_csv(name,f,list(records[0]),records); hashes[name]=digest(f)
        report=dict(validation_pass=True,profile=profile,rows=counts,total_rows=sum(counts.values()),sha256=hashes,upstream_manifest_sha256=deps,opening_reconciliation=totals,journal_status='DRAFT',inventory_balances_are_snapshots=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); os.rename(stage,out)
    (root/'reports'/f'phase09e2_{profile}_opening_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development','learning','advanced'],default='development'); main(Path(__file__).resolve().parents[2],p.parse_args().profile)
