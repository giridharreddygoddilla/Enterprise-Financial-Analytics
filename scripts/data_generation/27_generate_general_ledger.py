"""Consolidate verified accounting event files into draft GBP journals."""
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

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json');cfg=load_config(root,profile,schema.tables);base=root/'data/generated'/profile;out=base/'general_ledger';require(not out.exists(),'Output already exists')
    deps={}; manifests={}; paths={}; wanted={'accounts','employees','fiscal_periods','bank_accounts','journal_entries','journal_entry_lines','departments','branches','customers','suppliers','products','warehouses'}
    for folder in FOLDERS:
        p=base/folder/'manifest.json';a=json.loads(p.read_text(encoding='utf-8'));require(a['profile']==profile and a['validation_pass'],'Invalid manifest '+folder);require('upstream_manifest_sha256' not in a or a['upstream_manifest_sha256']==deps,'Dependency mismatch '+folder)
        for key in ['reference','organisation']:
            if key+'_manifest_sha256' in a:require(a[key+'_manifest_sha256']==deps[key],'Dependency mismatch')
        deps[folder]=digest(p);manifests[folder]=a
        for name,h in a['sha256'].items():
            f=p.parent/(name+'.csv');require(digest(f)==h,'Checksum mismatch '+name)
            if name in wanted:paths[name]=f
        for name,h in a.items():
            if name.endswith('_sha256') and isinstance(h,str) and (p.parent/(name[:-7]+'.csv')).exists():require(digest(p.parent/(name[:-7]+'.csv'))==h,'Event checksum mismatch')
    accounts={a['account_code']:a for a in read(paths['accounts'])};byid={a['account_id']:a for a in accounts.values()};banks={b['bank_account_id']:b for b in read(paths['bank_accounts'])};bankcodes={byid[b['account_id']]['account_code']:b for b in banks.values()};periods=list(read(paths['fiscal_periods']));employees=list(read(paths['employees'])); preparer=employees[0]['employee_id']
    dims={'branch_id':'branches','department_id':'departments','customer_id':'customers','supplier_id':'suppliers','product_id':'products','warehouse_id':'warehouses','bank_account_id':'bank_accounts'}; ids={k:{r[k]:r for r in read(paths[t])} for k,t in dims.items()}
    headers=list(read(paths['journal_entries']));opening_lines=list(read(paths['journal_entry_lines']));hf=list(headers[0])+['source_type','source_id'];lf=list(opening_lines[0])+['department_id','customer_id','supplier_id','product_id','cash_flow_category','line_description'];hf=list(dict.fromkeys(hf));lf=list(dict.fromkeys(lf));keys={h['posting_event_key'] for h in headers}; balances=defaultdict(lambda:D(0));turnover=defaultdict(lambda:[D(0),D(0)]); counts={};j=len(headers);lineid=len(opening_lines)
    def period(day):
        p=[p for p in periods if p['start_date']<=day<=p['end_date'] and p['period_status']=='OPEN'];require(len(p)==1 and cfg['start_date']<=day<=cfg['end_date'],'Invalid period '+day);return p[0]['fiscal_period_id']
    def validate_line(l):
        a=byid[str(l['account_id'])];require(a['is_active'].lower()=='true' and a['is_postable'].lower()=='true','Invalid account');dr=money(l['debit_amount_gbp']);cr=money(l['credit_amount_gbp']);require((dr>0)!=(cr>0) and dr==D(l['debit_amount']) and cr==D(l['credit_amount']),'Invalid line');
        for k in dims:
            if l.get(k):require(str(l[k]) in ids[k],'Invalid dimension '+k)
        if l.get('bank_account_id'):require(banks[str(l['bank_account_id'])]['account_id']==str(l['account_id']),'Bank/account mismatch')
        if l.get('department_id'):require(ids['department_id'][str(l['department_id'])]['branch_id']==str(l['branch_id']),'Department/branch mismatch')
        code=a['account_code'];balances[code]+=dr-cr;turnover[code][0]+=dr;turnover[code][1]+=cr
        return dr-cr
    opening_net=defaultdict(lambda:D(0))
    for l in opening_lines:opening_net[l['journal_entry_id']]+=validate_line(l)
    require(set(opening_net)=={h['journal_entry_id'] for h in headers} and all(v==0 for v in opening_net.values()),'Opening journals unbalanced')
    def pad(row,fields):return {k:row.get(k) for k in fields}
    def generate():
        nonlocal j,lineid
        for folder,prefix in EVENTS.items():
            name=prefix+'_accounting_events';p=base/folder/(name+'.csv');a=manifests[folder];require(digest(p)==a[name+'_sha256'],'Event checksum mismatch');n=0
            for e in read(p):
                key=e['posting_event_key'];require(key not in keys,'Duplicate event '+key);keys.add(key);n+=1;j+=1;day=e['posting_date'];kind=e.get('event_type') or prefix.upper();source=prefix.upper();sid=next((e[k] for k in ('inventory_movement_id','customer_payment_allocation_id','supplier_payment_allocation_id','customer_invoice_id','supplier_invoice_id','customer_payment_id','supplier_payment_id','source_id','expense_id','bank_transfer_id','asset_transaction_id','loan_transaction_id') if e.get(k)),None);require(sid and int(sid)>0,'Missing source ID')
                if folder=='credit_notes_refunds':source=e['party_type'].upper()+'_'+kind
                elif folder in ('customer_payments','supplier_payments') and kind=='ALLOCATION':source=prefix.upper()+'_ALLOCATION'
                elif folder=='inventory':source='INVENTORY_MOVEMENT'
                elif folder=='fixed_assets':source='FIXED_ASSET_TRANSACTION'
                elif folder=='loans':source='LOAN_TRANSACTION'
                require(len(source)<=30,'Source type too long')
                h=dict(journal_entry_id=j,journal_reference=f'JE-OPS-{j:09}',fiscal_period_id=period(day),entry_date=day,journal_type='SYSTEM',journal_status='DRAFT',functional_currency_code='GBP',posting_event_key=key,description=key,prepared_by_employee_id=preparer,is_system_generated=True,source_type=source,source_id=sid)
                if folder=='customer_invoices':pairs=[(e['receivable_account_code'],money(e['receivable_gbp']),0),(e['revenue_account_code'],0,money(e['revenue_gbp'])),(e['vat_account_code'],0,money(e['vat_gbp']))]
                elif folder=='supplier_invoices':pairs=[(e['grni_account_code'],money(e['grni_gbp']),0),(e['vat_account_code'],money(e['vat_gbp']),0),(e['payable_account_code'],0,money(e['payable_gbp']))]
                else:
                    amount=money(e['amount_gbp']);pairs=[(e['debit_account_code'],amount,0),(e['credit_account_code'],0,amount)]
                lines=[];net=D(0)
                for code,dr,cr in pairs:
                    if not(dr or cr):continue
                    lineid+=1;dim={k:e.get(k) or None for k in dims};dim['bank_account_id']=None
                    if e.get('party_type'):dim[e['party_type']+'_id']=e['party_id']
                    category=None
                    if code in bankcodes:
                        b=bankcodes[code];dim['bank_account_id']=b['bank_account_id'];dim['branch_id']=b['branch_id'];require(folder=='bank_transfers' or e.get('bank_account_id')==b['bank_account_id'],'Event bank mismatch');category='INVESTING' if folder=='fixed_assets' else 'FINANCING' if folder=='loans' else 'INTERNAL_TRANSFER' if folder=='bank_transfers' else 'OPERATING'
                    l=dict(journal_entry_line_id=lineid,journal_entry_id=j,line_number=len(lines)+1,account_id=accounts[code]['account_id'],currency_code='GBP',exchange_rate_to_gbp=1,debit_amount=dr,credit_amount=cr,debit_amount_gbp=dr,credit_amount_gbp=cr,cash_flow_category=category,line_description=key,**dim);net+=validate_line(l);lines.append(pad(l,lf))
                require(net==0 and len(lines)>=2,'Unbalanced journal '+key);yield pad(h,hf),lines
            require(n==a[name],'Event count mismatch '+name);counts[folder]=n
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/out.name;stage.mkdir();hp=stage/'journal_entries.csv';lp=stage/'journal_entry_lines.csv';schema.columns('journal_entries',hf);schema.columns('journal_entry_lines',lf)
        # Stream both files in lockstep; validate field contract before writing.
        with hp.open('w',encoding='utf-8',newline='') as hs,lp.open('w',encoding='utf-8',newline='') as ls:
            hw=csv.DictWriter(hs,fieldnames=hf);lw=csv.DictWriter(ls,fieldnames=lf);hw.writeheader();lw.writeheader()
            def write(w,row):w.writerow({k:r'\N' if v is None else v for k,v in row.items()})
            for h in headers:write(hw,pad(h,hf))
            for l in opening_lines:write(lw,pad(l,lf))
            for h,lines in generate():
                write(hw,h)
                for l in lines:write(lw,l)
        debit=sum(max(v,D(0)) for v in balances.values());credit=sum(max(-v,D(0)) for v in balances.values());require(debit==credit,'Trial balance failed')
        cash=sum(balances[c] for c in bankcodes);expected=D(manifests['bank_transfers']['transfer_reconciliation']['closing_gbp'])-D(manifests['fixed_assets']['asset_reconciliation']['cash_outflow_gbp'])+D(manifests['loans']['loan_reconciliation']['net_cash_gbp']);require(cash==expected,'Cash reconciliation failed')
        tb=stage/'trial_balance.csv'
        with tb.open('w',encoding='utf-8',newline='') as f:
            w=csv.writer(f);w.writerow(['account_code','account_name','debit_turnover_gbp','credit_turnover_gbp','closing_debit_gbp','closing_credit_gbp'])
            for code,a in sorted(accounts.items()):
                v=balances[code];w.writerow([code,a['account_name'],*turnover[code],max(v,D(0)),max(-v,D(0))])
        rows=dict(journal_entries=j,journal_entry_lines=lineid);report=dict(validation_pass=True,profile=profile,rows=rows,total_rows=sum(rows.values()),sha256={k:digest(stage/(k+'.csv')) for k in rows},upstream_manifest_sha256=deps,operational_events=sum(counts.values()),event_counts=counts,opening_journals=len(headers),trial_balance_sha256=digest(tb),trial_balance=dict(debit_gbp=str(debit),credit_gbp=str(credit),difference_gbp=str(debit-credit),cash_gbp=str(cash),expected_cash_gbp=str(expected)),supersedes_opening_journals=True,journal_status='DRAFT',database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
    (root/'reports'/f'phase09i1_{profile}_general_ledger_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
