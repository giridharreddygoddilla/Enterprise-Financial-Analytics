"""Independent document capacity and closing AR/AP control-account reconciliation."""
import argparse, csv, json, importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict

def q(x): return x.quantize(D('.01'), rounding=ROUND_HALF_UP)
def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    import hashlib
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def main(root):
    report=root/'reports/phase09l5a_development_fx_canonical_dataset.json'; g=load(report)
    w=(root/g['plan_path']).resolve(); m=(root/g['canonical_manifest_path']).resolve()
    require(g['validation_pass'] and g==load(w/'manifest.json') and m.is_relative_to(w) and digest(m)==g['canonical_manifest_sha256'],'Canonical gate failed')
    manifest=load(m); paths={}; hashes={m:digest(m),report:digest(report)}
    for t in manifest['tables']:
        p=(w/t['path']).resolve(); require(p.is_relative_to(w) and digest(p)==t['sha256'],'Checksum '+t['table']); paths[t['table']]=p; hashes[p]=t['sha256']
    require(len(paths)==53,'Table count')
    def rows(n): return read(paths[n])
    evidence={}
    for t in manifest['auxiliary_evidence']:
        p=(w/t['path']).resolve(); require(p.is_relative_to(w) and digest(p)==t['sha256'],'Evidence checksum'); hashes[p]=t['sha256']; evidence[p.name]=p
    valuation={(r['position_type'],r['position_id']):r for r in read(evidence['6_closing_fx_valuation.csv']) if r['position_type']!='bank'}
    used=set(); expected=defaultdict(lambda:D(0)); results={}
    for side in ('customer','supplier'):
        docs={}; events=[]; sign=D(1 if side=='customer' else -1)
        for typ in ('invoice','payment','credit_note'):
            for r in rows(side+'_'+typ+'s'):
                key=(typ,r[side+'_'+typ+'_id']); require(key not in docs,'Duplicate '+str(key))
                amount=D(r['amount']) if typ=='payment' else D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])+D(r['tax_amount'])
                rate=D(r['exchange_rate_to_gbp']); require(amount>0 and rate>0,'Invalid amount/rate')
                docs[key]=[amount,q(amount*rate),r['currency_code'],r['payment_date' if typ=='payment' else typ+'_date'],r[side+'_id']]
        def consume(key,r,amount,day):
            require(key in docs,'Missing document '+str(key)); d=docs[key]
            require(0<amount<=d[0] and d[2]==r['currency_code'] and day>=d[3],'Capacity/currency/date '+side+str(key))
            if r.get(side+'_id') not in (None,'','\\N'): require(r[side+'_id']==d[4],'Party mismatch')
            v=d[1] if amount==d[0] else q(d[1]*amount/d[0]); d[0]-=amount; d[1]-=v
        for typ in ('payment_allocation','credit_note_allocation','refund'):
            for r in rows(side+'_'+typ+'s'):
                day=r['refund_date' if typ=='refund' else 'allocation_date']; events.append((day,typ=='refund',typ,int(r[side+'_'+typ+'_id']),r))
        for day,_,typ,ident,r in sorted(events):
            amount=D(r['amount' if typ=='refund' else 'allocated_amount'])
            if typ=='refund':
                keys=[(t,r.get(side+'_'+t+'_id')) for t in ('payment','credit_note') if (t,r.get(side+'_'+t+'_id')) in docs]; require(len(keys)==1,'Refund source'); consume(keys[0],r,amount,day)
            else:
                require(r['allocation_type']=='APPLICATION','Unsupported reversal'); source=(typ.removesuffix('_allocation'),r[side+'_'+typ.removesuffix('_allocation')+'_id']); target=('invoice',r[side+'_invoice_id']); require(source in docs and target in docs and docs[source][4]==docs[target][4],'Allocation party mismatch'); consume(source,r,amount,day); consume(target,r,amount,day)
        counts=defaultdict(int); balances=defaultdict(lambda:D(0))
        for (typ,ident),(amount,value,cur,day,party) in docs.items():
            require(amount>=0 and value>=0 and (amount!=0 or value==0),'Residual carrying amount')
            if not amount: continue
            if cur!='GBP':
                key=(side+'_'+typ,ident); require(key in valuation,'Missing valuation '+str(key)); v=valuation[key]; require(D(v['remaining_foreign'])==amount and D(v['historical_carrying_gbp'])==value and v['currency_code']==cur,'Valuation mismatch '+str(key)); value=q(amount*D(v['exchange_rate_to_gbp'])); require(value==D(v['closing_value_gbp']),'Closing value mismatch'); used.add(key)
            code=('1200' if side=='customer' else '2100') if typ=='invoice' else ('2400' if side=='customer' else '1510')
            expected[code]+=value*sign*(1 if typ=='invoice' else -1); counts[typ]+=1; balances[typ]+=value
        results[side]={'documents':len(docs),'events':len(events),'open_counts':dict(counts),'closing_gbp':{k:str(v) for k,v in balances.items()}}
    require(used==set(valuation),'Unused valuation positions')
    codes={r['account_id']:r['account_code'] for r in rows('accounts')}; actual=defaultdict(lambda:D(0))
    for r in rows('journal_entry_lines'):
        code=codes[r['account_id']]
        if code in ('1200','2100','2400','1510'): actual[code]+=D(r['debit_amount_gbp'])-D(r['credit_amount_gbp'])
    controls={k:{'expected_signed_gbp':str(expected[k]),'ledger_signed_gbp':str(actual[k]),'difference_gbp':str(actual[k]-expected[k])} for k in ('1200','2100','2400','1510')}
    require(all(digest(p)==v for p,v in hashes.items()),'Inputs changed')
    passed=all(D(v['difference_gbp'])==0 for v in controls.values())
    result=dict(validation_pass=passed,profile='development',canonical_manifest_sha256=g['canonical_manifest_sha256'],results=results,controls=controls,foreign_open_positions=len(used),database_loaded=False,load_ready=False,scope='AR/AP document capacity and closing control accounts; no posting or full schema certification')
    dest=root/'reports/phase09l5b_development_fx_subledgers.json'; tmp=dest.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(dest); print(json.dumps(result,indent=2)); require(passed,'Control account differences; investigate before advancing')
if __name__=='__main__':
    a=argparse.ArgumentParser(); a.add_argument('--profile',choices=['development'],default='development'); a.parse_args(); main(Path(__file__).resolve().parents[2])
