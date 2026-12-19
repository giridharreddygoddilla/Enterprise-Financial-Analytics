"""Phase 09L7H: native-currency bank matches and monthly reconciliation.

Stream the verified functional-GBP journal lines and change only the native
currency/rate/debit/credit fields on exact EUR/USD cash movements. Preserve
every journal ID and functional GBP amount. Reconcile every bank month in its
account currency, with functional-only revaluation journals excluded from
native statement movements. No posting or canonical/database changes.
"""
import argparse
import csv
import importlib.util
import itertools
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULL=r'\N'
NULLS=(None,'',NULL)
NATIVE_FIELDS={'currency_code','exchange_rate_id','exchange_rate_to_gbp','debit_amount','credit_amount'}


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


def bank_key(r):
    key=r['transaction_reference']
    kind=r['transaction_type']
    if kind.startswith('TRANSFER_'):
        key=r['external_reference']
    elif kind=='EXPENSE':
        key+=':SETTLEMENT'
    return key,r['bank_account_id'],r['transaction_date']


def schema_fields(schema,table,fields):
    cols={r['name']:r for r in schema[table]['columns']}
    require(len(set(fields))==len(fields) and all(k in cols and cols[k]['insertable'] for k in fields),
            'Unexpected or noninsertable field in '+table)
    require(all(c['name'] in fields or c['nullable'] or c['default_expression'] or c['identity']
        or not c['insertable'] for c in cols.values()),'Required column omitted in '+table)


def prepare_transactions(age,fx,tx,carrying,banks,rates,bank_report,valuation_report,start,end):
    """Exact transaction lookup and independent rate/carrying checks."""
    refs=index(tx,bank_key)
    byid=index(tx,'bank_transaction_id')
    events=index(carrying,'bank_transaction_id')
    used=set()
    sums=Counter();gains=Counter()
    for ident,r in byid.items():
        bid=r['bank_account_id'];cur=r['currency_code'];day=r['transaction_date'];amount=D(r['amount'])
        require(bid in banks and banks[bid]['currency_code']==cur and start<=day<=end
            and day>=banks[bid]['opening_balance_date'] and amount!=0 and amount==q(amount),
            'Invalid cash transaction '+ident)
        rate=D(r['exchange_rate_to_gbp']);spot=q(amount*rate)
        if cur=='GBP':
            require(rate==1 and r.get('exchange_rate_id') in NULLS and ident not in events,'Unexpected GBP bank rate')
        else:
            _,rid,value=fx.spot(age,rates,cur,day)
            e=events[ident]
            require(r['exchange_rate_id']==rid and rate==value and e['currency_code']==cur
                and e['bank_account_id']==bid and e['transaction_date']==day
                and e['transaction_reference']==r['transaction_reference']
                and D(e['amount_foreign'])==amount and D(e['spot_signed_gbp'])==spot,
                'Foreign cash source/rate mismatch '+ident)
            gain=D(e['realised_gain_gbp']);released=D(e['released_carrying_gbp'])
            require((amount>0 and released==gain==0) or
                    (amount<0 and released>0 and spot+gain==-released),
                    'Bank disposal carrying release mismatch '+ident)
            gains[bid]+=gain;used.add(ident)
        sums[bid]+=spot
    require(used==set(events) and len(used)==bank_report['matched_foreign_cashflows']
            ==valuation_report['bank_carrying_event_count'],'Foreign cash event coverage mismatch')
    require(all(sums[k]==D(b['net_transaction_value_gbp']) for k,b in bank_report['bank_accounts'].items())
        and all(gains[k]==D(b['realised_gain_gbp']) for k,b in valuation_report['bank_accounts'].items()),
        'Spot/carrying cash totals differ from approved evidence')
    return refs,events


