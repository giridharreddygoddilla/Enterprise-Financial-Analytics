"""Candidate foreign subledger amounts; preserve original settlement proportions."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
spec=importlib.util.spec_from_file_location('prior',Path(__file__).with_name('59_reprice_fx_invoice_lines.py'));p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p);h=p.h;q=p.q

def total(r):return sum(D(r[k]) for k in ('subtotal_amount','shipping_amount','tax_amount'))-D(r['discount_amount'])
def project(kind,table,heads):
    ik=kind+'_invoice_id';pk=kind+'_payment_id';ck=kind+'_credit_note_id';rk=kind+'_refund_id'
    inv={r[ik]:r for r in table(kind+'_invoices')}; selected={r[ik]:r for r in heads}; pay={r[pk]:r for r in table(kind+'_payments')}; notes={r[ck]:r for r in table(kind+'_credit_notes')}; factors={k:D(r['total_foreign'])/total(inv[k]) for k,r in selected.items()}; links={}; rows=[]; oldused=defaultdict(D); newused=defaultdict(D); sources={}; applied=defaultdict(D)
    def emit(typ,key,k,amount,old,**extra):
        h.require(amount>=0,'Negative amount');rows.append(dict(source_type=kind+'_'+typ,source_id=key,invoice_id=k,currency_code=selected[k]['currency_code'],original_gbp=str(old),amount_foreign=str(amount),**extra))
    events=[]
    for typ,source in [('payment',pk),('credit_note',ck)]:
        ak=kind+'_'+typ+'_allocation_id'
        for a in table(kind+'_'+typ+'_allocations'):
            k=a[ik];s=a[source]
            if typ=='payment':h.require(links.setdefault(s,k)==k,'Multi-invoice payment requires split')
            if k in selected:
                h.require(a['allocation_type']=='APPLICATION','Unexpected reversal');events.append((a['allocation_date'],typ,int(a[ak]),a,source,ak))
    for key,k in links.items():
        if k in selected:
            old=D(pay[key]['amount']);v=q(old*factors[k]);sources[('payment',key)]=(k,old,v);emit('payment',key,k,v,old)
    for key,r in notes.items():
        k=r[ik]
        if k in selected:
            old=total(r);v=q(old*factors[k]);sources[('credit_note',key)]=(k,old,v);emit('credit_note',key,k,v,old)
    for _,typ,_,a,source,ak in sorted(events):
        k=a[ik];s=a[source];sk=(typ,s);old=D(a['allocated_amount']);owner,orig,amount=sources[sk];h.require(owner==k,'Source invoice mismatch');oldused[sk]+=old;h.require(oldused[sk]<=orig,'Source overallocated');v=min(q(oldused[sk]*factors[k])-newused[sk],amount-newused[sk],D(selected[k]['total_foreign'])-applied[k]);h.require(v>=0,'Invoice overallocated');newused[sk]+=v;applied[k]+=v;emit(typ+'_allocation',a[ak],k,v,old)
    for r in sorted(table(kind+'_refunds'),key=lambda r:(r['refund_date'],int(r[rk]))):
        keys=[x for x in [('payment',r[pk]),('credit_note',r[ck])] if x in sources]
        if not keys:continue
        h.require(len(keys)==1,'Ambiguous refund');sk=keys[0];k,orig,amount=sources[sk];old=D(r['amount']);oldused[sk]+=old;h.require(oldused[sk]<=orig,'Refund exceeds original source');v=min(q(oldused[sk]*factors[k])-newused[sk],amount-newused[sk]);newused[sk]+=v;emit('refund',r[rk],k,v,old)
    for k,r in selected.items():emit('invoice_outstanding',k,k,D(r['total_foreign'])-applied[k],total(inv[k]))
    for (typ,key),(k,old,v) in sources.items():emit(typ+'_unused',key,k,v-newused[(typ,key)],old-oldused[(typ,key)])
    return rows

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        g=h.load(reports/'phase09l4d1_development_fx_invoice_lines.json');cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/g['workspace']).resolve();plan=(root/g['plan_path']).resolve();h.require(w.parent==plan.parent==cal and g['validation_pass'] and cap['validation_pass'] and g==h.load(plan/'manifest.json') and cap==h.load(w/'reports/capital_integration_report.json') and g['manifest_sha256']==cap['manifest_sha256'] and g['workspace']==cap['workspace'],'Invalid gates');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==g['manifest_sha256'],'Manifest mismatch');tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count');hashes={m:h.digest(m)}
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        for n,v in g['sha256'].items():
            f=(plan/n).resolve();h.require(f.parent==plan and h.digest(f)==v,'Plan checksum');hashes[f]=v
        def table(n):return h.read(w/tables[n]['path'])
        out=Path(tempfile.mkdtemp(prefix='fx_subledger_plan_',dir=cal));files={};results={}
        from collections import Counter
        for kind in ('customer','supplier'):
            rows=project(kind,table,h.read(plan/(kind+'_invoice_plan.csv')));h.require(bool(rows),'Empty plan');f=out/(kind+'_subledger_plan.csv')
            with f.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
            files[f.name]=h.digest(f);results[kind]=dict(Counter(r['source_type'] for r in rows))
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=g['workspace'],manifest_sha256=g['manifest_sha256'],invoice_plan_path=g['plan_path'],plan_path=str(out.relative_to(root)),results=results,sha256=files,baseline_unchanged=True,fx_integration_complete=False,bank_funding_final=False,database_loaded=False,scope='Candidate proportional foreign subledger amounts; no credit line tax split, historical settlement valuation, posting or final funding');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d2_development_fx_subledger_plan.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
