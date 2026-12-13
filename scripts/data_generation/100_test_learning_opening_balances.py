"""Isolated stage 12 runtime test; opening funding is provisional, not calibrated."""
import argparse,csv,hashlib,json,shutil,subprocess,sys,tempfile
from pathlib import Path
from decimal import Decimal as D

def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def rows(p):
    with p.open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args()
    root=a.root.resolve(); reports=root/'reports'; prior=reports/'phase09l6g_learning_master_runtime.json'; m=load(prior); gate=reports/'phase09l6f_learning_workspace.json'; g=load(gate)
    base=(root/'data/calibration/learning').resolve(); src=(root/m['workspace']).resolve()
    require(src.parent==base and src.name.startswith('master_test_'),'Unsafe workspace')
    require(m['validation_pass'] and m['profile']=='learning' and m['stages_passed']==[8,9,10,11] and m['workspace_report_sha256']==sha(gate),'Invalid master evidence')
    cfg=src/'config/learning.json'; require(sha(cfg)==m['configuration_sha256'],'Config changed'); t=load(cfg)['targets']; require(t['bank_accounts']==12 and t['inventory_balances']==1000,'Unexpected targets')
    inventory=dict(g['copied_file_sha256']); inventory['config/learning.json']=sha(cfg)
    for n,folder in [(8,'reference'),(9,'organisation'),(10,'commercial'),(11,'accounting_foundation')]:
        rel=f'data/generated/learning/{folder}/manifest.json'; mf=src/rel; require(sha(mf)==m['manifest_sha256'][str(n)],'Manifest changed'); inventory[rel]=sha(mf)
        for name,h in load(mf)['sha256'].items():
            require(h==m['output_sha256'][name],'Master hash mismatch'); inventory[f'data/generated/learning/{folder}/{name}.csv']=h
    work=Path(tempfile.mkdtemp(prefix='opening_test_',dir=base)); print('Test workspace:',work,flush=True)
    for name,h in inventory.items():
        f=(src/name).resolve(); require(f.is_relative_to(src) and sha(f)==h,'Input changed: '+name); dest=work/name; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(f,dest); require(sha(dest)==h,'Copy mismatch')
    (work/'reports').mkdir(); candidates=list((work/'scripts/data_generation').glob('12_*.py')); require(len(candidates)==1,'Ambiguous stage 12')
    run=subprocess.run([sys.executable,str(candidates[0]),'--profile','learning'],cwd=work,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=900)
    (work/'reports/stage_12.log').write_text(run.stdout+'\n'+run.stderr,encoding='utf-8'); require(run.returncode==0,'Stage 12 failed: '+run.stderr[-4000:])
    out=work/'data/generated/learning/opening_balances'; mf=out/'manifest.json'; r=load(mf); expected={'bank_accounts':12,'inventory_balances':1000,'inventory_movements':1000,'journal_entries':16,'journal_entry_lines':32}; require(r['validation_pass'] and r['profile']=='learning' and r['rows']==expected,'Opening manifest mismatch')
    data={}
    for name,count in expected.items():
        f=out/(name+'.csv'); require(sha(f)==r['sha256'][name],'Output hash mismatch'); data[name]=rows(f); require(len(data[name])==count,'Row count mismatch')
    banks=data['bank_accounts']; stock=data['inventory_balances']; moves=data['inventory_movements']; lines=data['journal_entry_lines']; cash=sum(D(x['opening_balance']) for x in banks); value=sum(D(x['inventory_value_gbp']) for x in stock); debit=sum(D(x['debit_amount_gbp']) for x in lines); credit=sum(D(x['credit_amount_gbp']) for x in lines)
    require(len({(x['product_id'],x['warehouse_id']) for x in stock})==1000 and all(D(x['quantity_on_hand'])>0 for x in stock),'Stock coverage mismatch'); require(value==sum(D(x['total_cost_gbp']) for x in moves) and debit==credit==cash+value,'Opening reconciliation failed')
    for j in data['journal_entries']:
        ll=[x for x in lines if x['journal_entry_id']==j['journal_entry_id']]; require(len(ll)==2 and sum(D(x['debit_amount_gbp'])-D(x['credit_amount_gbp']) for x in ll)==0,'Unbalanced opening journal')
    accounts={x['account_id']:x for x in rows(work/'data/generated/learning/accounting_foundation/accounts.csv')}; require(len({x['account_id'] for x in banks})==12 and all(x['account_id'] in accounts and x['currency_code']=='GBP' for x in banks),'Bank topology mismatch')
    topology={}
    for x in banks: topology[x['branch_id']]=topology.get(x['branch_id'],0)+1
    require(len(topology)==4 and set(topology.values())=={3},'Branch bank coverage mismatch')
    require(all(sha(src/name)==sha(work/name)==h for name,h in inventory.items()),'Input changed during run')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=m['workspace'],master_report_sha256=sha(prior),opening_manifest_sha256=sha(mf),rows=expected,opening_cash_gbp=str(cash),opening_inventory_gbp=str(value),opening_equity_gbp=str(credit),trial_balance_difference_gbp=str(debit-credit),bank_accounts_per_branch=topology,capital_calibrated=False,fx_bank_topology_final=False,learning_generation_ready=False,database_loaded=False,scope='Unmodified stage 12 runtime test. Legacy cash and stock assumptions provisional; opening journals are draft. No downstream generators or SQL.')
    dest=reports/'phase09l6h_learning_opening_runtime.json'; tmp=dest.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(dest); print(json.dumps(result,indent=2)); print('Report:',dest)
if __name__=='__main__':
    try: main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as e: raise SystemExit('BLOCKED: '+str(e))