def convert_line(row,t,event):
    """Native amount and historical spot metadata, retaining GBP carrying value."""
    r=row.copy();amount=D(t['amount']);functional=signed(row,'_gbp')
    require(row['currency_code']=='GBP' and D(row['exchange_rate_to_gbp'])==1
            and signed(row)==functional and row.get('exchange_rate_id') in NULLS,
            'Functional draft cash line has unexpected native values')
    if t['currency_code']=='GBP':
        require(functional==amount and event is None,'GBP cash line mismatch')
        return r
    require(event is not None and t['exchange_rate_id'] not in NULLS and
            functional==D(event['spot_signed_gbp'])+D(event['realised_gain_gbp'])
            and amount*functional>0,'Foreign cash carrying/sign mismatch')
    r.update(currency_code=t['currency_code'],exchange_rate_id=t['exchange_rate_id'],
        exchange_rate_to_gbp=t['exchange_rate_to_gbp'],debit_amount=str(max(amount,ZERO)),
        credit_amount=str(max(-amount,ZERO)))
    require(signed(r)==amount and signed(r,'_gbp')==functional and
            all(r.get(k)==row.get(k) for k in (set(r)|set(row))-NATIVE_FIELDS),
            'Unplanned functional ledger change')
    return r


def stream_lines(age,source_path,target_path,headers,banks,bank_refs,events,accounts,schema):
    """Stream converted GL, while independently accumulating monthly totals."""
    bank_by_account={r['account_id']:k for k,r in banks.items()}
    require(len(bank_by_account)==len(banks),'Duplicate bank GL account mapping')
    lineids=set();journals=Counter();journal_counts=Counter()
    matched={};used_refs=set();opening=Counter();valuation=Counter();bankgl=Counter()
    monthly_native=Counter();monthly_functional=Counter()
    gl_bal=Counter();turn=defaultdict(lambda:[ZERO,ZERO])
    cash_spot=Counter();cash_carrying=Counter();bank_disposal=Counter()
    converted=0;disposal_count=0
    with source_path.open(encoding='utf-8-sig',newline='') as f,target_path.open('w',encoding='utf-8',newline='') as g:
        reader=csv.DictReader(f,strict=True)
        fields=list(reader.fieldnames)
        require(len(fields)==len(set(fields)),'Duplicate journal line fields')
        if 'exchange_rate_id' not in fields:
            fields.append('exchange_rate_id')
        schema_fields(schema,'journal_entry_lines',fields)
        writer=csv.DictWriter(g,fieldnames=fields,restval=NULL);writer.writeheader()
        for old in reader:
            ident=old['journal_entry_line_id'];jid=old['journal_entry_id'];aid=old['account_id']
            require(None not in old and all(v is not None for v in old.values()) and ident not in lineids
                and jid in headers and aid in accounts,'Malformed/duplicate/orphan journal line '+ident)
            lineids.add(ident);h=headers[jid];key=h['posting_event_key'];day=h['entry_date']
            functional=signed(old,'_gbp')
            dr=D(old['debit_amount_gbp']);cr=D(old['credit_amount_gbp'])
            require(dr>=0 and cr>=0 and (dr>0)!=(cr>0) and dr==q(dr) and cr==q(cr)
                and old['currency_code']=='GBP' and signed(old)==functional
                and D(old['exchange_rate_to_gbp'])==1 and old.get('exchange_rate_id') in NULLS,
                'Unexpected pre-conversion functional line '+ident)
            journal_counts[jid]+=1;journals[jid]+=functional
            code=accounts[aid]['account_code'];gl_bal[code]+=functional;turn[code][0]+=dr;turn[code][1]+=cr
            bid=old.get('bank_account_id');r=old.copy()
            if bid in NULLS:
                require(aid not in bank_by_account,'Undimensioned bank GL line '+ident)
            else:
                require(bid in banks and bank_by_account.get(aid)==bid and old['branch_id']==banks[bid]['branch_id'],
                    'Bank account/branch correspondence mismatch '+ident)
                bankgl[bid]+=functional
                if key.startswith('OPENING:'):
                    require(h['journal_type']=='OPENING' and banks[bid]['currency_code']=='GBP'
                        and old['cash_flow_category'] in NULLS,'Unexpected bank opening line')
                    opening[bid]+=functional
                elif key.startswith('FX_REVALUE:'):
                    require(banks[bid]['currency_code']!='GBP' and old['cash_flow_category'] in NULLS,
                        'Revaluation treated as statement cash')
                    valuation[bid]+=functional
                else:
                    lookup=(key,bid,day)
                    require(lookup in bank_refs and lookup not in used_refs,'Unmatched or duplicate cash journal line '+str(lookup))
                    t=bank_refs[lookup];tid=t['bank_transaction_id']
                    require(tid not in matched,'Duplicate bank transaction match '+tid)
                    r=convert_line(old,t,events.get(tid))
                    used_refs.add(lookup)
                    matched[tid]=(ident,r['currency_code'],signed(r),functional,key)
                    require(r['currency_code']==banks[bid]['currency_code'] and signed(r)==D(t['amount']),
                        'Converted native currency mismatch '+tid)
                    monthly_native[bid,day[:7]]+=signed(r)
                    monthly_functional[bid,day[:7]]+=functional
                    category=r['cash_flow_category']
                    require(category in ('OPERATING','INVESTING','FINANCING','INTERNAL_TRANSFER'),
                            'Invalid bank cash-flow category '+ident)
                    spot=q(D(t['amount'])*D(t['exchange_rate_to_gbp']))
                    cash_spot[category]+=spot;cash_carrying[category]+=functional
                    if t['currency_code']!='GBP':
                        converted+=1
                        bank_disposal[bid]+=functional-spot
                        disposal_count+=D(t['amount'])<0
            writer.writerow(r)
            if len(lineids)%200000==0:
                print('  Journal lines streamed:',len(lineids),flush=True)
    require(used_refs==set(bank_refs) and converted==len(events),'Incomplete bank journal match')
    require(set(journal_counts)==set(headers) and all(n>=2 for n in journal_counts.values())
        and all(v==ZERO for v in journals.values()),'Functional journal balance/coverage mismatch')
    return dict(line_count=len(lineids),matched=matched,converted=converted,disposal_count=disposal_count,
        opening=opening,valuation=valuation,bankgl=bankgl,monthly_native=monthly_native,
        monthly_functional=monthly_functional,gl_bal=gl_bal,turn=turn,
        cash_spot=cash_spot,cash_carrying=cash_carrying,bank_disposal=bank_disposal)


