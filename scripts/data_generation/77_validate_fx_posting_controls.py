"""Offline journal posting eligibility and bank matching audit; no database writes."""
import argparse, csv, json, hashlib
from pathlib import Path
from collections import Counter, defaultdict
from decimal import Decimal

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def num(r,k): return Decimal(r[k])
def yes(v): return v.lower() in ('true','t','1')
def audit(data):
    errors=Counter(); examples=[]; checks=Counter()
    def check(name,ok,key):
        checks[name]+=1
        if not ok:
            errors[name]+=1
            if len(examples)<100: examples.append({'control':name,'id':key})
    def index(t,k): return {r[k]:r for r in data[t]}
    j=index('journal_entries','journal_entry_id'); a=index('accounts','account_id'); p=index('fiscal_periods','fiscal_period_id'); l=index('journal_entry_lines','journal_entry_line_id'); b=index('bank_accounts','bank_account_id'); d=index('departments','department_id'); tx=index('bank_transactions','bank_transaction_id'); rec=index('bank_reconciliations','bank_reconciliation_id')
    counts=Counter(); balances=defaultdict(Decimal); bank_used=defaultdict(Decimal); ledger_used=defaultdict(Decimal)
    for k,r in l.items():
        jid=r['journal_entry_id']; counts[jid]+=1; balances[jid]+=num(r,'debit_amount_gbp')-num(r,'credit_amount_gbp'); ac=a[r['account_id']]
        check('active_postable_account',yes(ac['is_active']) and yes(ac['is_postable']),k)
        if r.get('department_id'): check('department_branch',d[r['department_id']]['branch_id']==r.get('branch_id'),k)
        if r.get('bank_account_id'):
            ba=b[r['bank_account_id']]; check('bank_gl_account',ba['account_id']==r['account_id'],k); check('bank_branch',ba['branch_id']==r.get('branch_id'),k)
    for k,r in j.items():
        period=p[r['fiscal_period_id']]; check('draft_journal',r['journal_status']=='DRAFT',k); check('open_posting_period',period['period_status']=='OPEN' and period['start_date']<=r['entry_date']<=period['end_date'],k); check('balanced_journal',counts[k]>=2 and balances[k]==0,k)
    for k,r in tx.items():
        ba=b[r['bank_account_id']]; check('bank_currency_date',r['currency_code']==ba['currency_code'] and r['transaction_date']>=ba['opening_balance_date'] and (not ba.get('closed_date') or r['transaction_date']<=ba['closed_date']),k)
    for k,r in rec.items():
        period=p[r['fiscal_period_id']]; check('draft_reconciliation',r['reconciliation_status']=='DRAFT',k); check('statement_period',r['statement_start_date']==period['start_date'] and r['statement_end_date']==period['end_date'],k)
    for r in data['bank_reconciliation_items']:
        k=r['bank_reconciliation_item_id']; h=rec[r['bank_reconciliation_id']]; t=tx[r['bank_transaction_id']]; line=l[r['journal_entry_line_id']]; journal=j[line['journal_entry_id']]; x=num(r,'bank_amount'); y=num(r,'ledger_amount'); cap=num(line,'debit_amount')-num(line,'credit_amount'); amount=num(t,'amount')
        check('bank_match_account_date',t['bank_account_id']==h['bank_account_id'] and h['statement_start_date']<=t['transaction_date']<=h['statement_end_date'],k)
        check('ledger_match_account_date',line.get('bank_account_id')==h['bank_account_id'] and journal['entry_date']<=h['statement_end_date'],k)
        check('match_sign_amount',x*amount>0 and y*cap>0 and x==y,k)
        bank_used[r['bank_transaction_id']]+=abs(x); ledger_used[r['journal_entry_line_id']]+=abs(y)
    for k,v in bank_used.items(): check('bank_match_capacity',v<=abs(num(tx[k],'amount')),k)
    for k,v in ledger_used.items(): check('ledger_match_capacity',v<=abs(num(l[k],'debit_amount')-num(l[k],'credit_amount')),k)
    return dict(validation_pass=not errors,checks=dict(checks),error_counts=dict(errors),error_examples=examples,journal_count=len(j),line_count=len(l),bank_transaction_count=len(tx),reconciliation_count=len(rec),matched_item_count=len(data['bank_reconciliation_items']))

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--profile',choices=['development'],default='development'); args=ap.parse_args(); root=Path(__file__).resolve().parents[2]; reports=root/'reports'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); prior=load(reports/'phase09l5d_development_fx_semantic_controls.json'); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); sha=digest(mp)
    require(mp.is_relative_to(w) and gate['validation_pass'] and gate==load(w/'manifest.json') and prior['validation_pass'] and sha==gate['canonical_manifest_sha256']==prior['canonical_manifest_sha256'],'Upstream gate failed')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); hashes={mp:sha,sp:digest(sp)}; data={}; needed=set('journal_entries journal_entry_lines accounts fiscal_periods bank_accounts departments bank_transactions bank_reconciliations bank_reconciliation_items'.split())
    for t in m['tables']:
        n=t['table']; path=(w/t['path']).resolve(); require(path.is_relative_to(w) and digest(path)==t['sha256'],'Checksum '+n); hashes[path]=t['sha256']
        if n not in needed: continue
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True); require(reader.fieldnames==t['columns'],'Header '+n); rows=[{k:('' if v==r'\N' else v) for k,v in r.items()} for r in reader]; require(len(rows)==t['rows'],'Row count '+n); data[n]=rows
    require(set(data)==needed,'Missing tables'); result=audit(data); require(all(digest(p)==v for p,v in hashes.items()),'Input drift'); result.update(profile=args.profile,canonical_manifest_sha256=sha,database_loaded=False,load_ready=False,scope='Offline journal eligibility and bank matching capacity; assumes posting_date=entry_date and approval before posting. No actual trigger execution, live schema drift, or other cross-table controls certified.')
    out=reports/'phase09l5e_development_fx_posting_controls.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2)); require(result['validation_pass'],'Posting eligibility violations; do not load')
if __name__=='__main__': main()
