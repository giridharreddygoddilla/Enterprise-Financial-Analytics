"""Independent GBP document capacity replay and closing AR/AP reconciliation."""
import argparse,csv,json,importlib.util
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
from datetime import date

def require(ok,msg):
    if not ok: raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--profile',choices=['learning'],default='learning');p.add_argument('--root',type=Path,default=Path.cwd());a=p.parse_args();root=a.root.resolve()
    spec=importlib.util.spec_from_file_location('stage105',Path(__file__).with_name('105_generate_learning_commercial_subledgers.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    report=root/'reports/phase09l6m_learning_commercial_subledgers.json';g=m.load(report);h=m.sha(report)
    prior=root/'reports/phase09l6l_learning_operational_realism.json'
    require(g['validation_pass'] and g['commercial_generation_complete'] and g['profile']=='learning' and g['operational_realism_sha256']==m.sha(prior),'Commercial evidence mismatch')
    work=(root/g['workspace']).resolve();require(work.parent==(root/'data/calibration/learning').resolve() and work.name.startswith('commercial_learning_'),'Unsafe workspace')
    base=work/'data/generated/learning';deps,counts,files,ms=m.inspect(base,m.FOLDERS);require(deps==g['manifest_sha256'] and len(counts)==39 and sum(counts.values())==g['total_rows'],'Manifest mismatch')
    paths={f.stem:f for f in files if f.suffix=='.csv'}
    def rows(n):
        with paths[n].open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
    results={}; cutoff=date(2025,12,31)
    for side in ('customer','supplier'):
        docs={};events=[]; totals=defaultdict(lambda:D(0)); ageing=defaultdict(lambda:D(0)); late=eligible=0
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
        balances=defaultdict(lambda:D(0));open_counts=defaultdict(int)
        for (typ,ident),(amount,day,party,r) in docs.items():
            balances[typ]+=amount
            if amount:
                open_counts[typ]+=1
                if typ=='invoice':
                    days=(cutoff-date.fromisoformat(r['due_date'])).days;bucket='CURRENT' if days<=0 else '1-30' if days<=30 else '31-60' if days<=60 else '61-90' if days<=90 else '91-180' if days<=180 else '181+';ageing[bucket]+=amount
        expected=g['adjustment_reconciliation'][side];advance=balances['payment']+balances['credit_note'];require(balances['invoice']==D(expected['closing_outstanding_gbp']) and advance==D(expected['closing_advance_control_gbp']),'Closing reconciliation '+side)
        require(totals['payment_refund']==D(expected['payment_refunds_gbp']) and totals['credit_note_refund']==D(expected['credit_refunds_gbp']) and totals['credit_note_allocation']==D(expected['credit_allocated_gbp']),'Adjustment mismatch '+side)
        results[side]=dict(documents=len(docs),events=len(events),open_counts=dict(open_counts),closing_invoice_gbp=str(balances['invoice']),closing_advance_gbp=str(advance),ageing_gbp={k:str(v) for k,v in ageing.items()},late_allocation_count=late,payment_allocation_count=eligible,late_allocation_pct=str((D(late)*100/eligible).quantize(D('.0001'))) if eligible else None,totals={k:str(v) for k,v in totals.items()},difference_gbp='0.00')
    require(m.sha(report)==h and all(m.sha(f)==v for f,v in files.items()),'Input changed')
    result=dict(validation_pass=True,profile='learning',workspace=g['workspace'],commercial_report_sha256=h,results=results,independent_subledger_replay_complete=True,capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='GBP document capacity and closing balances; allocation-date lateness is diagnostic, not invoice-level late credit payment certification. No GL comparison or SQL.')
    dest=root/'reports/phase09l6n_learning_subledger_reconciliation.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
