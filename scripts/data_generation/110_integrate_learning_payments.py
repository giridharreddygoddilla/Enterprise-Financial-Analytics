"""Apply selected payment policies in an isolated workspace and replay subledgers."""
import argparse,csv,json,sys,shutil,subprocess,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve();reports=root/'reports'
    spec=importlib.util.spec_from_file_location('stage105',Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);req=m.require
    q=reports/'phase09l6q_learning_payment_calibration.json';f=reports/'phase09l6p_learning_asset_loan_funding.json';g=reports/'phase09l6o_learning_capital_probe.json';r=m.load(q);asset=m.load(f);probe=m.load(g)
    req(all(x['validation_pass'] and x['profile']=='learning' for x in (r,asset,probe)) and r['calibration_pass'] and r['asset_loan_report_sha256']==m.sha(f) and asset['capital_probe_sha256']==m.sha(g) and r['workspace']==asset['workspace']==probe['workspace'],'Evidence mismatch')
    parent=(root/r['workspace']).resolve();req(parent.parent==(root/'data/calibration/learning').resolve() and parent.name.startswith('capital_probe_learning_'),'Unsafe workspace')
    folders=m.FOLDERS+['expenses','bank_transactions'];deps,counts,files,ms=m.inspect(parent/'data/generated/learning',folders);req(deps==probe['manifest_sha256'] and sum(counts.values())==probe['total_rows'],'Manifest mismatch')
    config=parent/'config/learning.json';req(m.sha(config)==probe['configuration_sha256'],'Config mismatch');files.update({config:m.sha(config),q:m.sha(q),f:m.sha(f),g:m.sha(g)})
    work=Path(tempfile.mkdtemp(prefix='payment_learning_',dir=parent.parent));shutil.copytree(parent,work,dirs_exist_ok=True);print('Workspace:',work,flush=True)
    for path,h in files.items():
        if path.is_relative_to(parent):req(m.sha(work/path.relative_to(parent))==h,'Copy mismatch')
    base=work/'data/generated/learning';scripts=work/'scripts/data_generation';cfg=m.load(config)
    selected={s:r['results'][s]['selected'] for s in ('customer','supplier')};req(all(x['passes'] for x in selected.values()),'Policy failed');req(selected['customer']['late_probability']==selected['supplier']['late_probability'],'Different late probabilities require separate configuration')
    cfg['assumptions']['late_credit_payment_probability']=selected['customer']['late_probability'];(work/'config/learning.json').write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    for side,stage in [('customer',17),('supplier',19)]:
        paths=list(scripts.glob(f'{stage}_*.py'));req(len(paths)==1,'Missing generator');path=paths[0];source=path.read_text(encoding='utf-8-sig');late=selected[side]['late_probability'];advance=selected[side]['advance_probability'];replacements=[('r.random()<.04',f'r.random()<{advance}')]
        if side=='supplier':replacements += [('u<.38',f'u<{.23+late:.2f}'),("D('50.00'),D(0)","max(D('.01'),min(D('50.00'),rounded(amt*D('.10')))),D(0)")]
        for old,new in replacements:req(source.count(old)==1,'Unexpected generator source: '+old);source=source.replace(old,new)
        path.write_text(source,encoding='utf-8')
    # Supplier invoice manifest depends on customer payments; regenerate the entire suffix.
    for folder in folders[9:]:shutil.rmtree(base/folder)
    for stage in range(17,23):
        paths=list(scripts.glob(f'{stage}_*.py'));req(len(paths)==1,'Missing generator');log=work/'reports'/f'payment_stage_{stage}.log';print('Running stage',stage,flush=True)
        with log.open('w',encoding='utf-8') as out:proc=subprocess.run([sys.executable,str(paths[0]),'--profile','learning'],cwd=work,stdout=out,stderr=subprocess.STDOUT,timeout=1800)
        req(proc.returncode==0,f'Stage {stage} failed: {log}');m.inspect(base,folders[:stage-7])
    deps2,counts2,files2,ms2=m.inspect(base,folders);req(len(counts2)==42 and all(deps2[k]==deps[k] for k in folders[:9]),'Upstream changed')
    paths={x.stem:x for x in files2 if x.suffix=='.csv'}
    def rows(n):
        with paths[n].open(encoding='utf-8-sig',newline='') as stream:yield from csv.DictReader(stream)
    for side in selected:
        inv={x[side+'_invoice_id']:x for x in rows(side+'_invoices')};paid=set();late=set();allocated=D(0);n=0
        for x in rows(side+'_payment_allocations'):
            n+=1;allocated+=D(x['allocated_amount']);k=x[side+'_invoice_id'];h=inv[k]
            if int(h['payment_terms_days'])>0:
                paid.add(k)
                if x['allocation_date']>h['due_date']:late.add(k)
        payments=list(rows(side+'_payments'));s=selected[side];req((len(paid),len(late),len(payments),n,sum(D(x['amount']) for x in payments)-allocated)==(s['paid_credit_invoices'],s['late_credit_invoices'],s['payment_count'],s['allocation_count'],D(s['unallocated_gbp'])),'Selected scenario not reproduced: '+side)
    banks={x['bank_account_id']:D(x['opening_balance']) for x in rows('bank_accounts')};running=dict.fromkeys(banks,D(0));minimum=running.copy()
    for x in rows('bank_transactions'):
        b=x['bank_account_id'];running[b]+=D(x['amount']);minimum[b]=min(minimum[b],running[b]);req(banks[b]+running[b]==D(x['statement_balance']),'Bank replay mismatch')
    funding={b:D(5000)-minimum[b] for b in banks};req(all(m.sha(x)==h for x,h in files.items()),'Parent changed')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=r['workspace'],payment_calibration_sha256=m.sha(q),stages_passed=list(range(17,23)),table_count=len(counts2),total_rows=sum(counts2.values()),manifest_sha256=deps2,configuration_sha256=m.sha(work/'config/learning.json'),selected_policies=selected,payment_reconciliation={s:ms2[s+'_payments']['payment_reconciliation'] for s in selected},adjustment_reconciliation=ms2['credit_notes_refunds']['adjustment_reconciliation'],bank_reconciliation=ms2['bank_transactions']['bank_reconciliation'],proposed_operating_opening_cash_by_bank_gbp={b:str(v) for b,v in funding.items()},proposed_operating_opening_cash_gbp=str(sum(funding.values())),payment_integration_complete=True,independent_subledger_replay_complete=False,capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='Selected policy reproduction and bank statement replay; independent AR/AP replay and combined asset/loan funding pending. No SQL.')
    dest=reports/'phase09l6r_learning_payment_integration.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as e:raise SystemExit('BLOCKED: '+str(e))
