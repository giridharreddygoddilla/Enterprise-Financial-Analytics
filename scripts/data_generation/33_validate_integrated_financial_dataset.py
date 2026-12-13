"""Read-only integrated dataset gate. Run after scripts 31 and 32."""
import argparse,csv,json,hashlib,re,importlib.util
from pathlib import Path
from collections import defaultdict
from decimal import Decimal as D

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def main(root,profile):
    base=root/'data/generated'/profile; reports=root/'reports'; out=reports/f'phase09j5_{profile}_integrated_validation.json'
    out.unlink(missing_ok=True)
    mp=base/'canonical_dataset_manifest.json'; m=load(mp); prior=load(reports/f'phase09j4_{profile}_canonical_manifest_validation.json'); sp=root/'data/data_dictionary/schema_contract.json'; s=load(sp)
    require(m['validation_pass'] and prior['validation_pass'] and m['profile']==prior['profile']==profile and digest(mp)==prior['manifest_sha256'] and digest(sp)==m['schema_sha256'],'Stale canonical manifest')
    for folder,h in m['upstream_manifest_sha256'].items():require(digest(base/folder/'manifest.json')==h,'Stale upstream '+folder)
    fp=reports/f'phase09j3_{profile}_financial_subledger_validation.json'; f=load(fp);require(digest(fp)==m['financial_validation_sha256'] and f['validation_pass'] and f['upstream_manifest_sha256']==m['upstream_manifest_sha256'],'Stale financial report')
    meta={t['table_name']:t for t in s['tables']}; paths={}; data={}; indexes={}; total=0
    for t in m['tables']:
        name=t['table']; p=root/t['path'];require(name not in paths and digest(p)==t['sha256'],'Duplicate table or checksum mismatch '+name);paths[name]=p
        with p.open(encoding='utf-8',newline='') as stream:
            reader=csv.DictReader(stream,strict=True);require(reader.fieldnames==t['columns'],'Header mismatch '+name); rows=list(reader)
        require(len(rows)==t['rows'] and all(None not in r and None not in r.values() for r in rows),'CSV count/width mismatch '+name);data[name]=rows;total+=len(rows)
    require(set(data)==set(meta) and total==m['total_rows']==prior['total_rows'],'Coverage/count mismatch')
    def key(r,cols):return tuple(r.get(c,r'\N') for c in cols)
    pk_count=0
    for name,t in meta.items():
        pk=[c for c in t['constraints'] if c['type']=='p'];require(len(pk)==1,'Missing PK '+name);cols=re.fullmatch(r'PRIMARY KEY \(([^)]+)\)',pk[0]['definition']).group(1).split(', ');seen=set()
        for r in data[name]:
            k=key(r,cols);require(r'\N' not in k and k not in seen,'Invalid PK '+name+str(k));seen.add(k);pk_count+=1
        indexes[name,tuple(cols)]=seen
    checked=skipped=0
    for e in m['foreign_keys']:
        child,parent=e['child'],e['parent'];cc=e['child_columns'];pc=e['parent_columns']; idx=(parent,tuple(pc))
        if idx not in indexes:indexes[idx]={key(r,pc) for r in data[parent]}
        for r in data[child]:
            k=key(r,cc)
            if r'\N' in k:skipped+=1;continue
            require(k in indexes[idx],f"Orphan {e['constraint']}: {k}");checked+=1
    # Re-run the existing operational reconstruction against verified canonical files.
    spec=importlib.util.spec_from_file_location('subledger',Path(__file__).with_name('31_reconcile_financial_subledgers.py'));mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);checks,fin=mod.build(paths);require(fin['validation_pass'] and checks==f['account_checks'],'Financial reconstruction mismatch')
    a={r['account_code']:D(r['actual_signed_gbp']) for r in checks}; z=lambda c:a.get(c,D(0)); cash=D(fin['cash_gbp']); revenue=-sum((z(c) for c in ('4100','4200','4400')),D(0)); gross=revenue-z('5100')-z('5300'); opex=sum((z(str(c)) for c in range(6100,6700,100)),D(0)); ebitda=gross-opex; ebit=ebitda-z('6800'); pbt=ebit-z('7200'); assets=cash+sum((z(c) for c in ('1200','1300','1400','1510','1600','1700')),D(0)); liabilities=-sum((z(c) for c in ('2100','2200','2300','2400','2500','2700','2800')),D(0)); equity=-z('3100')+pbt;require(assets==liabilities+equity,'Balance sheet mismatch')
    opening=sum((D(r['opening_balance']) for r in data['bank_accounts']),D(0)); flows=defaultdict(lambda:D(0))
    for r in data['bank_transactions']:
        kind=r['transaction_type']; v=D(r['amount'])
        if kind.startswith('TRANSFER_'):cat='internal'
        elif kind=='ASSET_ACQUISITION':cat='investing'
        elif kind in ('LOAN_DRAWDOWN','LOAN_PRINCIPAL_REPAYMENT','LOAN_INTEREST_PAYMENT'):cat='financing'
        elif kind in ('CUSTOMER_PAYMENT','SUPPLIER_PAYMENT','CUSTOMER_REFUND','SUPPLIER_REFUND','EXPENSE'):cat='operating'
        else:raise ValueError('Unsupported cash type '+kind)
        flows[cat]+=v
    require(flows['internal']==0 and opening+sum(flows.values(),D(0))==cash,'Cash flow mismatch')
    bank=load(base/'integrated_bank_reconciliations/manifest.json');require(bank['gl_matching_complete'] and bank['reconciliation']['matched_items']==len(data['bank_transactions'])==len(data['bank_reconciliation_items']) and bank['reconciliation']['unmatched_items']==0,'Bank matching report mismatch')
    result=dict(validation_pass=True,profile=profile,table_count=len(data),total_rows=total,primary_keys_checked=pk_count,foreign_key_constraints=len(m['foreign_keys']),foreign_key_values_checked=checked,foreign_key_null_skips=skipped,accounts_reconciled=fin['accounts_checked'],matched_bank_transactions=len(data['bank_transactions']),financial_statements_gbp={k:str(v) for k,v in dict(net_revenue=revenue,gross_profit=gross,ebitda=ebitda,ebit=ebit,profit_before_tax=pbt,assets=assets,liabilities=liabilities,equity=equity,balance_sheet_difference=assets-liabilities-equity,opening_cash=opening,operating_cash_flow=flows['operating'],investing_cash_flow=flows['investing'],financing_cash_flow=flows['financing'],closing_cash=cash,cash_flow_difference=opening+sum(flows.values(),D(0))-cash,closing_trial_balance_debit=sum((max(v,D(0)) for v in a.values()),D(0)),closing_trial_balance_credit=sum((max(-v,D(0)) for v in a.values()),D(0))).items()},manifest_sha256=digest(mp),database_loaded=False,semantic_mapping_complete=False,load_order_is_executable=False,scope='CSV primary keys and populated foreign keys; omitted FK fields treated as NULL; existing subledger reconstruction rerun; financial statement arithmetic; not PostgreSQL constraint or posting validation')
    out.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');print(json.dumps(result,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development','learning','advanced'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
