"""Development-only independent document, bank, asset and loan checks."""
import argparse,csv,json,os,hashlib,calendar
from collections import defaultdict,Counter
from decimal import Decimal as D,ROUND_HALF_UP
from datetime import date
from pathlib import Path

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def rows(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def rnd(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def idx(rs,k):
    a={r[k]:r for r in rs};require(len(a)==len(rs),'Duplicate '+k);return a
def month(d,n):
    d=date.fromisoformat(d);y,m=divmod(d.year*12+d.month-1+n,12);return date(y,m+1,calendar.monthrange(y,m+1)[1]).isoformat()
def documents(tab,s):
    party=s+'_id';iid=s+'_invoice_id';cid=s+'_credit_note_id';pid=s+'_payment_id';price='unit_price' if s=='customer' else 'unit_cost';invoices=idx(tab(s+'_invoices'),iid);credits=idx(tab(s+'_credit_notes'),cid);payments=idx(tab(s+'_payments'),pid);pools={};count=0
    for kind,heads,key in [('invoice',invoices,iid),('credit_note',credits,cid)]:
        sums=defaultdict(lambda:[D(0),D(0),D(0)])
        for r in tab(s+'_'+kind+'_items'):
            h=heads[r[key]];g=rnd(D(r['quantity'])*D(r[price]));d=D(r['discount_amount']);t=D(r['tax_amount']);require(g>=d>=0 and t==rnd((g-d)*D(r['tax_rate_applied'])/100),'Line tax/discount mismatch '+s);a=sums[r[key]];a[0]+=g;a[1]+=d;a[2]+=t;count+=1
        require(set(sums)==set(heads),'Missing document items '+s)
        pool={}
        for k,h in heads.items():
            require(h['currency_code']=='GBP' and D(h['exchange_rate_to_gbp'])==1,'Unsupported currency');g,d,t=sums[k];require([g,d,t]==[D(h[x]) for x in ('subtotal_amount','discount_amount','tax_amount')],'Document header mismatch '+s+' '+k);pool[k]=g-d+t+D(h['shipping_amount']);require(pool[k]>0,'Nonpositive document')
        pools[kind]=pool
    pools['payment']={k:D(h['amount']) for k,h in payments.items()};require(all(v>0 for v in pools['payment'].values()),'Invalid payment')
    for kind,heads,key,dt in [('payment',payments,pid,'payment_date'),('credit_note',credits,cid,'credit_note_date')]:
        for r in tab(s+'_'+kind+'_allocations'):
            h=heads[r[key]];i=invoices[r[iid]];v=D(r['allocated_amount']);require(r['allocation_type']=='APPLICATION' and v>0 and h[party]==i[party]==r[party] and r['currency_code']=='GBP' and r['allocation_date']>=max(h[dt],i['invoice_date']),'Invalid allocation '+s);pools[kind][r[key]]-=v;pools['invoice'][r[iid]]-=v
    for r in tab(s+'_refunds'):
        p=r[pid];c=r[cid];require((p not in ('','\\N'))!=(c not in ('','\\N')),'Invalid refund source');kind,key,h,dt=('payment',p,payments[p],'payment_date') if p not in ('','\\N') else ('credit_note',c,credits[c],'credit_note_date');v=D(r['amount']);require(v>0 and r[party]==h[party] and r['refund_date']>=h[dt],'Invalid refund');pools[kind][key]-=v
    require(all(v>=0 for pool in pools.values() for v in pool.values()),'Negative residual '+s)
    return dict(invoices=len(invoices),credit_notes=len(credits),items_checked=count,outstanding_gbp=str(sum(pools['invoice'].values())),advance_gbp=str(sum(pools['payment'].values())+sum(pools['credit_note'].values())))
def assets(tab,end):
    groups=defaultdict(list);gross=dep=D(0)
    for r in tab('fixed_asset_transactions'):groups[r['asset_id']].append(r)
    aa=idx(tab('fixed_assets'),'asset_id');require(set(aa)==set(groups),'Asset coverage')
    for k,a in aa.items():
        cost=D(a['capitalised_cost_gbp']);res=D(a['residual_value_gbp']);life=int(a['useful_life_months']);require(a['depreciation_method']=='STRAIGHT_LINE' and life>0 and cost>=res>=0,'Asset policy');expected=[(a['acquisition_date'],'ACQUISITION',cost,D(0))];remain=cost-res;monthly=rnd(remain/life)
        for j in range(life):
            dt=month(a['depreciation_start_date'],j)
            if dt>end:break
            v=remain if j==life-1 else min(remain,monthly)
            if v>0:expected.append((dt,'DEPRECIATION',D(0),v));remain-=v
        actual=[(r['transaction_date'],r['transaction_type'],D(r['gross_cost_change_gbp']),D(r['accumulated_depreciation_change_gbp'])) for r in groups[k]];require(Counter(actual)==Counter(expected),'Asset replay mismatch '+k);gross+=cost;dep+=cost-res-remain
    return dict(assets=len(aa),transactions=sum(map(len,groups.values())),capex_gbp=str(gross),depreciation_gbp=str(dep),net_book_value_gbp=str(gross-dep))
def loans(tab,end):
    ss=defaultdict(list);tt=defaultdict(list);draw=paid=interest=D(0)
    for r in tab('loan_repayment_schedules'):ss[r['loan_id']].append(r)
    for r in tab('loan_transactions'):tt[r['loan_id']].append(r)
    ll=idx(tab('loans'),'loan_id');require(set(ll)==set(ss)==set(tt),'Loan coverage')
    for k,a in ll.items():
        amount=D(a['approved_principal']);rate=D(a['annual_interest_rate_pct']);term=int(a['term_months']);day=a['drawdown_start_date'];balance=amount;require(term>0 and a['repayment_method']=='EQUAL_PRINCIPAL' and a['interest_rate_type']=='FIXED','Loan policy');expected=[(day,'DRAWDOWN',amount,D(0),D(0),amount)];schedule=sorted(ss[k],key=lambda r:int(r['installment_number']));require(len(schedule)==term,'Loan term mismatch');draw+=amount
        for j,r in enumerate(schedule,1):
            due=month(day,j);p=balance if j==term else min(balance,rnd(amount/term));i=rnd(balance*rate/1200);require(int(r['installment_number'])==j and r['due_date']==due and [D(r[x]) for x in ('opening_principal','scheduled_principal','scheduled_interest','closing_principal')]==[balance,p,i,balance-p],'Loan schedule mismatch '+k)
            if due<=end:
                expected.extend([(due,'PRINCIPAL_REPAYMENT',-p,D(0),D(0),-p),(due,'INTEREST_ACCRUAL',D(0),i,i,D(0)),(due,'INTEREST_PAYMENT',D(0),-i,D(0),-i)]);paid+=p;interest+=i
            balance-=p
        actual=[(r['transaction_date'],r['transaction_type'],D(r['principal_change']),D(r['interest_payable_change']),D(r['interest_expense_amount']),D(r['cash_amount'])) for r in tt[k]];require(Counter(actual)==Counter(expected),'Loan transaction mismatch '+k)
    return dict(loans=len(ll),schedules=sum(map(len,ss.values())),transactions=sum(map(len,tt.values())),drawdown_gbp=str(draw),principal_repaid_gbp=str(paid),outstanding_gbp=str(draw-paid),interest_gbp=str(interest))
def banking(tab):
    banks=idx(tab('bank_accounts'),'bank_account_id');balances={k:D(r['opening_balance']) for k,r in banks.items()};tx=idx(tab('bank_transactions'),'bank_transaction_id');lines=idx(tab('journal_entry_lines'),'journal_entry_line_id');journals=idx(tab('journal_entries'),'journal_entry_id');headers=idx(tab('bank_reconciliations'),'bank_reconciliation_id');seen=set();used=set();sums=Counter()
    for r in sorted(tx.values(),key=lambda r:(r['transaction_date'],int(r['bank_transaction_id']))):
        k=r['bank_account_id'];balances[k]+=D(r['amount']);require(balances[k]==D(r['statement_balance']) and balances[k]>=0,'Bank running balance mismatch')
    for r in tab('bank_reconciliation_items'):
        tid=r['bank_transaction_id'];lid=r['journal_entry_line_id'];h=headers[r['bank_reconciliation_id']];t=tx[tid];l=lines[lid];j=journals[l['journal_entry_id']];v=D(t['amount']);require(tid not in seen and lid not in used and t['bank_account_id']==l['bank_account_id']==h['bank_account_id'] and h['statement_start_date']<=t['transaction_date']<=h['statement_end_date'] and j['entry_date']==t['transaction_date'] and v==D(l['debit_amount_gbp'])-D(l['credit_amount_gbp'])==D(r['bank_amount'])==D(r['ledger_amount']) and r['matching_status']=='MATCHED','Bank match mismatch');seen.add(tid);used.add(lid);sums[r['bank_reconciliation_id']]+=v
    require(seen==set(tx),'Bank coverage mismatch')
    running={k:D(r['opening_balance']) for k,r in banks.items()}
    for h in sorted(headers.values(),key=lambda r:(r['bank_account_id'],r['statement_start_date'])):
        k=h['bank_account_id'];require(running[k]==D(h['statement_opening_balance']),'Statement opening mismatch');running[k]+=sums[h['bank_reconciliation_id']];require(running[k]==D(h['statement_closing_balance'])==D(h['ledger_closing_balance']),'Statement closing mismatch')
    require(running==balances,'Bank final mismatch');return dict(transactions=len(tx),matched_items=len(seen),statements=len(headers),closing_gbp=str(sum(balances.values())))
def main(root,profile):
    reports=root/'reports';lock=reports/f'.generation_{profile}.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd);out=reports/f'phase09k5c_{profile}_extended_financial_controls.json'
    try:
        out.unlink(missing_ok=True);base=root/'data/generated'/profile;mp=base/'canonical_dataset_manifest.json';mh=digest(mp);m=load(mp);fp={mp:mh,root/'data/data_dictionary/schema_contract.json':m['schema_sha256']};paths={};require(m['profile']==profile and m['validation_pass'],'Invalid manifest')
        for t in m['tables']:
            p=root/t['path'];require(p.resolve().is_relative_to(base.resolve()),'Invalid path');paths[t['table']]=p;fp[p]=t['sha256']
        for folder,h in m['upstream_manifest_sha256'].items():fp[base/folder/'manifest.json']=h
        for name in ('phase09j5_{}_integrated_validation.json','phase09k5a_{}_accounting_event_traceability.json','phase09k5b_{}_inventory_costing_replay.json'):
            p=reports/name.format(profile);fp[p]=digest(p);v=load(p);require(v['validation_pass'] and v['profile']==profile and v['manifest_sha256']==mh,'Stale evidence')
        cfg=root/'config'/f'{profile}.json';fp[cfg]=digest(cfg);end=load(cfg)['end_date'];require(all(digest(p)==h for p,h in fp.items()),'Input checksum mismatch')
        def tab(n):return rows(paths[n])
        result=dict(validation_pass=True,profile=profile,manifest_sha256=mh,customer=documents(tab,'customer'),supplier=documents(tab,'supplier'),banking=banking(tab),fixed_assets=assets(tab,end),loans=loans(tab,end),database_loaded=False,semantic_mapping_complete=False,scope='GBP document arithmetic and final residuals, bank running balances and match amounts, independent straight-line asset and equal-principal loan replay; not full source-to-event reconstruction or database posting')
        require(all(digest(p)==h for p,h in fp.items()),'Inputs changed');tmp=out.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');tmp.replace(out);print(json.dumps(result,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
