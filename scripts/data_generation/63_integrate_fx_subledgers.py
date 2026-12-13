"""Materialise isolated FX subledgers; no posting or canonical promotion."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from datetime import date,timedelta
from collections import defaultdict,Counter
s=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(s);s.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def total(r):return D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])+D(r['tax_amount'])
def index(rows,key):
    out={r[key]:r for r in rows};h.require(len(out)==len(rows),'Duplicate '+key);return out
def credit_split(target,rate):
    net=q(target/(1+rate/100));return net,q(net*rate/100)
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();h.require(w.parent==cal and cap['validation_pass'] and cap==h.load(w/'reports/capital_integration_report.json'),'Capital gate');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Plan gate')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'Plan checksum');hashes[f]=v
            return g,p
        a,ap=gate('4d4_development_fx_commercial_integration');s,sp=gate('4d2_development_fx_subledger_plan');c,cp=gate('4d3_development_fx_revalued_cashflows');h.require(c['subledger_plan_path']==s['plan_path'] and c['adjusted_gbp_reserve_pass'] and a['commercial_csv_integration_complete'],'Dependency gate')
        def table(n):return h.read(w/tables[n]['path'])
        rates={(r['base_currency_code'],r['effective_date']):r for r in table('exchange_rates') if r['rate_type']=='SPOT' and r['quote_currency_code']=='GBP'}
        def fx(r,c,day):
            for age in range(5):
                k=(c,(date.fromisoformat(day)-timedelta(days=age)).isoformat())
                if k in rates:
                    x=rates[k];r.update(currency_code=c,exchange_rate_id=x['exchange_rate_id'],exchange_rate_to_gbp=x['exchange_rate']);return
            raise ValueError('Missing FX rate '+str(k))
        accounts=table('accounts');banks=table('bank_accounts');template=banks[0].copy();at=index(accounts,'account_id')[template['account_id']].copy();bankids={}
        for b in banks:b['opening_balance']=str(D(b['opening_balance'])+D(c['gbp_accounts'][b['bank_account_id']]['additional_opening_gbp']))
        for cur in ('EUR','USD'):
            aid=str(max(int(r['account_id']) for r in accounts)+1);bid=str(max(int(r['bank_account_id']) for r in banks)+1);ar=at.copy();ar.update(account_id=aid,account_code='1100-'+cur,account_name=cur+' bank account',display_order=str(max(int(r['display_order']) for r in accounts)+1));accounts.append(ar);br=template.copy();br.update(bank_account_id=bid,account_id=aid,account_code='BANK-'+cur,account_name=cur+' operating bank',currency_code=cur,opening_balance='0');banks.append(br);bankids[cur]=bid
        data={'accounts':accounts,'bank_accounts':banks};stats={};adjustments=0;removed=0
        for side in ('customer','supplier'):
            types=['payment','credit_note','credit_note_item','payment_allocation','credit_note_allocation','refund'];names={t:side+'_'+t+'s' for t in types};rows={t:table(n) for t,n in names.items()};ix={t:index(v,side+'_'+t+'_id') for t,v in rows.items()};plan=h.read(sp/(side+'_subledger_plan.csv'));plans={(r['source_type'].removeprefix(side+'_'),r['source_id']):r for r in plan};ik=side+'_invoice_id';pk=side+'_payment_id';ck=side+'_credit_note_id';inv=index(h.read(ap/(side+'_invoices.csv')),ik);price='unit_price' if side=='customer' else 'unit_cost';items=defaultdict(list)
            for r in rows['credit_note_item']:items[r[ck]].append(r)
            for (typ,key),p in plans.items():
                if typ not in ('payment','credit_note'):continue
                r=ix[typ][key];cur=p['currency_code'];v=D(p['amount_foreign']);h.require(v>0,'Zero source amount');fx(r,cur,r['payment_date' if typ=='payment' else 'credit_note_date'])
                if typ=='payment':r.update(amount=str(v),bank_account_id=bankids[cur]);continue
                h.require(len(items[key])==1,'Expected single credit line');line=items[key][0];h.require(D(line['quantity'])==1 and D(line['discount_amount'])==0,'Unexpected credit structure');net,tax=credit_split(v,D(line['tax_rate_applied']));h.require(net>0,'Zero credit net');line.update({price:str(net),'tax_amount':str(tax)});r.update(subtotal_amount=str(net),discount_amount='0',shipping_amount='0',tax_amount=str(tax));adjustments+=int(net+tax!=v)
                if side=='supplier':line['recoverable_tax_amount']=str(tax)
            used=defaultdict(D);applied=defaultdict(D);drop=set()
            events=[]
            for typ in ('payment_allocation','credit_note_allocation','refund'):
                for key,r in ix[typ].items():
                    if (typ,key) in plans:events.append((r['refund_date' if typ=='refund' else 'allocation_date'],typ=='refund',typ,int(key),r,plans[typ,key]))
            # Allocations first, then refunds, as in the validated source plan.
            for _,_,typ,num,r,p in sorted(events,key=lambda e:(e[1],e[0],e[2],e[3])):
                cur=p['currency_code'];source='payment' if r.get(pk) in ix['payment'] else 'credit_note';sid=r[pk if source=='payment' else ck];src=ix[source][sid];h.require(src['currency_code']==cur,'Source currency mismatch');capacity=(D(src['amount']) if source=='payment' else total(src))-used[source,sid];v=min(D(p['amount_foreign']),capacity)
                if typ!='refund':
                    iid=r[ik];h.require(inv[iid]['currency_code']==cur,'Invoice currency mismatch');v=min(v,total(inv[iid])-applied[iid]);applied[iid]+=v;r.update(currency_code=cur,allocated_amount=str(v))
                else:fx(r,cur,r['refund_date']);r.update(amount=str(v),bank_account_id=bankids[cur])
                h.require(v>=0,'Negative capacity');used[source,sid]+=v
                if v==0:drop.add((typ,str(num)));removed+=1
            for typ,n in names.items():data[n]=[r for r in rows[typ] if (typ,r[side+'_'+typ+'_id']) not in drop]
            stats[side]={t:len(data[n]) for t,n in names.items()}
        out=Path(tempfile.mkdtemp(prefix='fx_subledger_workspace_',dir=cal));files={}
        for n,rows in data.items():
            f=out/(n+'.csv');fields=list(rows[0]);fields+=sorted(set().union(*(r.keys() for r in rows))-set(fields))
            with f.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=fields,restval=r'\N');writer.writeheader();writer.writerows(rows)
            files[f.name]=h.digest(f)
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],commercial_workspace=a['plan_path'],plan_path=str(out.relative_to(root)),results=stats,foreign_bank_ids=bankids,credit_rounding_adjustments=adjustments,zero_records_removed=removed,sha256=files,baseline_unchanged=True,subledger_csv_integration_complete=True,bank_funding_final=False,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Isolated subledger and bank master CSVs; cash replay, opening journals, credit line caps, database constraints and GL reconciliation still required. Do not load.');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d5_development_fx_subledger_integration.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
