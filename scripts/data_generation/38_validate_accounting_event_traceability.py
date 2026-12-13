"""Read-only event-to-draft-GL traceability for the GBP development dataset."""
import argparse,csv,json,hashlib,os
from pathlib import Path
from decimal import Decimal as D
from collections import Counter,defaultdict

EVENTS=dict(zip('inventory customer_invoices customer_payments supplier_invoices supplier_payments credit_notes_refunds expenses bank_transfers fixed_assets loans'.split(),'inventory customer_invoice customer_payment supplier_invoice supplier_payment credit_refund expense bank_transfer fixed_asset loan'.split()))
DIMS='branch_id department_id customer_id supplier_id product_id warehouse_id bank_account_id'.split()
IDS='inventory_movement_id customer_payment_allocation_id supplier_payment_allocation_id customer_invoice_id supplier_invoice_id customer_payment_id supplier_payment_id source_id expense_id bank_transfer_id asset_transaction_id loan_transaction_id'.split()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def rows(p):
    with p.open(encoding='utf-8',newline='') as f:return [{k:None if v==r'\N' else v for k,v in r.items()} for r in csv.DictReader(f)]
def amount(v):
    x=D(v);require(x.is_finite() and x>=0 and x==x.quantize(D('.01')),'Invalid money');return x

def expected(e,folder,prefix,accounts,banks):
    kind=e.get('event_type') or prefix.upper();source=prefix.upper()
    if folder=='credit_notes_refunds':source=e['party_type'].upper()+'_'+kind
    elif folder in ('customer_payments','supplier_payments') and kind=='ALLOCATION':source+='_ALLOCATION'
    elif folder=='inventory':source='INVENTORY_MOVEMENT'
    elif folder=='fixed_assets':source='FIXED_ASSET_TRANSACTION'
    elif folder=='loans':source='LOAN_TRANSACTION'
    sid=next((e[k] for k in IDS if e.get(k)),None);require(sid and int(sid)>0,'Missing source ID')
    if folder=='customer_invoices':pairs=[(e['receivable_account_code'],amount(e['receivable_gbp']),D(0)),(e['revenue_account_code'],D(0),amount(e['revenue_gbp'])),(e['vat_account_code'],D(0),amount(e['vat_gbp']))]
    elif folder=='supplier_invoices':pairs=[(e['grni_account_code'],amount(e['grni_gbp']),D(0)),(e['vat_account_code'],amount(e['vat_gbp']),D(0)),(e['payable_account_code'],D(0),amount(e['payable_gbp']))]
    else:pairs=[(e['debit_account_code'],amount(e['amount_gbp']),D(0)),(e['credit_account_code'],D(0),amount(e['amount_gbp']))]
    result=[]
    for code,dr,cr in pairs:
        if not(dr or cr):continue
        dim={k:e.get(k) or None for k in DIMS};dim['bank_account_id']=None;category=None
        if e.get('party_type'):dim[e['party_type']+'_id']=e['party_id']
        if code in banks:
            b=banks[code];dim.update(bank_account_id=b['bank_account_id'],branch_id=b['branch_id']);require(folder=='bank_transfers' or e.get('bank_account_id')==b['bank_account_id'],'Event bank mismatch')
            category={'fixed_assets':'INVESTING','loans':'FINANCING','bank_transfers':'INTERNAL_TRANSFER'}.get(folder,'OPERATING')
        result.append((accounts[code],dr,cr,category,*(dim[k] for k in DIMS)))
    require(len(result)>=2 and sum(x[1]-x[2] for x in result)==0,'Unbalanced expected event')
    return source,sid,Counter(result)

def signature(l):
    dr=amount(l['debit_amount_gbp']);cr=amount(l['credit_amount_gbp'])
    require((dr>0)!=(cr>0) and l['currency_code']=='GBP' and D(l['exchange_rate_to_gbp'])==1 and D(l['debit_amount'])==dr and D(l['credit_amount'])==cr,'Invalid journal line currency or amount')
    return (l['account_id'],dr,cr,l.get('cash_flow_category'),*(l.get(k) for k in DIMS))

