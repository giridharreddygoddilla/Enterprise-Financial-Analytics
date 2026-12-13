"""Generate sampled expenses and baseline bank flows; estimate operating funding."""
import argparse,csv,json,importlib.util,shutil,subprocess,sys,tempfile
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
from datetime import date

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve()
    spec=importlib.util.spec_from_file_location('stage105',Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    req=m.require; reports=root/'reports'; prior=reports/'phase09l6n_learning_subledger_reconciliation.json'; commercial=reports/'phase09l6m_learning_commercial_subledgers.json'; g=m.load(commercial); r=m.load(prior)
    req(r['validation_pass'] and r['independent_subledger_replay_complete'] and r['profile']=='learning' and r['commercial_report_sha256']==m.sha(commercial) and r['workspace']==g['workspace'],'Subledger evidence mismatch')
    parent=(root/r['workspace']).resolve();req(parent.parent==(root/'data/calibration/learning').resolve() and parent.name.startswith('commercial_learning_'),'Unsafe workspace')
    base=parent/'data/generated/learning';deps,counts,files,ms=m.inspect(base,m.FOLDERS);req(deps==g['manifest_sha256'] and len(counts)==39 and sum(counts.values())==g['total_rows'],'Commercial manifest mismatch')
    files.update({prior:m.sha(prior),commercial:m.sha(commercial)})
    scripts=[]
    for i in (21,22):
        matches=list((parent/'scripts/data_generation').glob(f'{i}_*.py'));req(len(matches)==1,'Missing generator '+str(i));scripts.append(matches[0]);files[matches[0]]=m.sha(matches[0])
    folders=m.FOLDERS+['expenses','bank_transactions'];req(not any((base/f).exists() for f in folders[-2:]),'Unexpected downstream output')
    work=Path(tempfile.mkdtemp(prefix='capital_probe_learning_',dir=parent.parent));shutil.copytree(parent,work,dirs_exist_ok=True);print('Workspace:',work,flush=True)
    for f,h in files.items():
        if f.is_relative_to(parent):req(m.sha(work/f.relative_to(parent))==h,'Copy mismatch')
    config=work/'config/learning.json';cfg=m.load(config);cfg['targets']['expenses']=1000;config.write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    target=work/'data/generated/learning'
    for i,script in zip((21,22),scripts):
        log=work/'reports'/f'learning_stage_{i}.log';print('Running stage',i,flush=True)
        with log.open('w',encoding='utf-8') as stream:
            proc=subprocess.run([sys.executable,str(work/script.relative_to(parent)),'--profile','learning'],cwd=work,stdout=stream,stderr=subprocess.STDOUT,timeout=1800)
        req(proc.returncode==0,f'Stage {i} failed; see {log}');m.inspect(target,folders[:i-7])
    deps2,counts2,files2,ms2=m.inspect(target,folders);req(len(counts2)==42 and all(counts2[k]==v for k,v in counts.items()),'Unexpected table coverage')
    paths={f.stem:f for f in files2 if f.suffix=='.csv'}
    def rows(name):
        with paths[name].open(encoding='utf-8-sig',newline='') as f:yield from csv.DictReader(f)
    banks={x['bank_account_id']:D(x['opening_balance']) for x in rows('bank_accounts')}; running=dict.fromkeys(banks,D(0)); minimum=running.copy(); cash=defaultdict(lambda:D(0)); last=None
    for x in rows('bank_transactions'):
        b=x['bank_account_id']; day=date.fromisoformat(x['transaction_date']);req(last is None or day>=last,'Bank chronology');last=day;v=D(x['amount']);running[b]+=v;minimum[b]=min(minimum[b],running[b]);req(banks[b]+running[b]==D(x['statement_balance']),'Statement replay mismatch');cash[day.year]+=v
    funding={b:max(D(0),-minimum[b])+D(5000) for b in banks}; bank_report=ms2['bank_transactions']['bank_reconciliation'];req(sum(banks.values())+sum(running.values())==D(bank_report['closing_gbp']),'Bank closing mismatch')
    revenue=D(g['invoice_reconciliation']['customer']['revenue_gbp'])-D(g['adjustment_reconciliation']['customer']['credit_net_gbp']);cogs=D(g['invoice_reconciliation']['customer']['cogs_gbp']);expense=D(ms2['expenses']['expense_reconciliation']['recognised_cost_gbp']);ebitda=revenue-cogs-expense
    diagnostics={}
    for side in ('customer','supplier'):
        inv={x[side+'_invoice_id']:x for x in rows(side+'_invoices')}; paid=defaultdict(lambda:D(0)); late=set(); credits=defaultdict(lambda:D(0))
        for x in rows(side+'_payment_allocations'):
            k=x[side+'_invoice_id'];paid[k]+=D(x['allocated_amount']);
            if x['allocation_date']>inv[k]['due_date']:late.add(k)
        for x in rows(side+'_credit_note_allocations'):credits[x[side+'_invoice_id']]+=D(x['allocated_amount'])
        eligible={k for k,x in inv.items() if x['due_date']>x['invoice_date'] and paid[k]>0}; overdue_open=0
        for k,x in inv.items():
            amount=D(x['subtotal_amount'])-D(x['discount_amount'])+D(x['shipping_amount'])+D(x['tax_amount']);overdue_open+=int(x['due_date']<'2025-12-31' and amount>paid[k]+credits[k])
        diagnostics[side]=dict(credit_invoices_with_payment=len(eligible),with_any_late_allocation=len(eligible&late),late_invoice_pct=str(D(len(eligible&late))*100/len(eligible)) if eligible else None,overdue_open_invoices=overdue_open,payment_refunds_gbp=r['results'][side]['totals']['payment_refund'])
    req(all(m.sha(f)==h for f,h in files.items()),'Parent input changed');req(all(m.sha(work/f.relative_to(parent))==h for f,h in files.items() if f.is_relative_to(parent)),'Copied input changed')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),parent_workspace=r['workspace'],subledger_report_sha256=m.sha(prior),stages_passed=[21,22],table_count=len(counts2),total_rows=sum(counts2.values()),new_rows={k:v for k,v in counts2.items() if k not in counts},manifest_sha256=deps2,configuration_sha256=m.sha(config),financial_metrics={k:str(v) for k,v in dict(net_revenue_gbp=revenue,cogs_gbp=cogs,gross_profit_gbp=revenue-cogs,gross_margin_pct=(revenue-cogs)*100/revenue,operating_expenses_gbp=expense,preliminary_ebitda_gbp=ebitda,preliminary_ebitda_margin_pct=ebitda*100/revenue).items()},ebitda_target_pass=D(5)<=ebitda*100/revenue<=D(15),bank_reconciliation=bank_report,annual_operating_cash_movements_gbp={k:str(v) for k,v in cash.items()},proposed_operating_opening_cash_by_bank_gbp={k:str(v) for k,v in funding.items()},proposed_operating_opening_cash_gbp=str(sum(funding.values())),payment_diagnostics=diagnostics,capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='Operating cash probe only; 1000 sampled expense records, legacy 30% overhead policy, GBP, proposed per-bank funding covers observed operating drawdown plus GBP5000 buffer. Excludes assets, loans, transfers, FX, payroll and tax settlements. Invoice lateness conditional on observed payments; not final target certification.')
    dest=reports/'phase09l6o_learning_capital_probe.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired) as e:raise SystemExit('BLOCKED: '+str(e))
