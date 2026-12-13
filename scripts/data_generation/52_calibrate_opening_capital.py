"""Read-only opening cash sensitivity analysis; no transaction changes."""
import argparse, csv, json, hashlib, os
from pathlib import Path
from decimal import Decimal as D, ROUND_CEILING
from collections import defaultdict

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def ceil100(v): return (v/D(100)).to_integral_value(rounding=ROUND_CEILING)*100

def analyse(banks,tx,reserve):
    opening={r['bank_account_id']:D(r['opening_balance']) for r in banks}
    require(len(opening)==len(banks) and all(v>=0 for v in opening.values()),'Invalid bank accounts')
    require(all(r['currency_code']=='GBP' for r in banks),'GBP only')
    running=opening.copy(); low=opening.copy(); ids=set()
    for r in sorted(tx,key=lambda r:(r['transaction_date'],int(r['bank_transaction_id']))):
        k=r['bank_account_id']; i=r['bank_transaction_id']; require(i not in ids,'Duplicate transaction'); ids.add(i)
        require(k in running and r['currency_code']=='GBP' and D(r['exchange_rate_to_gbp'])==1,'Invalid transaction')
        running[k]+=D(r['amount']); require(running[k]==D(r['statement_balance']),'Statement replay mismatch'); low[k]=min(low[k],running[k])
    rows=[]
    for k in sorted(opening):
        minimum=opening[k]-low[k]; proposed=ceil100(minimum+reserve)
        rows.append(dict(bank_account_id=k,original_opening=str(opening[k]),original_minimum=str(low[k]),net_cash_flow=str(running[k]-opening[k]),minimum_required=str(minimum),proposed_opening=str(proposed),projected_minimum=str(proposed-minimum),projected_closing=str(proposed+running[k]-opening[k])))
    return rows, sum(opening.values()),sum(running.values())

def main(root):
    reports=root/'reports'; lock=reports/'.generation_development.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    try:
        gate=load(reports/'phase09l2c3_development_financial_regeneration.json'); realism=load(reports/'phase09l3_development_financial_realism.json')
        work=(root/gate['workspace']).resolve(); require(work.parent==(root/'data/calibration/development').resolve() and work.name.startswith('financial_workspace_'),'Invalid workspace')
        require(gate['validation_pass'] and gate['financial_regeneration_complete'] and realism['validation_pass'] and realism['manifest_sha256']==gate['manifest_sha256'] and realism['workspace']==gate['workspace'],'Invalid evidence')
        require(gate==load(work/'reports/financial_regeneration_report.json'),'Workspace report mismatch')
        base=work/'data/generated/development'; mp=base/'canonical_dataset_manifest.json'; mh=digest(mp); require(mh==gate['manifest_sha256'],'Manifest mismatch'); manifest=load(mp); paths={}; data={}
        for t in manifest['tables']:
            p=(work/t['path']).resolve(); require(p.is_relative_to(base.resolve()) and digest(p)==t['sha256'],'File mismatch '+t['table']); require(t['table'] not in paths,'Duplicate table'); paths[t['table']]=(p,t['sha256'])
            if t['table'] in ('bank_accounts','bank_transactions'):
                with p.open(encoding='utf-8',newline='') as f:
                    reader=csv.DictReader(f); require(reader.fieldnames==t['columns'],'Header mismatch'); data[t['table']]=list(reader)
                require(len(data[t['table']])==t['rows'],'Row count mismatch')
        require(len(paths)==53,'Table coverage mismatch')
        fs=gate['financial_statements_gbp']; scenarios=[]
        for reserve in (0,2500,5000,10000):
            rows,opening,closing=analyse(data['bank_accounts'],data['bank_transactions'],D(reserve)); require(opening==D(fs['opening_cash']) and closing==D(fs['closing_cash']),'Cash reconciliation mismatch')
            total=sum(D(r['proposed_opening']) for r in rows); scenarios.append(dict(reserve_per_account_gbp=reserve,opening_cash_gbp=str(total),projected_closing_cash_gbp=str(total+closing-opening),accounts=rows))
        selected=scenarios[-1]; reduction=opening-D(selected['opening_cash_gbp']); result=dict(validation_pass=True,profile='development',workspace=gate['workspace'],manifest_sha256=mh,bank_transactions_checked=len(data['bank_transactions']),bank_accounts_checked=len(data['bank_accounts']),original_opening_cash_gbp=str(opening),original_closing_cash_gbp=str(closing),scenarios=scenarios,selected=selected,opening_cash_reduction_gbp=str(reduction),projected_opening_equity_gbp=str(D(selected['opening_cash_gbp'])+D(realism['opening_inventory_gbp'])),calibration_applied=False,database_loaded=False,scope='Fixed historical cash-flow replay; 10000 GBP reserve per account selected conservatively; transfers and financing unchanged; full regeneration required before adoption')
        require(digest(mp)==mh and all(digest(p)==h for p,h in paths.values()),'Workspace changed')
        out=reports/'phase09l3a_development_opening_capital.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); os.replace(tmp,out); print(json.dumps(result,indent=2))
    finally: lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.parse_args(); main(Path(__file__).resolve().parents[2])
