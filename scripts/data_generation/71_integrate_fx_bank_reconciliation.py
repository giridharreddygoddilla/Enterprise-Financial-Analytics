"""Prepare currency-aware draft bank matches; preserve functional carrying values."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def signed(l,suffix=''):return D(l['debit_amount'+suffix])-D(l['credit_amount'+suffix])
def convert(l,t):
    a=D(t['amount']);v=signed(l,'_gbp');h.require(a*v>0,'Cash sign mismatch');h.require(t['exchange_rate_id'] not in ('',r'\N',None),'Missing rate ID')
    l.update(currency_code=t['currency_code'],exchange_rate_id=t['exchange_rate_id'],exchange_rate_to_gbp=t['exchange_rate_to_gbp'],debit_amount=str(max(a,D(0))),credit_amount=str(max(-a,D(0))))
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');w=(root/cap['workspace']).resolve();cal=(root/'data/calibration/development').resolve();m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(w.parent==cal and cap['validation_pass'] and h.digest(m)==cap['manifest_sha256'],'Capital gate');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']}
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def table(n):return h.read(w/tables[n]['path'])
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        s,sp=gate('4d5_development_fx_subledger_integration');b,bp=gate('4d6_development_fx_bank_integration');k,kp=gate('4d11_development_fx_bank_carrying');g,gp=gate('4e_development_fx_general_ledger');h.require(b['subledger_workspace']==s['plan_path'] and k['bank_workspace']==b['plan_path'],'Dependency mismatch')
        banks={x['bank_account_id']:x for x in h.read(sp/'bank_accounts.csv')};heads={x['journal_entry_id']:x for x in h.read(gp/'journal_entries.csv')};lines=h.read(gp/'journal_entry_lines.csv');index=defaultdict(list);opening=defaultdict(D);valuation=defaultdict(D);gl=defaultdict(D)
        for l in lines:
            bid=l.get('bank_account_id');
            if bid not in banks:continue
            j=heads[l['journal_entry_id']];key=j['posting_event_key'];v=signed(l,'_gbp');gl[bid]+=v;h.require(l['account_id']==banks[bid]['account_id'],'Bank account mismatch')
            if key.startswith('OPENING:'):opening[bid]+=v
            elif key.startswith('FX_REVALUE:'):valuation[bid]+=v
            else:index[key,bid,j['entry_date']].append(l)
        events={x['bank_transaction_id']:x for x in h.read(kp/'bank_fx_carrying_events.csv')};groups=defaultdict(list);used=set();converted=0;tx=h.read(bp/'bank_transactions.csv')
        for t in tx:
            bid=t['bank_account_id'];day=t['transaction_date'];a=D(t['amount']);key=t['transaction_reference'];kind=t['transaction_type'];key=t['external_reference'] if kind.startswith('TRANSFER_') else key+':SETTLEMENT' if kind=='EXPENSE' else key
            candidates=index[key,bid,day];h.require(len(candidates)==1,'Missing or ambiguous match '+key);l=candidates[0];lid=l['journal_entry_line_id'];h.require(lid not in used,'Duplicate match');used.add(lid)
            if t['currency_code']!='GBP':
                e=events[t['bank_transaction_id']];h.require(signed(l,'_gbp')==D(e['spot_signed_gbp'])+D(e['realised_gain_gbp']),'Carrying mismatch');convert(l,t);converted+=1
            h.require(signed(l)==a and l['currency_code']==banks[bid]['currency_code'],'Currency amount mismatch');groups[bid,day[:7]].append((t,l,key))
        h.require(used=={l['journal_entry_line_id'] for ls in index.values() for l in ls} and converted==len(events),'Unmatched cash lines')
        periods=sorted(table('fiscal_periods'),key=lambda x:x['start_date']);staff=defaultdict(list)
        for e in table('employees'):staff[e['branch_id']].append(e['employee_id'])
        headers=[];items=[];summary={}
        for bid,bank in sorted(banks.items(),key=lambda x:int(x[0])):
            balance=D(bank['opening_balance']);ledger=balance;h.require(opening[bid]==balance,'Opening mismatch');employee=staff[bank['branch_id']][0]
            for p in periods:
                start,end=p['start_date'],p['end_date'];op=balance;rid=len(headers)+1
                for t,l,key in sorted(groups[bid,start[:7]],key=lambda x:(x[0]['transaction_date'],int(x[0]['bank_transaction_id']))):
                    a=D(t['amount']);balance+=a;ledger+=signed(l);h.require(start<=t['transaction_date']<=end and balance==D(t['statement_balance']),'Statement mismatch');items.append(dict(bank_reconciliation_item_id=len(items)+1,bank_reconciliation_id=rid,bank_transaction_id=t['bank_transaction_id'],journal_entry_line_id=l['journal_entry_line_id'],matching_group_reference=key,item_type='MATCHED_TRANSACTION',bank_amount=str(a),ledger_amount=str(a),matching_method='SOURCE_EXACT',matching_status='MATCHED',matched_by_employee_id=employee,matched_at=end+'T23:59:59+00:00'))
                h.require(balance==ledger,'Monthly mismatch');headers.append(dict(bank_reconciliation_id=rid,reconciliation_reference=f'RECON-{bid}-{start[:7]}',bank_account_id=bid,fiscal_period_id=p['fiscal_period_id'],statement_start_date=start,statement_end_date=end,statement_opening_balance=str(op),statement_closing_balance=str(balance),ledger_closing_balance=str(ledger),reconciliation_status='DRAFT',prepared_by_employee_id=employee,prepared_at=end+'T23:59:59+00:00',notes='Account currency reconciliation; excludes functional-only revaluation; load after posting'))
            h.require(balance==D(b['bank_accounts'][bid]['closing']),'Closing mismatch');summary[bid]=dict(currency=bank['currency_code'],closing_foreign=str(balance),closing_gbp=str(gl[bid]))
        h.require(len(items)==len(tx) and sum(gl.values())==D(g['closing_cash_gbp']),'Final mismatch');h.require(all(h.digest(p)==v for p,v in hashes.items()),'Input changed')
        out=Path(tempfile.mkdtemp(prefix='fx_reconciliation_workspace_',dir=cal));files={}
        for name,rows in [('journal_entry_lines',lines),('bank_reconciliations',headers),('bank_reconciliation_items',items)]:
            f=out/(name+'.csv');fields=list(dict.fromkeys(key for row in rows for key in row))
            with f.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=fields,restval=r'\N');writer.writeheader();writer.writerows(rows)
            files[f.name]=h.digest(f)
        report=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],plan_path=str(out.relative_to(root)),gl_workspace=g['plan_path'],bank_workspace=b['plan_path'],reconciliation_count=len(headers),matched_items=len(items),converted_cash_lines=converted,bank_accounts=summary,sha256=files,baseline_unchanged=True,load_ready=False,database_loaded=False,fx_integration_complete=False,scope='Draft account-currency matches; spot rate metadata retained with historical GBP disposal carrying amounts; functional-only revaluations excluded. Database posting and semantic validation pending.')
        h.save(out/'manifest.json',report);h.save(reports/'phase09l4f_development_fx_bank_reconciliation.json',report);print(json.dumps(report,indent=2))
    finally:lock.unlink(missing_ok=True)
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
