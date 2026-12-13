"""Match receipt carrying values to supplier invoices; isolated GBP posting bridge."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict,Counter
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def reconcile(side,read):
    # Each source retains its original functional-currency carrying value.
    docs={}; events=[]; rows=[]; balances=[]; stats=Counter()
    for typ in ('invoice','payment','credit_note'):
        for r in read(typ+'s'):
            if r['currency_code']=='GBP':continue
            key=(typ,r[side+'_'+typ+'_id']);h.require(key not in docs,'Duplicate document')
            amount=D(r['amount']) if typ=='payment' else D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])+D(r['tax_amount'])
            rate=D(r['exchange_rate_to_gbp']);h.require(amount>0 and rate>0,'Invalid document')
            docs[key]=[r['currency_code'],amount,q(amount*rate),r['payment_date' if typ=='payment' else typ+'_date']]
    def consume(key,cur,amount,day):
        h.require(key in docs,'Missing foreign document '+str(key));d=docs[key];h.require(d[0]==cur and 0<amount<=d[1] and day>=d[3],'Invalid capacity/currency/date '+str(key));value=d[2] if amount==d[1] else q(d[2]*amount/d[1]);d[1]-=amount;d[2]-=value;return value
    for typ in ('payment_allocation','credit_note_allocation','refund'):
        for r in read(typ+'s'):
            if r['currency_code']=='GBP':continue
            day=r['refund_date' if typ=='refund' else 'allocation_date'];key=r[side+'_'+typ+'_id'];events.append((day,typ=='refund',typ,int(key),r))
    for day,_,typ,key,r in sorted(events):
        cur=r['currency_code'];amount=D(r['amount' if typ=='refund' else 'allocated_amount'])
        if typ=='refund':
            candidates=[(t,r.get(side+'_'+t+'_id')) for t in ('payment','credit_note') if (t,r.get(side+'_'+t+'_id')) in docs];h.require(len(candidates)==1,'Refund source mismatch');source=candidates[0];target=('cash',r[side+'_refund_id']);a=consume(source,cur,amount,day);b=q(amount*D(r['exchange_rate_to_gbp']));gain=(a-b) if side=='customer' else (b-a)
        else:
            h.require(r['allocation_type']=='APPLICATION','Unsupported reversal');t=typ.removesuffix('_allocation');source=(t,r[side+'_'+t+'_id']);target=('invoice',r[side+'_invoice_id']);a=consume(source,cur,amount,day);b=consume(target,cur,amount,day);gain=(a-b) if side=='customer' else (b-a)
        rows.append(dict(source_type=side+'_'+typ,source_id=key,event_date=day,currency_code=cur,amount_foreign=str(amount),source_document_type=source[0],source_document_id=source[1],target_document_type=target[0],target_document_id=target[1],source_carrying_gbp=str(a),target_carrying_gbp=str(b),realised_gain_gbp=str(gain)));stats[typ]+=1;stats['net_realised_gain_gbp']+=gain
    for (typ,key),(cur,amount,value,day) in sorted(docs.items()):
        h.require(amount>=0 and value>=0 and (amount!=0 or value==0),'Residual carrying value');balances.append(dict(document_type=typ,document_id=key,currency_code=cur,document_date=day,remaining_foreign=str(amount),remaining_carrying_gbp=str(value)))
    return rows,balances,{k:str(v) if isinstance(v,D) else v for k,v in stats.items()}
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(w.parent==cal and cap['validation_pass'] and h.digest(m)==cap['manifest_sha256'],'Capital gate');hashes={m:h.digest(m)}
        for t in h.load(m)['tables']:
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        c,cp=gate('4d4_development_fx_commercial_integration');s,sp=gate('4d5_development_fx_subledger_integration');b,bp=gate('4d6_development_fx_bank_integration');g,gp=gate('4d8_development_fx_procurement_reconciliation')
        h.require(s['commercial_workspace']==c['plan_path'] and b['subledger_workspace']==s['plan_path'] and g['commercial_workspace']==c['plan_path'],'Dependency mismatch')
        out=Path(tempfile.mkdtemp(prefix='fx_realised_bridge_',dir=cal));files={};results={}
        for side in ('customer','supplier'):
            rows,balances,stats=reconcile(side,lambda n:h.read((cp if n=='invoices' else sp)/(side+'_'+n+'.csv')))
            for name,data in [('realised_fx',rows),('open_carrying_values',balances)]:
                f=out/(side+'_'+name+'.csv')
                with f.open('w',encoding='utf-8',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=list(data[0]));writer.writeheader();writer.writerows(data)
                files[f.name]=h.digest(f)
            results[side]=stats
        h.require(all(h.digest(p)==v for p,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],commercial_workspace=c['plan_path'],subledger_workspace=s['plan_path'],bank_workspace=b['plan_path'],procurement_bridge=g['plan_path'],plan_path=str(out.relative_to(root)),results=results,sha256=files,baseline_unchanged=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Historical carrying value allocation and refund bridge; no interim revaluation, bank FX or journal posting. Do not load.');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d9_development_fx_realised_bridge.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