def monthly_reconcile(tx,banks,periods,staff,stream,bank_report,gl_report):
    """Independent month-end statement and native-ledger rollforwards."""
    periods=sorted(periods,key=lambda x:x['start_date'])
    require(bool(periods) and len({p['fiscal_period_id'] for p in periods})==len(periods)
        and all(p['period_status']=='OPEN' and p['start_date'][:7]==p['end_date'][:7] for p in periods),
        'Invalid monthly fiscal periods')
    groups=defaultdict(list)
    for r in tx:
        groups[r['bank_account_id'],r['transaction_date'][:7]].append(r)
    matched=stream['matched']
    h=[];items=[];used=set();usedlines=set();summary={};period_keys=set()
    for bid,b in sorted(banks.items(),key=lambda kv:int(kv[0])):
        require(b['opening_balance_date']<=periods[0]['start_date'] and b['branch_id'] in staff
            and bool(staff[b['branch_id']]),'Bank opening or preparer mismatch')
        employee=staff[b['branch_id']][0]
        bank_native=D(b['opening_balance'])
        ledger_native=stream['opening'][bid]  # foreign opening is zero in current policy
        functional=stream['opening'][bid]
        require(bank_native==ledger_native,'Opening bank statement/ledger mismatch '+bid)
        minimum=bank_native
        bank_match_count=0
        active_months=0
        for p in periods:
            start,end=p['start_date'],p['end_date'];month=start[:7]
            key=bid,month
            require(key not in period_keys,'Duplicate bank/month reconciliation')
            period_keys.add(key)
            opening=bank_native;rid=str(len(h)+1)
            ts=sorted(groups[key],key=lambda x:(x['transaction_date'],int(x['bank_transaction_id'])))
            active_months+=bool(ts)
            native_month=ZERO;functional_month=ZERO
            for t in ts:
                tid=t['bank_transaction_id'];a=D(t['amount'])
                require(start<=t['transaction_date']<=end and tid not in used,'Bank transaction period/identity mismatch')
                bank_native+=a;minimum=min(minimum,bank_native)
                require(bank_native==D(t['statement_balance']),'Statement running balance mismatch '+tid)
                lid,cur,native_value,functional_value,ref=matched[tid]
                require(lid not in usedlines and cur==b['currency_code'] and native_value==a,
                    'Bank matching line capacity/currency mismatch '+tid)
                native_month+=a;functional_month+=functional_value
                used.add(tid);usedlines.add(lid);bank_match_count+=1
                items.append(dict(bank_reconciliation_item_id=str(len(items)+1),bank_reconciliation_id=rid,
                    bank_transaction_id=tid,journal_entry_line_id=lid,matching_group_reference=ref,
                    item_type='MATCHED_TRANSACTION',bank_amount=str(a),ledger_amount=str(native_value),
                    matching_method='SOURCE_EXACT',matching_status='MATCHED',matched_by_employee_id=employee,
                    matched_at=end+'T23:59:59+00:00'))
            require(native_month==stream['monthly_native'][key] and functional_month==stream['monthly_functional'][key],
                    'Monthly independent cash aggregation mismatch '+str(key))
            ledger_native+=stream['monthly_native'][key]
            functional+=stream['monthly_functional'][key]
            require(bank_native==ledger_native,'Native monthly balance difference '+str(key))
            h.append(dict(bank_reconciliation_id=rid,reconciliation_reference=f'RECON-{bid}-{month}',
                bank_account_id=bid,fiscal_period_id=p['fiscal_period_id'],statement_start_date=start,
                statement_end_date=end,statement_opening_balance=str(opening),statement_closing_balance=str(bank_native),
                ledger_closing_balance=str(ledger_native),reconciliation_status='DRAFT',
                prepared_by_employee_id=employee,prepared_at=end+'T23:59:59+00:00',
                notes='Native statement matched to draft GL; functional-only FX revaluation excluded; load after posting'))
        expected=bank_report['bank_accounts'][bid]
        gbp=gl_report['bank_accounts'][bid]
        require(ledger_native==bank_native==D(expected['closing'])==D(gbp['closing_native'])
            and minimum==D(expected['minimum'])
            and functional==D(gbp['historical_carrying_gbp'])
            and stream['valuation'][bid]==D(gbp['terminal_adjustment_gbp'])
            and functional+stream['valuation'][bid]==stream['bankgl'][bid]==D(gbp['closing_gbp']),
            'Final native/functional bank reconciliation mismatch '+bid)
        require(minimum>=(D(5000) if b['currency_code']=='GBP' else ZERO),'Bank reserve violated '+bid)
        summary[bid]=dict(currency=b['currency_code'],opening_native=D(b['opening_balance']),closing_foreign=bank_native,
            closing_native=bank_native,minimum_native=minimum,native_difference=bank_native-ledger_native,
            historical_carrying_gbp=functional,terminal_adjustment_gbp=stream['valuation'][bid],
            closing_gbp=stream['bankgl'][bid],months_checked=len(periods),months_with_cash_activity=active_months,
            matched_transactions=bank_match_count)
    require(used==set(matched)=={t['bank_transaction_id'] for t in tx} and
            len(usedlines)==len(used)==len(items) and len(h)==len(banks)*len(periods),
            'Monthly statement/journal match coverage incomplete')
    require(set(stream['monthly_native'])<=period_keys and set(groups)<=period_keys,'Unassigned bank month')
    return h,items,summary


