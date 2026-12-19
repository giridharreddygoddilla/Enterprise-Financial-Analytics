"""Phase 09L7K: append planned interim FX revaluation/reversal journals.

Preserve the Stage 125 headers and Stage 126 native-currency journal lines
byte-for-byte as a prefix. Append functional-GBP balanced draft journal
pairs; keep terminal valuation and every physical cash match unchanged.
Read the serialized candidates back and reconcile monthly statements.
No canonical data, SQL, source journals, or bank reconciliation edits.
"""
import argparse
import csv
import hashlib
import importlib.util
import io
import itertools
import json
import os
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULL=r'\N'
NULLS=(None,'',NULL)
CONTROL={'1200':'customer_id','2400':'customer_id','2100':'supplier_id','1510':'supplier_id'}

def module(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def require(ok,message):
    if not ok:
        raise ValueError(message)


def q(v):
    return v.quantize(D('.01'),rounding=ROUND_HALF_UP)


def index(rows,key):
    keyfun=key if callable(key) else lambda r:r[key]
    result={keyfun(r):r for r in rows}
    require(len(result)==len(rows),'Duplicate key')
    return result


def signed(r,suffix=''):
    return D(r['debit_amount'+suffix])-D(r['credit_amount'+suffix])


def read_fields(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        fields=csv.DictReader(f,strict=True).fieldnames
    require(bool(fields) and len(fields)==len(set(fields)),'Invalid CSV header '+str(path))
    return fields


def schema_fields(schema,table,fields):
    cols={r['name']:r for r in schema[table]['columns']}
    require(len(set(fields))==len(fields) and all(k in cols and cols[k]['insertable'] for k in fields),
            'Unexpected or noninsertable field in '+table)
    require(all(c['name'] in fields or c['nullable'] or c['default_expression'] or c['identity']
        or not c['insertable'] for c in cols.values()),'Required column omitted in '+table)


def yes(v):return str(v).lower() in ('true','1')


def append_rows(source,target,fields,rows):
    """Exact existing bytes preserved rather than silently reserializing."""
    with source.open('rb') as f:
        f.seek(-1,2)
        require(f.read(1)==b'\n','Source CSV lacks final newline')
    size=source.stat().st_size
    shutil.copyfile(source,target)
    with target.open('a',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,restval=NULL);w.writerows(rows)
    return size


def verify_appended(source,output,prefix_size,expected,fields,source_digest):
    """Read exact serialized appended rows, independently hash the source prefix."""
    h=hashlib.sha256()
    with output.open('rb') as stream:
        remaining=prefix_size
        while remaining:
            chunk=stream.read(min(remaining,1024*1024))
            require(bool(chunk),'Output truncated in original prefix')
            h.update(chunk);remaining-=len(chunk)
        require(h.hexdigest()==source_digest,'Original bytes altered '+source.name)
        with io.TextIOWrapper(stream,encoding='utf-8',newline='') as f:
            reader=csv.DictReader(f,fieldnames=fields,strict=True)
            count=0
            for row,wanted in itertools.zip_longest(reader,expected):
                require(row is not None and wanted is not None and row==wanted,'Appended row readback failed '+source.name)
                count+=1
    require(count==len(expected),'Appended CSV count mismatch')


def materialise(plan,positions,periods,accounts,banks,dimids,headerfields,linefields,first_jid,first_lineid,preparer):
    """Map each exact plan event to two GBP lines with original FX account on reversal."""
    bycode={x['account_code']:x for x in accounts.values()}
    pi={x['fiscal_period_id']:x for x in periods}
    period_dates={x['end_date']:i for i,x in enumerate(periods)}
    byposition=index(positions,lambda x:(x['valuation_date'],x['position_type'],x['position_id']))
    rows=index(plan,'posting_event_key')
    require(preparer in dimids['employee_id'],'Invalid journal preparer')
    expected={}
    for k,x in byposition.items():
        gain=D(x['net_fx_gain_gbp']);day,typ,ident=k;idx=period_dates[day]
        require(gain==D(x['position_sign'])*(D(x['closing_value_gbp'])-D(x['historical_carrying_gbp']))
            and D(x['closing_value_gbp'])==q(D(x['remaining_foreign'])*D(x['exchange_rate_to_gbp'])),
            'Monthly position calculation differs '+str(k))
        if idx==len(periods)-1 or not gain:continue
        tag=day+':'+typ+':'+ident
        expected['FX_REVALUE:INTERIM:'+tag]=(x,idx,gain,'INTERIM_REVALUATION')
        expected['FX_REVERSE:INTERIM:'+tag]=(x,idx+1,-gain,'INTERIM_REVERSAL')
    require(set(rows)==set(expected),'Interim journal plan does not match all eligible nonzero positions')
    # Preserve plan order, allocate every ID first so both events can link in the audit evidence.
    jidmap={r['posting_event_key']:str(first_jid+i) for i,r in enumerate(plan)}
    headers=[];lines=[];evidence=[];nextline=first_lineid
    for x in plan:
        key=x['posting_event_key'];pos,idx,amount,event=expected[key];pp=periods[idx]
        originalgain=D(pos['net_fx_gain_gbp'])
        fx_code='7300' if originalgain>0 else '7400'
        typ=pos['position_type'];ident=pos['position_id'];branch=pos['branch_id'];code=pos['account_code']
        original='FX_REVALUE:INTERIM:'+pos['valuation_date']+':'+typ+':'+ident
        reversal='FX_REVERSE:INTERIM:'+pos['valuation_date']+':'+typ+':'+ident
        day=pos['valuation_date'] if event=='INTERIM_REVALUATION' else pp['start_date']
        cid=pos['party_id'] if typ.startswith('customer_') else NULL
        sid=pos['party_id'] if typ.startswith('supplier_') else NULL
        bid=ident if typ=='bank' else NULL
        require(x['event_type']==event and x['fiscal_period_id']==pp['fiscal_period_id']
            and x['valuation_date']==pos['valuation_date'] and x['posting_date']==day and
            x['position_type']==typ and x['position_id']==ident and x['branch_id']==branch and
            x['currency_code']==pos['currency_code'] and x['original_revaluation_key']==original
            and x['customer_id']==cid and x['supplier_id']==sid and x['bank_account_id']==bid
            and x['control_account_code']==code and x['fx_account_code']==fx_code
            and D(x['control_signed_gbp'])==amount and D(x['fx_signed_gbp'])==-amount and amount==q(amount) and amount!=0
            and pp['start_date']<=day<=pp['end_date'] and pp['period_status']=='OPEN',
            'Exact posting plan mismatch '+key)
        require(branch in dimids['branch_id'],'Unknown FX branch')
        if bid not in NULLS:
            bank=banks[bid]
            require(bank['currency_code']==pos['currency_code'] and bank['branch_id']==branch
                and bank['account_id']==bycode[code]['account_id'] and pos['party_id'] in NULLS,
                'Bank FX valuation dimension mismatch '+key)
        else:
            require(typ in ('customer_invoice','customer_payment','customer_credit_note',
                            'supplier_invoice','supplier_payment','supplier_credit_note'),'Unknown monetary position type')
            control=('1200' if typ=='customer_invoice' else '2400' if typ.startswith('customer_')
                    else '2100' if typ=='supplier_invoice' else '1510')
            require(code==control and (cid in dimids['customer_id'] or sid in dimids['supplier_id']),
                    'AR/AP FX party or control dimension mismatch')
        jid=jidmap[key]
        h={f:NULL for f in headerfields}
        h.update(journal_entry_id=jid,journal_reference=f'JE-FXI-{int(jid):09}',fiscal_period_id=pp['fiscal_period_id'],
            entry_date=day,journal_type='SYSTEM',journal_status='DRAFT',functional_currency_code='GBP',
            posting_event_key=key,description=key,prepared_by_employee_id=preparer,is_system_generated='true',
            source_type='FX_REVALUATION',source_id=ident)
        require(set(h)==set(headerfields),'Header schema differs from Stage 125')
        headers.append(h)
        ids=[]
        for number,accountcode,value in ((1,code,amount),(2,fx_code,-amount)):
            account=bycode[accountcode]
            require(yes(account['is_active']) and yes(account['is_postable']),'Invalid FX posting account')
            lid=str(nextline);nextline+=1;ids.append(lid)
            row={f:NULL for f in linefields}
            row.update(journal_entry_line_id=lid,journal_entry_id=jid,line_number=str(number),
                account_id=account['account_id'],branch_id=branch,currency_code='GBP',exchange_rate_to_gbp='1',
                debit_amount=str(max(value,ZERO)),credit_amount=str(max(-value,ZERO)),
                debit_amount_gbp=str(max(value,ZERO)),credit_amount_gbp=str(max(-value,ZERO)),
                cash_flow_category=NULL,line_description=key)
            # Carry party dimensions on both control and gain/loss lines, just as Stage 125.
            row['customer_id']=cid;row['supplier_id']=sid
            row['bank_account_id']=bid if number==1 else NULL
            require(set(row)==set(linefields),'Journal line schema differs from Stage 126')
            lines.append(row)
        evidence.append(dict(posting_event_key=key,event_type=event,journal_entry_id=jid,
            control_journal_entry_line_id=ids[0],fx_journal_entry_line_id=ids[1],
            paired_journal_entry_id=jidmap[reversal if event=='INTERIM_REVALUATION' else original],
            original_revaluation_key=original,posting_date=day,fiscal_period_id=pp['fiscal_period_id'],
            position_type=typ,position_id=ident,control_account_code=code,fx_account_code=fx_code,
            control_signed_gbp=str(amount),fx_signed_gbp=str(-amount)))
    require(len(lines)==2*len(headers)==2*len(plan),'Incorrect journal pair counts')
    return headers,lines,evidence


def write_csv(path,rows):
    require(bool(rows),'Empty FX evidence '+str(path))
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')
    audit=module(scripts/'127_validate_learning_fx_financial_statements.py','stage127')
    planner=module(scripts/'128_plan_learning_monthly_fx_revaluation.py','stage128')

    reports=root/'reports'
    names=('phase09l6z_learning_ageing_financial_integration.json','phase09l7a_learning_fx_pricing_plan.json',
        'phase09l7b_learning_fx_subledger_cashflow_plan.json','phase09l7c_learning_fx_commercial_subledger_integration.json',
        'phase09l7d_learning_fx_bank_integration.json','phase09l7e_learning_fx_inventory_procurement.json',
        'phase09l7f_learning_fx_gains_losses.json','phase09l7g_learning_fx_general_ledger.json')
    bp,pp,sp,cp,kp,ip,vp,gp=(reports/n for n in names)
    hashes={f:age.sha(f) for f in (bp,pp,sp,cp,kp,ip,vp,gp)}
    b,p,s,c,bank,i,v,gl=(age.load(f) for f in (bp,pp,sp,cp,kp,ip,vp,gp))
    require(all(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256'] and not r['database_loaded']
        for r in (b,p,s,c,bank,i,v,gl))
        and all(r['baseline_unchanged'] for r in (p,s,c,bank,i,v,gl))
        and bank['bank_cash_replay_pass'] and bank['opening_funding_reconciled'] and bank['bank_funding_final']
        and v['bank_carrying_values_complete'] and v['terminal_valuation_complete']
        and gl['general_ledger_reconstruction_complete'] and gl['balanced_draft_journals_pass']
        and gl['bank_functional_carrying_reconciliation_pass'] and gl['subledger_control_pass']
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]==c['pricing_plan_sha256']
        and c['subledger_plan_sha256']==hashes[sp]==bank['subledger_plan_sha256']==v['subledger_plan_sha256']
        and bank['commercial_integration_sha256']==hashes[cp]==i['commercial_integration_sha256']==v['commercial_integration_sha256']==gl['commercial_integration_sha256']
        and i['bank_integration_sha256']==hashes[kp]==v['bank_integration_sha256']==gl['bank_integration_sha256']
        and v['inventory_procurement_sha256']==hashes[ip]==gl['inventory_procurement_sha256']
        and gl['fx_valuation_sha256']==hashes[vp] and gl['valuation_workspace']==v['plan_path']
        and gl['commercial_workspace']==v['commercial_workspace']==i['commercial_workspace']==bank['commercial_workspace']==c['plan_path']
        and gl['bank_workspace']==v['bank_workspace']==i['bank_workspace']==bank['plan_path']
        and gl['inventory_workspace']==v['inventory_workspace']==i['plan_path']
        and bank['subledger_plan_path']==c['subledger_plan_path']==s['plan_path']
        and c['pricing_plan_path']==p['plan_path']==s['pricing_plan_path'],'FX dependency chain failed')
    cal=(root/'data/calibration/learning').resolve();w=(root/b['workspace']).resolve()
    require(w.parent==cal and w.name.startswith('ageing_financial_learning_'),'Unsafe baseline path')
    def gate(r,prefix,count):
        path=(root/r['plan_path']).resolve()
        require(path.parent==cal and path.name.startswith(prefix) and r==age.load(path/'manifest.json')
            and len(r['sha256'])==count,'Incorrect candidate manifest')
        hashes[path/'manifest.json']=age.sha(path/'manifest.json')
        for name,h in r['sha256'].items():
            f=(path/name).resolve()
            require(f.parent==path and age.sha(f)==h,'Candidate checksum mismatch '+name)
            hashes[f]=h
        return path
    rp=reports/'phase09l7h_learning_fx_bank_reconciliation.json'
    r=age.load(rp);hashes[rp]=age.sha(rp)
    require(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and r['configuration_sha256']==b['configuration_sha256']
        and r['general_ledger_sha256']==hashes[gp] and r['fx_valuation_sha256']==hashes[vp]
        and r['bank_integration_sha256']==hashes[kp] and r['commercial_integration_sha256']==hashes[cp]
        and r['gl_workspace']==gl['plan_path'] and r['valuation_workspace']==v['plan_path']
        and r['commercial_workspace']==c['plan_path'] and r['bank_workspace']==bank['plan_path']
        and r['baseline_unchanged'] and r['native_monthly_reconciliation_pass']
        and r['functional_trial_balance_unchanged'] and r['native_bank_lines_complete']
        and r['spot_cash_arithmetic_pass'] and r['bank_reconciliation_candidate_complete']
        and not r['database_loaded'] and not r['interim_revaluation_complete'],
        'Stage 126 dependency chain failed')
    rd=gate(r,'fx_learning_reconciliation_',3)
    fp=reports/'phase09l7i_learning_fx_financial_statements.json'
    fs=age.load(fp);hashes[fp]=age.sha(fp)
    require(fs['validation_pass'] and fs['profile']=='learning' and fs['workspace']==b['workspace']
        and fs['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and fs['configuration_sha256']==b['configuration_sha256']
        and fs['commercial_integration_sha256']==hashes[cp] and fs['bank_integration_sha256']==hashes[kp]
        and fs['fx_valuation_sha256']==hashes[vp] and fs['general_ledger_sha256']==hashes[gp]
        and fs['bank_reconciliation_sha256']==hashes[rp]
        and fs['commercial_workspace']==c['plan_path'] and fs['bank_workspace']==bank['plan_path']
        and fs['valuation_workspace']==v['plan_path'] and fs['gl_workspace']==gl['plan_path']
        and fs['reconciliation_workspace']==r['plan_path']
        and fs['financial_statement_validation_pass'] and fs['terminal_party_control_pass']
        and fs['monthly_spot_cash_bridge_pass'] and fs['baseline_unchanged']
        and fs['fx_financial_statements_validated'] and not fs['interim_revaluation_complete']
        and not fs['database_loaded'],'Stage 127 dependency chain failed')
    fd=gate(fs,'fx_learning_statements_',4)
    jp=reports/'phase09l7j_learning_monthly_fx_revaluation_plan.json'
    j=age.load(jp);hashes[jp]=age.sha(jp)
    require(j['validation_pass'] and j['profile']=='learning' and j['workspace']==b['workspace']
        and j['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and j['configuration_sha256']==b['configuration_sha256']
        and j['commercial_integration_sha256']==hashes[cp] and j['bank_integration_sha256']==hashes[kp]
        and j['fx_valuation_sha256']==hashes[vp] and j['general_ledger_sha256']==hashes[gp]
        and j['bank_reconciliation_sha256']==hashes[rp] and j['financial_statements_sha256']==hashes[fp]
        and j['commercial_workspace']==c['plan_path'] and j['bank_workspace']==bank['plan_path']
        and j['valuation_workspace']==v['plan_path'] and j['gl_workspace']==gl['plan_path']
        and j['reconciliation_workspace']==r['plan_path'] and j['statements_workspace']==fs['plan_path']
        and j['monthly_historical_control_pass'] and j['monthly_bank_control_pass']
        and j['terminal_position_reproduction_pass'] and j['monthly_remeasured_balance_sheet_pass']
        and j['monthly_remeasured_cash_flow_bridge_pass'] and j['terminal_financial_totals_preserved']
        and j['interim_revaluation_plan_complete'] and not j['interim_revaluation_complete']
        and j['baseline_unchanged'] and not j['database_loaded'],'Stage 128 dependency chain failed')
    jd=gate(j,'fx_learning_monthly_revaluation_',4)
    gate(p,'fx_learning_pricing_',8);gate(s,'fx_learning_subledger_',4)
    cd=gate(c,'fx_learning_commercial_',22);bd=gate(bank,'fx_learning_bank_',3)
    gate(i,'fx_learning_inventory_',5);vd=gate(v,'fx_learning_valuation_',6);gd=gate(gl,'fx_learning_gl_',3)
    base=w/'data/generated/learning';mp=base/'canonical_dataset_manifest.json';cfgp=w/'config/learning.json'
    hashes.update({mp:age.sha(mp),cfgp:age.sha(cfgp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
        all(r['configuration_sha256']==hashes[cfgp] for r in (b,p,c,bank,i,v,gl)),'Baseline manifest/configuration changed')
    m,cfg=age.load(mp),age.load(cfgp)
    require(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and
        m['table_count']==len(m['tables'])==53 and m['total_rows']==b['total_rows'],'Baseline manifest coverage')
    paths={};counts={}
    for t in m['tables']:
        f=(w/t['path']).resolve()
        require(f.is_relative_to(base) and t['table'] not in paths and age.sha(f)==t['sha256'],'Baseline CSV changed '+t['table'])
        paths[t['table']]=f;counts[t['table']]=t['rows'];hashes[f]=t['sha256']
    require(sum(counts.values())==m['total_rows'],'Baseline row total mismatch')
    for folder,digest in m['upstream_manifest_sha256'].items():
        f=(base/folder/'manifest.json').resolve()
        require(f.is_relative_to(base) and age.sha(f)==digest,'Upstream manifest changed')
        hashes[f]=digest
    schema_path=w/'data/data_dictionary/schema_contract.json'
    require(age.sha(schema_path)==m['schema_sha256'],'Baseline schema contract changed')
    hashes[schema_path]=m['schema_sha256']
    schema={t['table_name']:t for t in age.load(schema_path)['tables']}
    require(set(schema)==set(paths),'Schema table coverage mismatch')
    def old_table(n):
        data=list(age.rows(paths[n]))
        require(len(data)==counts[n],'Baseline row count mismatch '+n)
        return data
    def candidate(path,report,n):
        data=list(age.rows(path/(n+'.csv')))
        require(len(data)==report['row_counts'][n],'Candidate row count mismatch '+n)
        return data
    accounts=index(candidate(cd,c,'accounts'),'account_id')
    codes=index(list(accounts.values()),'account_code')
    banks=index(candidate(cd,c,'bank_accounts'),'bank_account_id')
    bankbyaccount={x['account_id']:k for k,x in banks.items()}
    bankcodes={accounts[k]['account_code'] for k in bankbyaccount}
    require(len(accounts)==69 and len(banks)==len(bankbyaccount)==14,'Account coverage differs')
    dimids={k:index(old_table(t),k) for k,t in (('branch_id','branches'),('employee_id','employees'),
        ('customer_id','customers'),('supplier_id','suppliers'))}
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    pi=index(periods,'fiscal_period_id')
    require(len(periods)==60 and periods[0]['start_date']==cfg['start_date'] and periods[-1]['end_date']==cfg['end_date']
        and all(date.fromisoformat(x['end_date'])+timedelta(days=1)==date.fromisoformat(y['start_date'])
            for x,y in zip(periods,periods[1:])) and all(x['period_status']=='OPEN' for x in periods),'Fiscal period coverage failed')
    # Gate the actual rate IDs/values, not just serialized journal plan totals.
    positions=candidate(jd,j,'monthly_fx_positions');plan=candidate(jd,j,'interim_fx_journal_plan')
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Historical spot rate coverage changed')
    ratecache={(pp['fiscal_period_id'],cur):fx.spot(age,rates,cur,pp['end_date']) for pp in periods for cur in ('EUR','USD')}
    for x in positions:
        pid=x['fiscal_period_id'];rd_,rid,rate=ratecache[pid,x['currency_code']]
        require(x['valuation_date']==pi[pid]['end_date'] and x['rate_date']==rd_ and
            x['exchange_rate_id']==rid and D(x['exchange_rate_to_gbp'])==rate,'Monthly rate/period differs')
    regenerated,_=planner.plan_journals(periods,positions)
    require(regenerated==plan and len(plan)==j['planned_journal_count'] and len(plan)==
        j['interim_revaluation_journal_count']+j['interim_reversal_journal_count'],'Exact validated plan cannot be reproduced')
    hp=gd/'journal_entries.csv';lp=rd/'journal_entry_lines.csv'
    headerfields=read_fields(hp);linefields=read_fields(lp)
    schema_fields(schema,'journal_entries',headerfields);schema_fields(schema,'journal_entry_lines',linefields)
    headers={};headerkeys=set();references=set();preparer=None;maxjid=0
    print('Checking original draft headers and native-currency lines...',flush=True)
    for h in age.rows(hp):
        ident=h['journal_entry_id'];key=h['posting_event_key'];pid=h['fiscal_period_id'];day=h['entry_date']
        require(ident not in headers and key not in headerkeys and h['journal_reference'] not in references and
            h['journal_status']=='DRAFT' and h['functional_currency_code']=='GBP' and pi[pid]['start_date']<=day<=pi[pid]['end_date'],
            'Invalid original journal header '+ident)
        headers[ident]=(pid,key,day);headerkeys.add(key);references.add(h['journal_reference']);maxjid=max(maxjid,int(ident))
        if preparer is None:preparer=h['prepared_by_employee_id']
    require(len(headers)==fs['journal_count']==gl['journal_count'],'Header count differs')
    tx=index(candidate(bd,bank,'bank_transactions'),'bank_transaction_id')
    rec=index(candidate(rd,r,'bank_reconciliations'),'bank_reconciliation_id')
    items=index(candidate(rd,r,'bank_reconciliation_items'),'journal_entry_line_id')
    require(len(items)==len(tx)==r['matched_items'] and len(rec)==840
        and {x['bank_transaction_id'] for x in items.values()}==set(tx),'Existing reconciliation coverage differs')
    # Preserve bank match IDs and all original accounting amounts; only append new GBP journals.
    oldbal=Counter();turn=defaultdict(lambda:[ZERO,ZERO]);monthbal=defaultdict(Counter)
    oldids=set();jnet=Counter();jlinecount=Counter();maxlid=0;seen_matches=set()
    for x in age.rows(lp):
        lid=x['journal_entry_line_id'];jid=x['journal_entry_id'];aid=x['account_id'];pid,key,day=headers[jid]
        require(lid not in oldids,'Duplicate original journal line '+lid)
        oldids.add(lid);maxlid=max(maxlid,int(lid))
        dr=D(x['debit_amount_gbp']);cr=D(x['credit_amount_gbp']);value=dr-cr
        require(dr>=0 and cr>=0 and (dr>0)!=(cr>0) and dr==q(dr) and cr==q(cr),'Invalid original journal value')
        code=accounts[aid]['account_code'];oldbal[code]+=value
        turn[code][0]+=dr;turn[code][1]+=cr;monthbal[pid][code]+=value;jnet[jid]+=value;jlinecount[jid]+=1
        bid=bankbyaccount.get(aid)
        require((bid is None and x.get('bank_account_id') in NULLS) or
            (bid is not None and x['bank_account_id']==bid and x['branch_id']==banks[bid]['branch_id']),'Bank line dimension mismatch')
        if lid in items:
            item=items[lid];tid=item['bank_transaction_id'];t=tx[tid];re=rec[item['bank_reconciliation_id']]
            require(tid not in seen_matches and bid==t['bank_account_id']==re['bank_account_id']
                and pid==re['fiscal_period_id'] and day==t['transaction_date'] and x['currency_code']==t['currency_code']
                and key==item['matching_group_reference'] and signed(x)==D(t['amount'])==D(item['bank_amount'])==D(item['ledger_amount'])
                and item['item_type']=='MATCHED_TRANSACTION' and item['matching_status']=='MATCHED',
                'Original physical bank match differs '+lid)
            seen_matches.add(tid)
        elif bid is not None:
            require((key.startswith('OPENING:') or key.startswith('FX_REVALUE:')) and x.get('cash_flow_category') in NULLS,
                'Unmatched physical cash line '+lid)
        if len(oldids)%200000==0:print('  Original lines checked:',len(oldids),flush=True)
    require(len(oldids)==fs['journal_line_count'] and seen_matches==set(tx)
        and set(jnet)==set(headers) and all(x==0 and jlinecount[k]>=2 for k,x in jnet.items()),'Original journal/cash coverage mismatch')
    oldtrial=index(candidate(gd,gl,'trial_balance'),'account_code')
    require(set(oldtrial)==set(codes),'Original trial balance coverage differs')
    for code,x in oldtrial.items():
        require(oldbal[code]==D(x['closing_debit_gbp'])-D(x['closing_credit_gbp'])
            and turn[code]==[D(x['debit_turnover_gbp']),D(x['credit_turnover_gbp'])],'Original trial balance differs '+code)
    print('Materialising',len(plan),'new paired interim journals...',flush=True)
    newheaders,newlines,evidence=materialise(plan,positions,periods,accounts,banks,dimids,
        headerfields,linefields,maxjid+1,maxlid+1,preparer)
    newids=index(newheaders,'journal_entry_id');newkeys={x['posting_event_key'] for x in newheaders}
    require(not newkeys&headerkeys and not set(newids)&set(headers)
        and not {x['journal_reference'] for x in newheaders}&references
        and len(newkeys)==len(newheaders) and len(newlines)==j['planned_journal_line_count'],'New header collision or count mismatch')
    new_line_ids=index(newlines,'journal_entry_line_id')
    require(not set(new_line_ids)&oldids,'New line IDs collide with original IDs')
    # Candidate tables retain source bytes and append the newly generated rows.
    out=Path(tempfile.mkdtemp(prefix='fx_learning_monthly_gl_',dir=cal))
    targeth=out/'journal_entries.csv';targetl=out/'journal_entry_lines.csv'
    prefixh=append_rows(hp,targeth,headerfields,newheaders)
    prefixl=append_rows(lp,targetl,linefields,newlines)
    verify_appended(hp,targeth,prefixh,newheaders,headerfields,hashes[hp])
    verify_appended(lp,targetl,prefixl,newlines,linefields,hashes[lp])
    print('Reconciling serialized monthly journal effects and trial balance...',flush=True)
    # Read the actual appended journal lines from disk, not the posting plan.
    newmov=defaultdict(Counter);finalbal=oldbal.copy();newnet=Counter();newseq=defaultdict(list);newbank=Counter();newparty=Counter()
    last_count=0
    with targetl.open('rb') as stream:
        stream.seek(prefixl)
        with io.TextIOWrapper(stream,encoding='utf-8',newline='') as f:
            for x in csv.DictReader(f,fieldnames=linefields,strict=True):
                last_count+=1;lid=x['journal_entry_line_id'];jid=x['journal_entry_id'];h=newids[jid]
                pid=h['fiscal_period_id'];code=accounts[x['account_id']]['account_code']
                dr=D(x['debit_amount_gbp']);cr=D(x['credit_amount_gbp']);value=dr-cr
                require(lid not in oldids and lid not in items and dr>=0 and cr>=0 and
                    (dr>0)!=(cr>0) and dr==q(dr)==D(x['debit_amount']) and cr==q(cr)==D(x['credit_amount'])
                    and x['currency_code']=='GBP' and D(x['exchange_rate_to_gbp'])==1 and
                    x.get('exchange_rate_id') in NULLS and x.get('cash_flow_category') in NULLS,
                    'New journal not functional-only '+lid)
                newnet[jid]+=value;newseq[jid].append(int(x['line_number']))
                finalbal[code]+=value;newmov[pid][code]+=value;monthbal[pid][code]+=value
                turn[code][0]+=dr;turn[code][1]+=cr
                if x['bank_account_id'] not in NULLS:
                    bid=x['bank_account_id'];require(bankbyaccount.get(x['account_id'])==bid,'New bank dimension mismatch')
                    newbank[bid]+=value
                if code in CONTROL:newparty[code,x[CONTROL[code]]]+=value
    require(last_count==len(newlines) and set(newnet)==set(newids) and all(n==0 and newseq[k]==[1,2] for k,n in newnet.items())
        and all(x==0 for x in newbank.values()) and all(x==0 for x in newparty.values()) and
        all(finalbal[k]==oldbal[k] for k in set(finalbal)|set(oldbal)), 'New journal pairing or terminal balances differ')
    # Cross-check exact original/reversal IDs and opposite monetary and FX legs.
    ev=index(evidence,'journal_entry_id')
    for k,x in ev.items():
        other=ev[x['paired_journal_entry_id']]
        require(other['paired_journal_entry_id']==k and other['original_revaluation_key']==x['original_revaluation_key']
            and other['event_type']!=x['event_type'] and other['control_account_code']==x['control_account_code']
            and other['fx_account_code']==x['fx_account_code']
            and D(other['control_signed_gbp'])==-D(x['control_signed_gbp']) and D(other['fx_signed_gbp'])==-D(x['fx_signed_gbp']),
            'Reversal audit linkage mismatch '+k)
    planned=index(candidate(jd,j,'monthly_fx_statement_bridge'),'fiscal_period_id')
    controlrows=candidate(jd,j,'monthly_fx_control_reconciliation')
    controlmap=index(controlrows,lambda x:(x['fiscal_period_id'],x['account_code'],x['party_or_bank_id']))
    require(set(planned)==set(pi) and len(controlmap)==60*(len(CONTROL)+len(banks)),'Monthly FX evidence coverage mismatch')
    original_months=index(candidate(fd,fs,'monthly_financial_statement_validation'),'fiscal_period_id')
    cumul=Counter();monthly=[];prior_cash=D(fs['cash_flow_statement_gbp']['opening_cash'])
    for period in periods:
        pid=period['fiscal_period_id'];pr=planned[pid];orig=original_months[pid]
        cumul.update(monthbal[pid]);periodfs=audit.statement(monthbal[pid],codes);closefs=audit.statement(cumul,codes)
        cash=sum((cumul[k] for k in bankcodes),ZERO)
        bankdelta=sum((newmov[pid][k] for k in bankcodes),ZERO)
        exchange=D(orig['realised_bank_fx_effect'])+D(orig['terminal_bank_fx_effect'])+bankdelta
        flows=sum((D(orig[k]) for k in ('operating_cash_flow','investing_cash_flow','financing_cash_flow','net_internal_transfers')),ZERO)
        require(periodfs['profit_before_tax']==D(pr['remeasured_profit_before_tax_gbp'])
            and periodfs['net_fx_gain']==D(pr['remeasured_month_fx_gain_gbp'])
            and closefs['assets']==D(pr['closing_assets_gbp']) and closefs['liabilities']==D(pr['closing_liabilities_gbp'])
            and closefs['equity']==D(pr['closing_equity_gbp']) and cash==D(pr['closing_cash_gbp'])
            and exchange==D(pr['exchange_effect_on_cash_gbp']) and prior_cash==D(pr['opening_cash_gbp'])
            and prior_cash+flows+exchange==cash,'Monthly integrated statements differ '+pid)
        for code in CONTROL:
            k=pid,code,'ALL'
            require(cumul[code]==D(controlmap[k]['remeasured_signed_gbp']),'Monthly integrated control differs '+str(k))
        for bid,bk in banks.items():
            code=accounts[bk['account_id']]['account_code'];k=pid,code,bid
            require(cumul[code]==D(controlmap[k]['remeasured_signed_gbp']),'Monthly integrated bank value differs '+str(k))
        debits=sum((max(a,ZERO) for a in cumul.values()),ZERO);credits=sum((max(-a,ZERO) for a in cumul.values()),ZERO)
        require(debits==credits,'Monthly trial balance mismatch')
        monthly.append(dict(fiscal_period_id=pid,period_start=period['start_date'],period_end=period['end_date'],
            net_revenue=periodfs['net_revenue'],gross_profit=periodfs['gross_profit'],ebitda=periodfs['ebitda'],
            ebit=periodfs['ebit'],net_fx_gain=periodfs['net_fx_gain'],profit_before_tax=periodfs['profit_before_tax'],
            closing_assets=closefs['assets'],closing_liabilities=closefs['liabilities'],closing_equity=closefs['equity'],
            opening_cash=prior_cash,operating_cash_flow=orig['operating_cash_flow'],investing_cash_flow=orig['investing_cash_flow'],
            financing_cash_flow=orig['financing_cash_flow'],exchange_effect_on_cash=exchange,closing_cash=cash,
            closing_trial_balance_debit=debits,closing_trial_balance_credit=credits,
            trial_balance_difference=debits-credits,balance_sheet_difference=closefs['balance_sheet_difference'],
            cash_flow_difference=prior_cash+flows+exchange-cash))
        prior_cash=cash
    require(all(cumul[k]==finalbal[k] for k in set(cumul)|set(finalbal)),'Cumulative trial balance mismatch')
    final=audit.statement(finalbal,codes);baseline=fs['financial_statements_gbp']
    require(all(final[k]==D(baseline[k]) for k in final) and prior_cash==D(baseline['closing_cash'])
        and sum((x['profit_before_tax'] for x in monthly),ZERO)==D(baseline['profit_before_tax'])
        and sum((x['net_fx_gain'] for x in monthly),ZERO)==D(baseline['net_fx_gain'])
        and sum((x['exchange_effect_on_cash'] for x in monthly),ZERO)==D(fs['cash_flow_statement_gbp']['exchange_effect_on_cash']),
        'Interim journals altered terminal/cumulative financial totals')
    tb=[dict(account_code=code,account_name=acct['account_name'],debit_turnover_gbp=str(turn[code][0]),
        credit_turnover_gbp=str(turn[code][1]),closing_debit_gbp=str(max(finalbal[code],ZERO)),
        closing_credit_gbp=str(max(-finalbal[code],ZERO))) for code,acct in sorted(codes.items())]
    dr=sum((D(x['debit_turnover_gbp']) for x in tb),ZERO);cr=sum((D(x['credit_turnover_gbp']) for x in tb),ZERO)
    require(dr==cr,'Full journal turnover unbalanced')
    outputs={'trial_balance.csv':tb,'interim_fx_posting_evidence.csv':evidence,'monthly_fx_ledger_validation.csv':monthly}
    for name,rows in outputs.items():
        write_csv(out/name,rows);check=list(age.rows(out/name))
        require(len(check)==len(rows) and all(all(x[k]==str(val) for k,val in y.items()) for x,y in zip(check,rows)),
            'Output evidence readback differs '+name)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    files={x.name:age.sha(x) for x in (targeth,targetl,*(out/n for n in outputs))}
    final_debit=sum((max(a,ZERO) for a in finalbal.values()),ZERO);final_credit=sum((max(-a,ZERO) for a in finalbal.values()),ZERO)
    require(final_debit==final_credit==D(baseline['closing_trial_balance_debit']),'Terminal closing trial balance differs')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        fx_valuation_sha256=hashes[vp],general_ledger_sha256=hashes[gp],bank_reconciliation_sha256=hashes[rp],
        financial_statements_sha256=hashes[fp],monthly_revaluation_plan_sha256=hashes[jp],
        commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],valuation_workspace=v['plan_path'],
        gl_workspace=gl['plan_path'],reconciliation_workspace=r['plan_path'],statements_workspace=fs['plan_path'],
        monthly_revaluation_workspace=j['plan_path'],plan_path=str(out.relative_to(root)),
        table_count=2,evidence_file_count=len(outputs),
        row_counts=dict(journal_entries=len(headers)+len(newheaders),journal_entry_lines=len(oldids)+len(newlines),
            **{Path(n).stem:len(val) for n,val in outputs.items()}),
        original_journal_count=len(headers),original_line_count=len(oldids),new_journal_count=len(newheaders),
        new_line_count=len(newlines),journal_count=len(headers)+len(newheaders),journal_line_count=len(oldids)+len(newlines),
        interim_revaluation_journal_count=j['interim_revaluation_journal_count'],
        interim_reversal_journal_count=j['interim_reversal_journal_count'],
        preserved_bank_matches=len(seen_matches),bank_reconciliation_headers_preserved=len(rec),
        preserved_original_header_ids=len(headers),preserved_original_line_ids=len(oldids),
        original_header_bytes_preserved=True,original_line_bytes_preserved=True,all_new_journals_balanced=True,
        reversal_pair_reconciliation_pass=True,native_bank_matches_unchanged=True,
        monthly_financial_statement_checks=len(monthly),monthly_control_checks=len(controlrows),
        monthly_integrated_balance_sheet_pass=True,monthly_integrated_cash_flow_pass=True,
        monthly_integrated_control_pass=True,terminal_financial_totals_preserved=True,
        closing_trial_balance_debit_gbp=final_debit,closing_trial_balance_credit_gbp=final_credit,
        total_debit_turnover_gbp=dr,total_credit_turnover_gbp=cr,
        terminal_financial_statements_gbp=final,full_period_profit_before_tax_gbp=final['profit_before_tax'],
        full_period_net_fx_gain_gbp=final['net_fx_gain'],closing_cash_gbp=prior_cash,
        interim_revaluation_journals_integrated=True,interim_revaluation_complete=False,fx_integration_complete=False,
        posting_policy='Paired SYSTEM draft functional-only adjustment journals; original FX account used for next-period offset. Pair linkage recorded in evidence, not the SQL formal posted-journal reversal procedure.',
        interim_policy=j['interim_policy'],monetary_advance_policy=j['monetary_advance_policy'],cash_flow_policy=j['cash_flow_policy'],
        budget_status='DRAFT',ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,baseline_unchanged=True,sha256=files,
        scope='Appended draft month-end revaluation and first-day offsets; immutable original header and native line prefixes, exact bank match preservation, monthly statement/control checks, unchanged terminal balances. Independent final financial validation and SQL certification remain pending; no posting, loading, or canonical changes.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7k_learning_monthly_fx_journal_integration.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name);f.write(payload)
    try:os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    print(payload);print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
