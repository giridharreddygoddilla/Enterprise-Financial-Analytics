"""Materialise currency-matched bank transactions and opening journal lines."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import Counter
s=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(s);s.loader.exec_module(h)
def q(v):return v.quantize(D('.01'),rounding=ROUND_HALF_UP)
def index(rows,k):
    a={r[k]:r for r in rows};h.require(len(a)==len(rows),'Duplicate '+k);return a

def validate_gbp_cash(row, baseline, kind):
    """Compare monetary values numerically and omitted nullable FX IDs as NULL."""
    nulls = {None, '', r'\N'}
    numeric = {'amount', 'exchange_rate_to_gbp'}
    differences = []
    for field in sorted(set(row) | set(baseline)):
        a, b = row.get(field), baseline.get(field)
        if field in numeric and a not in nulls and b not in nulls:
            equal = D(a) == D(b)
        elif field == 'exchange_rate_id':
            equal = (a in nulls and b in nulls) or a == b
        else:
            equal = a == b
        if not equal:
            differences.append((field, b, a))
    h.require(not differences, f"GBP cash changed: {kind} {row[kind+'_id']}: {differences}")

def replay(oldbanks,banks,tx,sources):
    old=index(oldbanks,'bank_account_id');new=index(banks,'bank_account_id');original={k:D(r['opening_balance']) for k,r in old.items()};bal={k:D(r['opening_balance']) for k,r in new.items()};low=bal.copy();opening=bal.copy();seen=set();matched=set();out=[];gbp={k:D(0) for k in new}
    for r in sorted(tx,key=lambda x:(x['transaction_date'],int(x['bank_transaction_id']))):
        r=r.copy();k=r['bank_account_id'];v=D(r['amount']);ref=r['transaction_reference'];original[k]+=v;h.require(original[k]==D(r['statement_balance']),'Baseline statement mismatch');h.require(r['bank_transaction_id'] not in seen,'Duplicate transaction');seen.add(r['bank_transaction_id'])
        if ref in sources:
            x,sign,day=sources[ref];h.require(ref not in matched and r['transaction_date']==x[day],'Source date/identity mismatch '+ref);matched.add(ref);k=x['bank_account_id'];v=sign*D(x['amount']);h.require(v!=0,'Zero cash');r.update(bank_account_id=k,amount=str(v),currency_code=x['currency_code'],exchange_rate_to_gbp=x['exchange_rate_to_gbp'],exchange_rate_id=x.get('exchange_rate_id',r'\N'),statement_reference=f'SYN-{k}-{r["transaction_date"][:7].replace("-","")}')
        h.require(r['currency_code']==new[k]['currency_code'],'Bank currency mismatch');bal[k]+=v;low[k]=min(low[k],bal[k]);gbp[k]+=q(v*D(r['exchange_rate_to_gbp']));r['statement_balance']=str(bal[k]);out.append(r)
    h.require(matched==set(sources),'Unmatched foreign cash sources');h.require(all(low[k]>=(D(10000) if new[k]['currency_code']=='GBP' else D(0)) for k in new),'Liquidity reserve failed: '+str(low));return out,{k:dict(currency=new[k]['currency_code'],opening=str(opening[k]),minimum=str(low[k]),closing=str(bal[k]),net_transaction_value_gbp=str(gbp[k])) for k in new}

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();h.require(w.parent==cal and cap['validation_pass'] and cap==h.load(w/'reports/capital_integration_report.json'),'Capital gate');m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(h.digest(m)==cap['manifest_sha256'],'Manifest mismatch');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']};h.require(len(tables)==53,'Table count')
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        g=h.load(reports/'phase09l4d5_development_fx_subledger_integration.json');p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['subledger_csv_integration_complete'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Subledger gate')
        for n,v in g['sha256'].items():
            f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'Subledger checksum');hashes[f]=v
        def table(n):return h.read(w/tables[n]['path'])
        banks=h.read(p/'bank_accounts.csv');oldbanks=table('bank_accounts');sources={};counts=Counter()
        for kind,sign in [('customer_payment',1),('supplier_payment',-1),('customer_refund',-1),('supplier_refund',1)]:
            day='payment_date' if kind.endswith('payment') else 'refund_date';old=index(table(kind+'s'),kind+'_id');rows=h.read(p/(kind+'s.csv'));h.require(set(old)==set(index(rows,kind+'_id')),'Cash IDs changed')
            for r in rows:
                if r['currency_code']=='GBP':validate_gbp_cash(r,old[r[kind+'_id']],kind);continue
                ref=kind.upper()+':'+r[kind+'_id'];sources[ref]=(r,D(sign),day);counts[kind]+=1
        tx,stats=replay(oldbanks,banks,table('bank_transactions'),sources)
        headers=table('journal_entries');lines=table('journal_entry_lines');opening_ids={r['journal_entry_id'] for r in headers if r['journal_type']=='OPENING'};opening=[r.copy() for r in lines if r['journal_entry_id'] in opening_ids];accounts=index(h.read(p/'accounts.csv'),'account_id');changes=0
        for b in oldbanks:
            k=b['bank_account_id'];delta=D(index(banks,'bank_account_id')[k]['opening_balance'])-D(b['opening_balance']);
            if not delta:continue
            debit=[r for r in opening if r['bank_account_id']==k and D(r['debit_amount_gbp'])>0];h.require(len(debit)==1,'Opening bank debit missing');d=debit[0];credit=[r for r in opening if r['journal_entry_id']==d['journal_entry_id'] and accounts[r['account_id']]['account_code']=='3100'];h.require(len(credit)==1,'Opening equity credit missing');c=credit[0]
            for r,side in [(d,'debit'),(c,'credit')]:
                for field in (side+'_amount',side+'_amount_gbp'):r[field]=str(D(r[field])+delta)
            changes+=1
        h.require(sum(D(r['debit_amount_gbp'])-D(r['credit_amount_gbp']) for r in opening)==0,'Opening journal imbalance');out=Path(tempfile.mkdtemp(prefix='fx_bank_workspace_',dir=cal));files={}
        for name,rows in [('bank_transactions.csv',tx),('opening_journal_entries.csv',[r for r in headers if r['journal_entry_id'] in opening_ids]),('opening_journal_entry_lines.csv',opening)]:
            f=out/name;fields=list(rows[0]);fields+=sorted(set().union(*(r.keys() for r in rows))-set(fields))
            with f.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=fields,restval=r'\N');writer.writeheader();writer.writerows(rows)
            files[name]=h.digest(f)
        h.require(all(h.digest(f)==v for f,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],subledger_workspace=g['plan_path'],plan_path=str(out.relative_to(root)),bank_transactions=len(tx),foreign_cashflows=dict(counts),bank_accounts=stats,opening_journals_adjusted=changes,sha256=files,baseline_unchanged=True,bank_cash_replay_pass=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Physical bank transactions and opening journal subset only; fixed transfers, no bank revaluation or GL reconciliation. Do not load.');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d6_development_fx_bank_integration.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