def readback(age,old_path,new_path,matched,converted_ids,schema,expected_count):
    """Re-read serialized lines against the immutable functional draft."""
    n=0
    byline={x[0]:(tid,x) for tid,x in matched.items()}
    with old_path.open(encoding='utf-8-sig',newline='') as a,new_path.open(encoding='utf-8-sig',newline='') as b:
        old=csv.DictReader(a,strict=True);new=csv.DictReader(b,strict=True)
        schema_fields(schema,'journal_entry_lines',new.fieldnames)
        for x,y in itertools.zip_longest(old,new):
            require(x is not None and y is not None,'GL output length mismatch')
            ident=x['journal_entry_line_id']
            require(ident==y['journal_entry_line_id'] and
                all(x.get(k,NULL)==y.get(k,NULL) for k in set(x)|set(y) if k not in NATIVE_FIELDS),
                'Non-native journal value changed '+ident)
            if ident in converted_ids:
                _,match=byline[ident]
                require(y['currency_code']==match[1] and signed(y)==match[2] and signed(y,'_gbp')==match[3]
                    and y['exchange_rate_id'] not in NULLS,'Native serialization mismatch '+ident)
            else:
                require(all(x.get(k,NULL)==y.get(k,NULL) for k in NATIVE_FIELDS),
                    'Unmatched native line changed '+ident)
            n+=1
    require(n==expected_count,'Readback journal line count differs')
    return n


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')
    commercial=module(scripts/'121_integrate_learning_fx_commercial_subledgers.py','stage121')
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
    banks=index(candidate(cd,c,'bank_accounts'),'bank_account_id')
    tx=candidate(bd,bank,'bank_transactions')
    carrying=candidate(vd,v,'bank_fx_carrying_events')
    headers={}
    headerkeys=set()
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    require(len(periods)==60 and periods[0]['start_date']==cfg['start_date'] and periods[-1]['end_date']==cfg['end_date'],
            'Learning fiscal-period coverage mismatch')
    require(all(date.fromisoformat(x['end_date'])+timedelta(days=1)==date.fromisoformat(y['start_date'])
                for x,y in zip(periods,periods[1:])),'Fiscal periods not contiguous')
    pi=index(periods,'fiscal_period_id')
    for h in age.rows(gd/'journal_entries.csv'):
        ident=h['journal_entry_id'];key=h['posting_event_key'];fiscal=pi[h['fiscal_period_id']]
        require(ident not in headers and key not in headerkeys and h['journal_status']=='DRAFT'
            and h['functional_currency_code']=='GBP' and fiscal['period_status']=='OPEN'
            and fiscal['start_date']<=h['entry_date']<=fiscal['end_date'],'Draft journal header mismatch '+ident)
        headerkeys.add(key)
        headers[ident]={k:h[k] for k in ('posting_event_key','entry_date','journal_type')}
    require(len(headers)==gl['journal_count'],'GL header count mismatch')
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Historical exchange-rate coverage changed')
    refs,events=prepare_transactions(age,fx,tx,carrying,banks,rates,bank,v,cfg['start_date'],cfg['end_date'])
    require(len(refs)==gl['matched_cash_journal_lines']==bank['bank_transactions'],'Cash match count discrepancy')
    staff=defaultdict(list)
    for e in old_table('employees'):
        staff[e['branch_id']].append(e['employee_id'])
    out=Path(tempfile.mkdtemp(prefix='fx_learning_reconciliation_',dir=cal))
    print('Candidate workspace:',out,flush=True)
    print('Streaming',gl['line_count'],'journal lines and converting exact foreign bank matches...',flush=True)
    source=gd/'journal_entry_lines.csv';target=out/'journal_entry_lines.csv'
    stream=stream_lines(age,source,target,headers,banks,refs,events,accounts,schema)
    require(stream['line_count']==gl['line_count'] and stream['converted']==v['bank_carrying_event_count'],
            'Journal line coverage differs from verified ledger')
    trial=candidate(gd,gl,'trial_balance')
    trialmap=index(trial,'account_code')
    require(set(trialmap)=={r['account_code'] for r in accounts.values()},
            'Trial-balance account coverage mismatch')
    for code,r in trialmap.items():
        require(stream['gl_bal'][code]==D(r['closing_debit_gbp'])-D(r['closing_credit_gbp'])
            and stream['turn'][code]==[D(r['debit_turnover_gbp']),D(r['credit_turnover_gbp'])],
            'Functional trial-balance amount/turnover changed '+code)
    print('Reconciling',len(banks)*len(periods),'bank-account months...',flush=True)
    recs,items,summary=monthly_reconcile(tx,banks,periods,staff,stream,bank,gl)
    require(len(recs)==840 and len(items)==bank['bank_transactions'],'Reconciliation coverage differs')
    for name,rows in [('bank_reconciliations',recs),('bank_reconciliation_items',items)]:
        schema_fields(schema,name,list(rows[0]))
        f=out/(name+'.csv');commercial.write_csv(f,rows)
        check=list(age.rows(f))
        require(len(check)==len(rows) and all(all(x[k]==value for k,value in r.items()) for x,r in zip(check,rows)),
                'Reconciliation CSV readback mismatch '+name)
    converted_ids={x[0] for x in stream['matched'].values() if x[1]!='GBP'}
    print('Independently checking serialized journal values...',flush=True)
    n=readback(age,source,target,stream['matched'],converted_ids,schema,gl['line_count'])
    require(len(converted_ids)==stream['converted'],'Converted cash-line ID set differs')
    cash_total=sum((r['closing_gbp'] for r in summary.values()),ZERO)
    opening=sum(stream['opening'].values(),ZERO)
    spot=stream['cash_spot'];carry=stream['cash_carrying']
    require(dict(carry)=={k:D(x) for k,x in gl['carrying_cash_movements_by_category_gbp'].items()},
            'Functional cash movement category totals changed')
    disposal=sum(stream['bank_disposal'].values(),ZERO)
    terminal=sum(stream['valuation'].values(),ZERO)
    fx_effect=disposal+terminal
    require(disposal==D(v['net_realised_bank_gain_gbp']) and terminal==D(v['net_unrealised_bank_gain_gbp'])
        and sum(carry.values(),ZERO)==sum(spot.values(),ZERO)+disposal
        and spot['INTERNAL_TRANSFER']==ZERO and carry['INTERNAL_TRANSFER']==ZERO
        and opening==D(bank['gbp_opening_cash'])
        and cash_total==D(gl['closing_cash_gbp'])==D(v['gbp_functional_closing_cash'])
        and opening+sum(spot.values(),ZERO)+fx_effect==cash_total,
        'Independent spot/functional cash arithmetic failed')
    files={f.name:age.sha(f) for f in (target,out/'bank_reconciliations.csv',out/'bank_reconciliation_items.csv')}
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        fx_valuation_sha256=hashes[vp],general_ledger_sha256=hashes[gp],
        commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],
        valuation_workspace=v['plan_path'],gl_workspace=gl['plan_path'],
        plan_path=str(out.relative_to(root)),table_count=3,
        row_counts=dict(journal_entry_lines=n,bank_reconciliations=len(recs),bank_reconciliation_items=len(items)),
        journal_count=gl['journal_count'],journal_line_count=n,reconciliation_count=len(recs),fiscal_periods_checked=len(periods),
        bank_accounts_checked=len(banks),matched_items=len(items),unmatched_bank_transactions=0,unmatched_cash_journal_lines=0,
        converted_cash_lines=stream['converted'],foreign_cash_disposal_lines=stream['disposal_count'],
        bank_accounts=summary,closing_cash_gbp=cash_total,opening_cash_gbp=opening,
        native_monthly_reconciliation_pass=True,all_journal_line_ids_preserved=True,
        functional_journal_amounts_unchanged=True,functional_trial_balance_unchanged=True,
        native_bank_lines_complete=True,spot_cash_movements_by_category_gbp=dict(spot),
        carrying_cash_movements_by_category_gbp=dict(carry),realised_bank_fx_effect_gbp=disposal,
        terminal_bank_fx_effect_gbp=terminal,combined_bank_fx_effect_gbp=fx_effect,
        spot_cash_bridge_difference_gbp=opening+sum(spot.values(),ZERO)+fx_effect-cash_total,
        spot_cash_arithmetic_pass=True,bank_reconciliation_candidate_complete=True,
        requires_posted_journals_before_item_load=True,reconciliation_status='DRAFT',
        sha256=files,baseline_unchanged=True,fx_integration_complete=False,interim_revaluation_complete=False,
        monetary_advance_policy=v['monetary_advance_policy'],ageing_realism_approved=b['ageing_realism_approved'],
        capital_calibrated=False,learning_generation_ready=False,database_loaded=False,
        scope='Exact native-currency bank matches across 60 months, with functional GBP carrying values unchanged and terminal valuation excluded from native bank movements. Historical spot metadata retained for FX disposal lines; difference from native times spot is verified historical carrying release. Spot cash arithmetic evidence only; full statement and SQL posting/trigger certification pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7h_learning_fx_bank_reconciliation.json'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=reports,delete=False) as f:
        tmp=Path(f.name);f.write(payload)
    try:os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    print(payload)
    print('Report:',dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',choices=['learning'],default='learning')
    p.add_argument('--root',type=Path,default=Path.cwd())
    run(p.parse_args().root.resolve())


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
        raise SystemExit('BLOCKED: '+str(exc))
