"""Revised learning subledger replay and combined funding projection."""
import argparse,csv,json,importlib.util,sys
from decimal import ROUND_CEILING
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
from datetime import date

def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve()
    spec=importlib.util.spec_from_file_location('stage105',Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    report=root/'reports/phase09l6r_learning_payment_integration.json';g=m.load(report);h=m.sha(report)
    prior=root/'reports/phase09l6q_learning_payment_calibration.json';q=m.load(prior)
    require(g['validation_pass'] and g['payment_integration_complete'] and g['profile']=='learning' and g['payment_calibration_sha256']==m.sha(prior) and q['calibration_pass'],'Payment evidence mismatch')
    work=(root/g['workspace']).resolve();require(work.parent==(root/'data/calibration/learning').resolve() and work.name.startswith('payment_learning_'),'Unsafe workspace')
    base=work/'data/generated/learning';deps,counts,files,ms=m.inspect(base,m.FOLDERS+['expenses','bank_transactions']);require(deps==g['manifest_sha256'] and len(counts)==42 and sum(counts.values())==g['total_rows'],'Manifest mismatch')
    config=work/'config/learning.json';require(m.sha(config)==g['configuration_sha256'],'Config mismatch');cfg=m.load(config);files[config]=m.sha(config);files[prior]=m.sha(prior)
    paths={f.stem:f for f in files if f.suffix=='.csv'}
    def rows(n):
        with paths[n].open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
    results={}; cutoff=date(2025,12,31)
    for side in ('customer','supplier'):
        docs={};events=[]; totals=defaultdict(lambda:D(0)); ageing=defaultdict(lambda:D(0)); late=eligible=0; paid_credit=set(); late_credit=set()
        for typ in ('invoice','payment','credit_note'):
            for r in rows(side+'_'+typ+'s'):
                key=(typ,r[side+'_'+typ+'_id']);require(key not in docs,'Duplicate document '+str(key))
                amount=D(r['amount']) if typ=='payment' else D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])+D(r['tax_amount'])
                day=date.fromisoformat(r['payment_date' if typ=='payment' else typ+'_date']);require(amount>0 and r['currency_code']=='GBP' and D(r['exchange_rate_to_gbp'])==1 and day<=cutoff,'Invalid document '+str(key))
                docs[key]=[amount,day,r[side+'_id'],r];totals[typ]+=amount
        def consume(key,r,amount,day):
            require(key in docs,'Missing document '+str(key));d=docs[key];require(0<amount<=d[0] and day>=d[1] and r['currency_code']=='GBP','Capacity/date/currency '+side+str(key));require(r.get(side+'_id') in (None,'','\\N',d[2]),'Party mismatch');d[0]-=amount
        for typ in ('payment_allocation','credit_note_allocation','refund'):
            seen=set()
            for r in rows(side+'_'+typ+'s'):
                ident=int(r[side+'_'+typ+'_id']);require(ident not in seen,'Duplicate event');seen.add(ident);day=date.fromisoformat(r['refund_date' if typ=='refund' else 'allocation_date']);require(day<=cutoff,'Event after cutoff');events.append((day,typ=='refund',typ,ident,r))
        for day,_,typ,ident,r in sorted(events):
            amount=D(r['amount' if typ=='refund' else 'allocated_amount']);totals[typ]+=amount
            if typ=='refund':
                keys=[(t,r.get(side+'_'+t+'_id')) for t in ('payment','credit_note') if (t,r.get(side+'_'+t+'_id')) in docs];require(len(keys)==1,'Refund source');consume(keys[0],r,amount,day);totals[keys[0][0]+'_refund']+=amount
            else:
                require(r['allocation_type']=='APPLICATION','Unsupported reversal');t=typ.removesuffix('_allocation');source=(t,r[side+'_'+t+'_id']);target=('invoice',r[side+'_invoice_id']);require(source in docs and target in docs and docs[source][2]==docs[target][2],'Allocation party mismatch');consume(source,r,amount,day);consume(target,r,amount,day)
                if t=='payment':
                    due=date.fromisoformat(docs[target][3]['due_date']);eligible+=1;late+=day>due
                    if int(docs[target][3]['payment_terms_days'])>0:
                        paid_credit.add(target)
                        if day>due:late_credit.add(target)
        balances=defaultdict(lambda:D(0));open_counts=defaultdict(int)
        for (typ,ident),(amount,day,party,r) in docs.items():
            balances[typ]+=amount
            if amount:
                open_counts[typ]+=1
                if typ=='invoice':
                    days=(cutoff-date.fromisoformat(r['due_date'])).days;bucket='CURRENT' if days<=0 else '1-30' if days<=30 else '31-60' if days<=60 else '61-90' if days<=90 else '91-180' if days<=180 else '181+';ageing[bucket]+=amount
        expected=g['adjustment_reconciliation'][side];advance=balances['payment']+balances['credit_note'];require(balances['invoice']==D(expected['closing_outstanding_gbp']) and advance==D(expected['closing_advance_control_gbp']),'Closing reconciliation '+side)
        require(totals['payment_refund']==D(expected['payment_refunds_gbp']) and totals['credit_note_refund']==D(expected['credit_refunds_gbp']) and totals['credit_note_allocation']==D(expected['credit_allocated_gbp']),'Adjustment mismatch '+side)
        policy=g['selected_policies'][side];require(policy==q['results'][side]['selected'],'Policy mismatch')
        require((len(paid_credit),len(late_credit))==(policy['paid_credit_invoices'],policy['late_credit_invoices']) and D(10)<=D(len(late_credit))*100/len(paid_credit)<=D(20),'Late credit invoice gate '+side)
        require(totals['payment']-totals['payment_allocation']==D(policy['unallocated_gbp']),'Advance mismatch '+side)
        results[side]=dict(paid_credit_invoices=len(paid_credit),late_credit_invoices=len(late_credit),late_credit_invoice_pct=str(D(len(late_credit))*100/len(paid_credit)),documents=len(docs),events=len(events),open_counts=dict(open_counts),closing_invoice_gbp=str(balances['invoice']),closing_advance_gbp=str(advance),ageing_gbp={k:str(v) for k,v in ageing.items()},late_allocation_count=late,payment_allocation_count=eligible,late_allocation_pct=str((D(late)*100/eligible).quantize(D('.0001'))) if eligible else None,totals={k:str(v) for k,v in totals.items()},difference_gbp='0.00')
    req=require
    def module(path):
        spec=importlib.util.spec_from_file_location(path.stem,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
    cfg['targets'].update(fixed_assets=60,fixed_asset_categories=5,loans=4)

    def read(name):
        with paths[name].open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    masters={k:read(k) for k in ('bank_accounts','employees','accounts','fiscal_periods')}; scripts=work/'scripts/data_generation';sys.path.insert(0,str(scripts))
    outputs=[]
    for i in (25,26):
        matches=list(scripts.glob(f'{i}_*.py'));req(len(matches)==1,'Missing generator '+str(i));files[matches[0]]=m.sha(matches[0]);outputs.append(module(matches[0]).build(cfg,masters))
    assets,ae,ar=outputs[0];loans,le,lr=outputs[1];banks={x['bank_account_id']:D(x['opening_balance']) for x in masters['bank_accounts']}; flows=defaultdict(lambda:D(0)); gross=defaultdict(lambda:D(0));
    for x in read('bank_transactions'):flows[x['bank_account_id'],x['transaction_date']]+=D(x['amount']);gross[x['bank_account_id'],x['transaction_date']]+=min(D(0),D(x['amount']))
    for x in ae+le:
        if not x['bank_account_id']:continue
        k=str(x['bank_account_id']);day=str(x['posting_date']);kind=x['event_type'];req(k in banks and kind in ('ACQUISITION','DRAWDOWN','PRINCIPAL_REPAYMENT','INTEREST_PAYMENT'),'Invalid capital cash event');v=D(x['amount_gbp'])*(1 if kind=='DRAWDOWN' else -1);flows[k,day]+=v;gross[k,day]+=min(D(0),v)
    running=dict.fromkeys(banks,D(0));low=running.copy()
    for (k,day),v in sorted(flows.items(),key=lambda x:(x[0][1],x[0][0])):
        low[k]=min(low[k],running[k]+gross[k,day]);running[k]+=v
    req(sum(running.values())==D(g['bank_reconciliation']['closing_gbp'])-sum(banks.values())-D(ar['capex_gbp'])+D(lr['net_cash_gbp']),'Combined cash bridge mismatch')
    funding={k:((max(D(0),-low[k])+D(5000))/100).to_integral_value(rounding=ROUND_CEILING)*100 for k in banks};req(all(funding[k]+low[k]>=5000 for k in banks),'Funding buffer failure')
    require(m.sha(report)==h and all(m.sha(f)==v for f,v in files.items()),'Input changed')
    result=dict(validation_pass=True,profile='learning',workspace=g['workspace'],payment_integration_sha256=h,results=results,independent_subledger_replay_complete=True,conditional_late_payment_target_pass=True,projected_rows={k:len(v) for k,v in (assets|loans).items()},asset_reconciliation=ar,loan_reconciliation=lr,proposed_opening_cash_by_bank_gbp={k:str(v) for k,v in funding.items()},proposed_opening_cash_gbp=str(sum(funding.values())),projected_closing_cash_gbp=str(sum(funding.values())+sum(running.values())),conservative_minimum_by_bank_gbp={k:str(funding[k]+low[k]) for k in banks},capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='Independent revised GBP subledger replay and in-memory asset/loan funding projection; conditional lateness among paid credit invoices. Excludes transfers and FX. No CSV or SQL writes.')
    dest=root/'reports/phase09l6s_learning_revised_funding.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
