"""Offline operational replay for the canonical development dataset."""
import argparse,csv,json,hashlib,calendar
from pathlib import Path
from collections import Counter,defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from datetime import date
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def yes(v): return v.lower() in ('true','t','1')
def rnd(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def idx(rs,k):
    a={r[k]:r for r in rs};require(len(a)==len(rs),'Duplicate '+k);return a
def month(d,n):
    d=date.fromisoformat(d);y,m=divmod(d.year*12+d.month-1+n,12);return date(y,m+1,calendar.monthrange(y,m+1)[1]).isoformat()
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
def audit(data):
    def tab(n): return data[n]
    stock={}; received=Counter(); issued=Counter(); counts=Counter(); cogs=D(0)
    pi=idx(tab('purchase_order_items'),'purchase_order_item_id'); ph=idx(tab('purchase_orders'),'purchase_order_id'); si=idx(tab('sales_order_items'),'sales_order_item_id')
    def q(v,n=2): return v.quantize(D(1).scaleb(-n),rounding=ROUND_HALF_UP)
    for r in sorted(tab('inventory_movements'),key=lambda r:int(r['inventory_movement_id'])):
        k=r['product_id'],r['warehouse_id']; a,v=stock.get(k,(D(0),D(0))); z=D(r['quantity_change']); kind=r['movement_type']; mid=r['inventory_movement_id']; counts[kind]+=1
        require(z!=0 and D(r['quantity_before'])==a and D(r['average_cost_before_gbp'])==(q(v/a,4) if a else 0),'Inventory before state '+mid)
        if kind=='OPENING_BALANCE':
            require(k not in stock and z>0,'Opening '+mid); value=D(r['total_cost_gbp'])
        elif kind=='PURCHASE_RECEIPT':
            lid=r['purchase_order_item_id']; l=pi[lid]; h=ph[l['purchase_order_id']]; require(z>0 and l['product_id']==k[0] and h['warehouse_id']==k[1],'Receipt linkage '+mid); value=q(z*q(D(l['unit_cost'])*D(h['exchange_rate_to_gbp']),4)); received[lid]+=z
        elif kind=='SALES_ISSUE':
            lid=r['sales_order_item_id']; l=si[lid]; require(0<-z<=a and l['product_id']==k[0] and l['warehouse_id']==k[1],'Issue linkage '+mid); value=-(v if -z==a else q(v*(-z)/a)); issued[lid]-=z; cogs-=value
        else: raise ValueError('Unsupported movement '+kind)
        b,w=a+z,v+value; require(b>=0 and w>=0 and (b!=0 or w==0) and D(r['total_cost_gbp'])==value and D(r['unit_cost_gbp'])==q(abs(value/z),4) and D(r['average_cost_after_gbp'])==(q(w/b,4) if b else 0),'Inventory valuation '+mid); stock[k]=(b,w)
    require(all(received[k]==D(r['quantity_received']) for k,r in pi.items()),'Receipt quantity mismatch'); require(all(issued[k]==D(r['quantity_fulfilled']) for k,r in si.items()),'Issue quantity mismatch')
    balances={(r['product_id'],r['warehouse_id']):r for r in tab('inventory_balances')}; require(set(balances)==set(stock),'Stock coverage')
    for k,(a,v) in stock.items():
        r=balances[k]; require(D(r['quantity_on_hand'])==a and D(r['inventory_value_gbp'])==v and D(r['average_unit_cost_gbp'])==(q(v/a,4) if a else 0),'Closing stock '+str(k))
    codes={r['account_id']:r['account_code'] for r in tab('accounts')}; gl=Counter()
    for r in tab('journal_entry_lines'): gl[codes[r['account_id']]]+=D(r['debit_amount_gbp'])-D(r['credit_amount_gbp'])
    closing=sum(v for a,v in stock.values()); require(closing==gl['1300'] and cogs==gl['5100'],'Inventory GL mismatch')
    return dict(validation_pass=True,inventory=dict(movements=sum(counts.values()),movement_counts=dict(counts),positions=len(stock),closing_gbp=str(closing),cogs_gbp=str(cogs)),fixed_assets=assets(tab,'2025-12-31'),loans=loans(tab,'2025-12-31'))

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--profile',choices=['development'],default='development'); args=ap.parse_args(); root=Path(__file__).resolve().parents[2]; reports=root/'reports'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); prior=load(reports/'phase09l5f_development_fx_document_controls.json'); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); sha=digest(mp)
    require(mp.is_relative_to(w) and gate['validation_pass'] and gate==load(w/'manifest.json') and prior['validation_pass'] and sha==gate['canonical_manifest_sha256']==prior['canonical_manifest_sha256'],'Upstream gate failed')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); hashes={mp:sha,sp:digest(sp)}; data={}; needed=set('inventory_movements inventory_balances purchase_orders purchase_order_items sales_order_items fixed_assets fixed_asset_transactions loans loan_repayment_schedules loan_transactions accounts journal_entry_lines'.split())
    for t in m['tables']:
        n=t['table']; path=(w/t['path']).resolve(); require(path.is_relative_to(w) and digest(path)==t['sha256'],'Checksum '+n); hashes[path]=t['sha256']
        if n not in needed: continue
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True); require(reader.fieldnames==t['columns'],'Header '+n); rows=[{k:('' if v==r'\N' else v) for k,v in r.items()} for r in reader]; require(len(rows)==t['rows'],'Row count '+n); data[n]=rows
    require(set(data)==needed,'Missing tables'); result=audit(data); require(all(digest(p)==v for p,v in hashes.items()),'Input drift'); result.update(profile=args.profile,canonical_manifest_sha256=sha,database_loaded=False,load_ready=False,scope='Offline inventory replay, order quantity and GL controls, straight-line assets and equal-principal loan schedule replay. No trigger execution.')
    out=reports/'phase09l5g_development_fx_operational_controls.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2)); require(result['validation_pass'],'Operational control violations; review before loading')
if __name__=='__main__': main()
