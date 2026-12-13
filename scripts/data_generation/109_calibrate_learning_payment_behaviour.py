"""Evaluate revised payment policies in memory, preserving certified CSVs."""
import argparse,csv,json,sys,importlib.util
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
from datetime import date

def module(path):
    spec=importlib.util.spec_from_file_location(path.stem,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve();reports=root/'reports'
    m=module(Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));req=m.require
    prior=reports/'phase09l6p_learning_asset_loan_funding.json';probe=reports/'phase09l6o_learning_capital_probe.json';r=m.load(prior);g=m.load(probe)
    req(r['validation_pass'] and g['validation_pass'] and r['profile']==g['profile']=='learning' and r['capital_probe_sha256']==m.sha(probe) and r['workspace']==g['workspace'],'Evidence mismatch')
    work=(root/r['workspace']).resolve();req(work.parent==(root/'data/calibration/learning').resolve() and work.name.startswith('capital_probe_learning_'),'Unsafe workspace')
    deps,counts,files,ms=m.inspect(work/'data/generated/learning',m.FOLDERS+['expenses','bank_transactions']);req(deps==g['manifest_sha256'] and sum(counts.values())==g['total_rows'],'Manifest mismatch')
    config=work/'config/learning.json';req(m.sha(config)==g['configuration_sha256'],'Configuration mismatch');cfg=m.load(config);files.update({config:m.sha(config),prior:m.sha(prior),probe:m.sha(probe)})
    paths={f.stem:f for f in files if f.suffix=='.csv'}
    def read(n):
        with paths[n].open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    scripts=work/'scripts/data_generation';sys.path.insert(0,str(scripts));results={}
    for side,stage in [('customer',17),('supplier',19)]:
        matches=list(scripts.glob(f'{stage}_*.py'));req(len(matches)==1,'Missing generator');path=matches[0];files[path]=m.sha(path);source=path.read_text(encoding='utf-8-sig')
        masters={k:read(k) for k in (side+'s','bank_accounts','accounts','payment_methods',side+'_invoices')};invoices={str(x[side+'_invoice_id']):x for x in masters[side+'_invoices']};scenarios=[]
        for late in (.04,.06,.08):
            for advance in (.002,.005):
                text=source
                replacements= [('risk+.20+late','risk+.20+late'),('r.random()<.04',f'r.random()<{advance}')] if side=='customer' else [('u<.38',f'u<{.23+late:.2f}'),('r.random()<.04',f'r.random()<{advance}'),("D('50.00'),D(0)","max(D('.01'),min(D('50.00'),rounded(amt*D('.10')))),D(0)")]
                for old,new in replacements:
                    req(text.count(old)==1,'Unexpected generator source: '+old);text=text.replace(old,new)
                local=dict(cfg);local['assumptions']=dict(cfg['assumptions'],late_credit_payment_probability=late)
                ns={'__name__':'payment_policy_probe','__file__':str(path)};exec(compile(text,str(path),'exec'),ns);out=ns['build'](local,masters)
                # Original builders return table mapping, accounting events, reconciliation.
                payments,allocs,events,recon=out
                paid=set();late_ids=set();allocated=defaultdict(lambda:D(0))
                for x in allocs:
                    iid=str(x[side+'_invoice_id']);h=invoices[iid];allocated[iid]+=D(x['allocated_amount']);
                    if int(h['payment_terms_days'])>0:
                        paid.add(iid)
                        if str(x['allocation_date'])>h['due_date']:late_ids.add(iid)
                req(bool(paid),'No paid credit invoices');pct=D(len(late_ids))*100/len(paid);unallocated=sum(D(x['amount']) for x in payments)-sum(allocated.values());req(unallocated>=0,'Negative unallocated')
                scenarios.append(dict(late_probability=late,advance_probability=advance,paid_credit_invoices=len(paid),late_credit_invoices=len(late_ids),late_invoice_pct=str(pct),unallocated_gbp=str(unallocated),payment_count=len(payments),allocation_count=len(allocs),passes=10<=pct<=20))
        passing=[x for x in scenarios if x['passes']];selected=min(passing,key=lambda x:(abs(D(x['late_invoice_pct'])-15),D(x['unallocated_gbp']))) if passing else None
        results[side]=dict(scenarios=scenarios,selected=selected)
    req(all(m.sha(f)==h for f,h in files.items()),'Input changed');result=dict(validation_pass=True,profile='learning',workspace=r['workspace'],asset_loan_report_sha256=m.sha(prior),results=results,calibration_pass=all(x['selected'] is not None for x in results.values()),capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='In-memory payment policy experiments; conditional lateness among credit invoices with observed allocations. Supplier advance capped at 10% of invoice and GBP50. No credit-note/refund regeneration or funding replay; no CSV or SQL writes.')
    dest=reports/'phase09l6q_learning_payment_calibration.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