def main(root,profile):
    reports=root/'reports';lock=reports/f'.generation_{profile}.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    out=reports/f'phase09k5a_{profile}_accounting_event_traceability.json'
    try:
        out.unlink(missing_ok=True);base=root/'data/generated'/profile;mp=base/'canonical_dataset_manifest.json';mh=digest(mp);m=load(mp);v=load(reports/f'phase09j5_{profile}_integrated_validation.json')
        require(m['profile']==v['profile']==profile and m['validation_pass'] and v['validation_pass'] and v['manifest_sha256']==mh,'Stale integrated validation')
        fingerprints={mp:mh};schema=root/'data/data_dictionary/schema_contract.json';fingerprints[schema]=m['schema_sha256'];paths={};manifests={}
        for t in m['tables']:
            p=root/t['path'];require(p.resolve().is_relative_to(base.resolve()),'Invalid path');fingerprints[p]=t['sha256'];paths[t['table']]=p
        for folder,h in m['upstream_manifest_sha256'].items():
            p=base/folder/'manifest.json';fingerprints[p]=h;manifests[folder]=load(p);require(manifests[folder]['profile']==profile and manifests[folder]['validation_pass'],'Invalid upstream manifest')
        for folder,prefix in EVENTS.items():
            name=prefix+'_accounting_events';fingerprints[base/folder/(name+'.csv')]=manifests[folder][name+'_sha256']
        for name in ('journal_entries','journal_entry_lines'):fingerprints[base/'opening_balances'/(name+'.csv')]=manifests['opening_balances']['sha256'][name]
        require(all(digest(p)==h for p,h in fingerprints.items()),'Input checksum mismatch')
        accounts={r['account_code']:r['account_id'] for r in rows(paths['accounts'])};codes={v:k for k,v in accounts.items()};banks={codes[b['account_id']]:b for b in rows(paths['bank_accounts'])};periods=rows(paths['fiscal_periods'])
        headers=rows(paths['journal_entries']);lines=rows(paths['journal_entry_lines']);bykey={h['posting_event_key']:h for h in headers};byid={h['journal_entry_id']:h for h in headers};require(len(bykey)==len(byid)==len(headers),'Duplicate journal key or ID')
        grouped=defaultdict(list)
        for l in lines:require(l['journal_entry_id'] in byid,'Orphan journal line');grouped[l['journal_entry_id']].append(l)
        require(len({l['journal_entry_line_id'] for l in lines})==len(lines),'Duplicate journal line ID')
        seen=set();counts={};linecounts={}
        opening=rows(base/'opening_balances/journal_entries.csv');openinglines=defaultdict(list)
        for l in rows(base/'opening_balances/journal_entry_lines.csv'):openinglines[l['journal_entry_id']].append(l)
        for h in opening:
            key=h['posting_event_key'];actual=bykey[key];require(key not in seen and all(actual.get(k)==val for k,val in h.items()),'Opening header mismatch '+key);seen.add(key)
            a=grouped[actual['journal_entry_id']];b=openinglines[h['journal_entry_id']];require(Counter(map(signature,a))==Counter(map(signature,b)),'Opening lines mismatch '+key)
        for folder,prefix in EVENTS.items():
            name=prefix+'_accounting_events';events=rows(base/folder/(name+'.csv'));require(len(events)==manifests[folder][name],'Event count mismatch');counts[folder]=len(events);linecounts[folder]=0
            for e in events:
                key=e['posting_event_key'];require(key not in seen and key in bykey,'Duplicate or missing event '+key);seen.add(key);h=bykey[key];source,sid,wanted=expected(e,folder,prefix,accounts,banks);day=e['posting_date'];p=[r['fiscal_period_id'] for r in periods if r['start_date']<=day<=r['end_date'] and r['period_status']=='OPEN'];require(len(p)==1,'Invalid event period '+key)
                require(all(h.get(k)==val for k,val in dict(source_type=source,source_id=sid,entry_date=day,fiscal_period_id=p[0],journal_type='SYSTEM',journal_status='DRAFT',functional_currency_code='GBP').items()),'Journal header mismatch '+key)
                actual=grouped[h['journal_entry_id']];require(Counter(map(signature,actual))==wanted,'Journal line mismatch '+key);linecounts[folder]+=len(actual)
        require(seen==set(bykey),'Unexpected journal');require(set(grouped)==set(byid),'Missing journal lines')
        for jid,ls in grouped.items():require(sorted(int(l['line_number']) for l in ls)==list(range(1,len(ls)+1)),'Invalid line numbering '+jid)
        require(counts==manifests['general_ledger']['event_counts'],'GL event counts mismatch');require(len(opening)==manifests['general_ledger']['opening_journals'],'Opening count mismatch');require(len(headers)==m['tables'][next(i for i,t in enumerate(m['tables']) if t['table']=='journal_entries')]['rows'],'Header count mismatch');require(len(lines)==sum(linecounts.values())+sum(map(len,openinglines.values())),'Line coverage mismatch')
        require(all(digest(p)==h for p,h in fingerprints.items()),'Inputs changed during validation')
        result=dict(validation_pass=True,profile=profile,manifest_sha256=mh,operational_events=sum(counts.values()),opening_journals=len(opening),journal_entries_checked=len(headers),journal_lines_checked=len(lines),event_counts=counts,event_line_counts=linecounts,missing_events=0,unexpected_journals=0,source_to_event_validated=False,database_loaded=False,semantic_mapping_complete=False,scope='Event CSV to draft GL mapping, amounts, dimensions, dates and opening journal comparison; not independent operational source-to-event reconstruction or PostgreSQL posting validation')
        tmp=out.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');tmp.replace(out);print(json.dumps(result,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
