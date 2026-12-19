"""Phase 09L7L: independent final multi-currency financial validation.

Read the Stage 129 candidate ledger, replay source documents and bank
transactions at every month end, reconcile exact journal pairs and physical
cash matches, and reconstruct monthly, annual and cumulative financials.
No posting, database, source, budget or canonical changes.
"""
import argparse
import csv
import hashlib
import importlib.util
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
CONTROL={'1200':'customer_id','2400':'customer_id','2100':'supplier_id','1510':'supplier_id'}
CATEGORIES=('OPERATING','INVESTING','FINANCING','INTERNAL_TRANSFER')
PNL=('net_revenue','cost_of_sales','gross_profit','operating_expenses','ebitda','depreciation',
     'ebit','interest_expense','net_fx_gain','profit_before_tax')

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


def prefix_check(source,candidate,digest):
    """Verify byte-identical historical prefix, including native amounts."""
    remaining=source.stat().st_size;size=remaining
    h=hashlib.sha256()
    with candidate.open('rb') as f:
        while remaining:
            chunk=f.read(min(1024*1024,remaining))
            require(bool(chunk),'Original CSV prefix truncated')
            h.update(chunk);remaining-=len(chunk)
    require(h.hexdigest()==digest and candidate.stat().st_size>size,'Original ledger prefix changed')


def eqnum(a,b,fields,message):
    require(all(D(a[k])==D(b[k]) for k in fields),message)


def compare_positions(actual,expected):
    key=lambda x:(x['fiscal_period_id'],x['position_type'],x['position_id'])
    a=index(actual,key);e=index(expected,key)
    require(set(a)==set(e),'Month-end monetary position coverage differs')
    decs={'exchange_rate_to_gbp','remaining_foreign','historical_carrying_gbp',
          'closing_value_gbp','position_sign','net_fx_gain_gbp'}
    for k,x in e.items():
        y=a[k]
        require(set(x)==set(y) and all(D(x[f])==D(y[f]) if f in decs else x[f]==y[f] for f in x),
            'Source remeasurement differs '+str(k))


def expected_adjustments(periods,positions):
    """Closing signed adjustments by party, bank and position plus precise journal events."""
    expiry={p['end_date']:i for i,p in enumerate(periods)}
    party=defaultdict(Counter);banks=defaultdict(Counter);allgain=Counter();posting={}
    for x in positions:
        pid=x['fiscal_period_id'];typ=x['position_type'];ident=x['position_id'];day=x['valuation_date']
        k=expiry[day];p=periods[k];gain=D(x['net_fx_gain_gbp'])
        require(pid==p['fiscal_period_id'] and gain==D(x['position_sign'])*(D(x['closing_value_gbp'])-D(x['historical_carrying_gbp'])),
            'Invalid monetary position')
        if typ=='bank':banks[pid][ident]+=gain
        else:party[pid][x['account_code'],x['party_id']]+=gain
        allgain[pid]+=gain
        if gain==0:continue
        fxcode='7300' if gain>0 else '7400'
        if k==len(periods)-1:
            tag='FX_REVALUE:'+typ+':'+ident
            require(tag not in posting,'Duplicate terminal valuation key')
            posting[tag]=(x,day,pid,gain,fxcode,None)
        else:
            tag=day+':'+typ+':'+ident
            key='FX_REVALUE:INTERIM:'+tag;rev='FX_REVERSE:INTERIM:'+tag
            require(key not in posting and rev not in posting,'Duplicate FX adjustment event')
            nextp=periods[k+1]
            posting[key]=(x,day,pid,gain,fxcode,rev)
            posting[rev]=(x,nextp['start_date'],nextp['fiscal_period_id'],-gain,fxcode,key)
    return party,banks,allgain,posting


def annualise(months,periods):
    groups=defaultdict(list)
    for row,p in zip(months,periods):
        require(row['fiscal_period_id']==p['fiscal_period_id'],'Annual aggregation order mismatch')
        groups[p['fiscal_year']].append(row)
    annual=[]
    for year,rows in groups.items():
        require(len(rows)==12,'Unexpected incomplete fiscal year '+year)
        first=rows[0];last=rows[-1]
        flowkeys=('operating_cash_flow','investing_cash_flow','financing_cash_flow','internal_transfers',
            'realised_bank_fx_effect','unrealised_bank_fx_effect','exchange_effect_on_cash')
        a=dict(fiscal_year=year,period_start=first['period_start'],period_end=last['period_end'],
            **{k:sum((x[k] for x in rows),ZERO) for k in PNL},
            realised_fx_gain=sum((x['realised_fx_gain'] for x in rows),ZERO),
            unrealised_fx_gain=sum((x['unrealised_fx_gain'] for x in rows),ZERO),
            **{k:sum((x[k] for x in rows),ZERO) for k in flowkeys},
            opening_cash=first['opening_cash'],closing_cash=last['closing_cash'],
            closing_assets=last['closing_assets'],closing_liabilities=last['closing_liabilities'],closing_equity=last['closing_equity'],
            closing_trial_balance_debit=last['closing_trial_balance_debit'],
            closing_trial_balance_credit=last['closing_trial_balance_credit'])
        require(a['net_fx_gain']==a['realised_fx_gain']+a['unrealised_fx_gain'] and
            a['closing_assets']==a['closing_liabilities']+a['closing_equity'] and a['opening_cash']+
            sum((a[k] for k in ('operating_cash_flow','investing_cash_flow','financing_cash_flow','internal_transfers','exchange_effect_on_cash')),ZERO)==a['closing_cash'],
            'Annual statements do not reconcile '+year)
        a['balance_sheet_difference']=a['closing_assets']-a['closing_liabilities']-a['closing_equity']
        a['cash_flow_difference']=ZERO
        annual.append(a)
    return annual


def write_csv(path,rows):
    require(bool(rows),'Empty financial evidence '+str(path))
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
    lp_report=reports/'phase09l7k_learning_monthly_fx_journal_integration.json'
    lg=age.load(lp_report);hashes[lp_report]=age.sha(lp_report)
    require(lg['validation_pass'] and lg['profile']=='learning' and lg['workspace']==b['workspace']
        and lg['canonical_manifest_sha256']==b['canonical_manifest_sha256']
        and lg['configuration_sha256']==b['configuration_sha256']
        and lg['commercial_integration_sha256']==hashes[cp] and lg['bank_integration_sha256']==hashes[kp]
        and lg['fx_valuation_sha256']==hashes[vp] and lg['general_ledger_sha256']==hashes[gp]
        and lg['bank_reconciliation_sha256']==hashes[rp] and lg['financial_statements_sha256']==hashes[fp]
        and lg['monthly_revaluation_plan_sha256']==hashes[jp]
        and lg['commercial_workspace']==c['plan_path'] and lg['bank_workspace']==bank['plan_path']
        and lg['valuation_workspace']==v['plan_path'] and lg['gl_workspace']==gl['plan_path']
        and lg['reconciliation_workspace']==r['plan_path'] and lg['statements_workspace']==fs['plan_path']
        and lg['monthly_revaluation_workspace']==j['plan_path']
        and lg['original_header_bytes_preserved'] and lg['original_line_bytes_preserved']
        and lg['all_new_journals_balanced'] and lg['reversal_pair_reconciliation_pass']
        and lg['native_bank_matches_unchanged'] and lg['monthly_integrated_control_pass']
        and lg['monthly_integrated_balance_sheet_pass'] and lg['monthly_integrated_cash_flow_pass']
        and lg['terminal_financial_totals_preserved'] and lg['interim_revaluation_journals_integrated']
        and lg['baseline_unchanged'] and not lg['database_loaded'] and not lg['interim_revaluation_complete'],
        'Stage 129 dependency chain failed')
    ld=gate(lg,'fx_learning_monthly_gl_',5)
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
    accounts=index(candidate(cd,c,'accounts'),'account_id');codes=index(list(accounts.values()),'account_code')
    codebyid={k:x['account_code'] for k,x in accounts.items()}
    banks=index(candidate(cd,c,'bank_accounts'),'bank_account_id');bankbyaccount={x['account_id']:k for k,x in banks.items()}
    bankcodes={codebyid[k] for k in bankbyaccount}
    require(len(accounts)==69 and len(banks)==len(bankbyaccount)==14,'Account coverage differs')
    periods=sorted(old_table('fiscal_periods'),key=lambda x:x['start_date'])
    pi=index(periods,'fiscal_period_id');pids=[x['fiscal_period_id'] for x in periods]
    monthid={x['start_date'][:7]:x['fiscal_period_id'] for x in periods}
    require(len(periods)==len(monthid)==60 and periods[0]['start_date']==cfg['start_date']
        and periods[-1]['end_date']==cfg['end_date'] and all(x['period_status']=='OPEN' for x in periods)
        and all(date.fromisoformat(x['end_date'])+timedelta(days=1)==date.fromisoformat(y['start_date'])
            for x,y in zip(periods,periods[1:])),'Fiscal period coverage fails')
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Rate coverage changed')
    ratecache={(pp['fiscal_period_id'],cur):fx.spot(age,rates,cur,pp['end_date']) for pp in periods for cur in ('EUR','USD')}
    tx=index(candidate(bd,bank,'bank_transactions'),'bank_transaction_id')
    carry_evidence=index(candidate(vd,v,'bank_fx_carrying_events'),'bank_transaction_id')
    print('Replaying underlying monetary documents and cash at 60 month ends...',flush=True)
    sourceparty={pid:Counter() for pid in pids};positions=[];side_stats={}
    realised_expected=Counter()
    for side in ('customer','supplier'):
        ss,rows,stats=planner.replay_side(side,lambda n:candidate(cd,c,n),periods,ratecache)
        for pid in pids:sourceparty[pid].update(ss[pid])
        positions.extend(rows);side_stats[side]=stats
        prior=fs['customer_supplier_replay'][side]
        require(stats['documents']==prior['documents'] and stats['events']==prior['events']
            and stats['net_realised_gain_gbp']==D(prior['net_realised_gain_gbp']),'Source monetary replay changed')
        re=candidate(vd,v,side+'_realised_fx')
        require(sum((D(x['realised_gain_gbp']) for x in re),ZERO)==stats['net_realised_gain_gbp'],'Subledger realised evidence changed')
        for x in re:realised_expected[monthid[x['event_date'][:7]]]+=D(x['realised_gain_gbp'])
    sourcebank,bankpositions,real_bank=planner.replay_bank(list(tx.values()),banks,codebyid,periods,ratecache,carry_evidence)
    positions.extend(bankpositions)
    for x in carry_evidence.values():realised_expected[monthid[x['transaction_date'][:7]]]+=D(x['realised_gain_gbp'])
    compare_positions(positions,candidate(jd,j,'monthly_fx_positions'))
    partygain,bankgain,gain_total,expected_posting=expected_adjustments(periods,positions)
    require(len(positions)==j['monthly_foreign_position_count'] and
        gain_total[pids[-1]]==D(v['net_unrealised_gain_gbp']) and
        sum(realised_expected.values(),ZERO)==D(v['net_realised_gain_gbp'])
        and sum(real_bank.values(),ZERO)==D(v['net_realised_bank_gain_gbp']),'Replayed FX totals differ')
    ev=index(candidate(ld,lg,'interim_fx_posting_evidence'),'posting_event_key')
    require(set(ev)=={k for k,x in expected_posting.items() if x[-1] is not None},'Interim journal linkage coverage differs')
    hp=ld/'journal_entries.csv';linep=ld/'journal_entry_lines.csv'
    prefix_check(gd/'journal_entries.csv',hp,hashes[gd/'journal_entries.csv'])
    prefix_check(rd/'journal_entry_lines.csv',linep,hashes[rd/'journal_entry_lines.csv'])
    print('Streaming',lg['journal_count'],'headers and',lg['journal_line_count'],'final journal lines...',flush=True)
    headers={};headerkeys={};refs=set();valuation_jids={}
    for h in age.rows(hp):
        jid=h['journal_entry_id'];key=h['posting_event_key'];pid=h['fiscal_period_id'];day=h['entry_date']
        require(jid not in headers and key not in headerkeys and h['journal_reference'] not in refs and
            h['journal_status']=='DRAFT' and h['functional_currency_code']=='GBP' and pi[pid]['start_date']<=day<=pi[pid]['end_date'],
            'Invalid final journal header '+jid)
        headers[jid]=(pid,day,key);refs.add(h['journal_reference']);headerkeys[key]=jid
        if key.startswith(('FX_REVALUE:','FX_REVERSE:')):
            x,expectedday,expectedpid,amount,fxcode,pair=expected_posting[key]
            require(day==expectedday and pid==expectedpid and h['journal_type']=='SYSTEM' and
                h['source_type']=='FX_REVALUATION' and h['source_id']==x['position_id'],'FX posting header differs '+key)
            if pair is not None:
                e=ev[key];require(e['journal_entry_id']==jid and e['posting_date']==day and e['fiscal_period_id']==pid
                    and e['position_type']==x['position_type'] and e['position_id']==x['position_id']
                    and e['control_account_code']==x['account_code'] and e['fx_account_code']==fxcode
                    and D(e['control_signed_gbp'])==amount and D(e['fx_signed_gbp'])==-amount,'FX posting evidence differs '+key)
            valuation_jids[jid]=key
    require(len(headers)==lg['journal_count'] and set(valuation_jids.values())==set(expected_posting),
            'Journal count or FX posting coverage mismatch')
    for key,e in ev.items():
        pair=expected_posting[key][-1]
        require(e['paired_journal_entry_id']==headerkeys[pair] and ev[pair]['paired_journal_entry_id']==headerkeys[key],
            'Paired FX journal IDs mismatch '+key)
    rec=index(candidate(rd,r,'bank_reconciliations'),'bank_reconciliation_id')
    recmonth=index(list(rec.values()),lambda x:(x['bank_account_id'],x['fiscal_period_id']))
    items=index(candidate(rd,r,'bank_reconciliation_items'),'journal_entry_line_id')
    require(len(rec)==840 and len(items)==len(tx)==r['matched_items'] and
        {x['bank_transaction_id'] for x in items.values()}==set(tx),'Bank reconciliation coverage mismatch')
    jnet=Counter();jcount=Counter();lineids=set();valuation_lines=defaultdict(list)
    turn=defaultdict(lambda:[ZERO,ZERO]);mov=defaultdict(Counter);party_mov=defaultdict(Counter)
    bank_mov=defaultdict(Counter);spotflow=defaultdict(Counter);carryflow=defaultdict(Counter)
    real_cash=Counter();valuation_cash=Counter();opening=Counter();native_month=Counter()
    gl_realised=Counter();gl_unrealised=Counter();seen=set();seen_fx=set()
    for x in age.rows(linep):
        lid=x['journal_entry_line_id'];jid=x['journal_entry_id'];aid=x['account_id'];pid,day,key=headers[jid]
        require(lid not in lineids,'Duplicate journal line '+lid)
        lineids.add(lid);code=codebyid[aid];dr=D(x['debit_amount_gbp']);cr=D(x['credit_amount_gbp']);value=dr-cr
        require(dr>=0 and cr>=0 and (dr>0)!=(cr>0) and dr==q(dr) and cr==q(cr),'Invalid GBP journal value '+lid)
        jnet[jid]+=value;jcount[jid]+=1;mov[pid][code]+=value
        turn[code][0]+=dr;turn[code][1]+=cr
        valuation=jid in valuation_jids
        if code in CONTROL:
            party=x[CONTROL[code]];require(party not in NULLS,'Missing party dimension '+lid)
            party_mov[pid][code,party]+=value
        if code in ('7300','7400'):
            (gl_unrealised if valuation else gl_realised)[pid]-=value
        bid=bankbyaccount.get(aid)
        require((bid is None and x.get('bank_account_id') in NULLS) or
            (bid is not None and x['bank_account_id']==bid and x['branch_id']==banks[bid]['branch_id']),
            'Bank dimension mismatch '+lid)
        if bid is not None:bank_mov[pid][bid]+=value
        if valuation:
            require(x['currency_code']=='GBP' and D(x['exchange_rate_to_gbp'])==1
                and x.get('exchange_rate_id') in NULLS and dr==D(x['debit_amount']) and cr==D(x['credit_amount'])
                and x.get('cash_flow_category') in NULLS and lid not in items,'Valuation incorrectly represented as cash '+lid)
            valuation_lines[jid].append((lid,code,value,x.get('customer_id'),x.get('supplier_id'),bid,x['branch_id'],int(x['line_number'])))
            if bid is not None:valuation_cash[pid]+=value
        elif lid in items:
            it=items[lid];tid=it['bank_transaction_id'];t=tx[tid];rr=rec[it['bank_reconciliation_id']]
            cat=audit.category(t);amount=D(t['amount']);rate=D(t['exchange_rate_to_gbp']);spot=q(amount*rate)
            require(tid not in seen and bid==t['bank_account_id']==rr['bank_account_id']
                and rr['fiscal_period_id']==pid and t['transaction_date']==day and audit.bank_key(t)==(key,bid,day)
                and it['matching_group_reference']==key and it['item_type']=='MATCHED_TRANSACTION' and it['matching_status']=='MATCHED'
                and it['matching_method']=='SOURCE_EXACT' and
                signed(x)==amount==D(it['bank_amount'])==D(it['ledger_amount']) and
                x['currency_code']==t['currency_code']==banks[bid]['currency_code']
                and D(x['exchange_rate_to_gbp'])==rate and x['cash_flow_category']==cat,'Bank match changed '+tid)
            if t['currency_code']=='GBP':
                require(rate==1 and value==amount and tid not in carry_evidence,'GBP cash match changed')
            else:
                _,rid,spotrate=fx.spot(age,rates,t['currency_code'],day);e=carry_evidence[tid];seen_fx.add(tid)
                require(x['exchange_rate_id']==t['exchange_rate_id']==rid and rate==spotrate
                    and D(e['spot_signed_gbp'])==spot and D(e['realised_gain_gbp'])==value-spot,'FX settlement carrying changed '+tid)
            seen.add(tid);native_month[bid,pid]+=amount
            spotflow[pid][cat]+=spot;carryflow[pid][cat]+=value;real_cash[pid]+=value-spot
        elif bid is not None:
            require(key.startswith('OPENING:') and pid==pids[0] and x.get('cash_flow_category') in NULLS and
                x['currency_code']=='GBP' and value==signed(x),'Unmatched bank cash line '+lid)
            opening[bid]+=value
        if len(lineids)%200000==0:print('  Final journal lines checked:',len(lineids),flush=True)
    require(len(lineids)==lg['journal_line_count'] and set(jnet)==set(headers) and all(n==0 and jcount[k]>=2 for k,n in jnet.items())
        and seen==set(tx) and seen_fx==set(carry_evidence) and set(valuation_lines)==set(valuation_jids),
        'Journal balance or physical cash match coverage failed')
    for jid,key in valuation_jids.items():
        x,day,pid,gain,fxcode,pair=expected_posting[key]
        typ=x['position_type'];ident=x['position_id'];branch=x['branch_id'];rows=sorted(valuation_lines[jid],key=lambda y:y[-1])
        cid=x['party_id'] if typ.startswith('customer_') else NULL
        sid=x['party_id'] if typ.startswith('supplier_') else NULL
        bid=ident if typ=='bank' else None
        require(len(rows)==2 and [y[-1] for y in rows]==[1,2] and rows[0][1:]==(x['account_code'],gain,cid,sid,bid,branch,1)
            and rows[1][1:]==(fxcode,-gain,cid,sid,None,branch,2),'Revaluation or reversal line differs '+key)
        if pair is not None:
            e=ev[key]
            require(rows[0][0]==e['control_journal_entry_line_id'] and rows[1][0]==e['fx_journal_entry_line_id'],'FX linked line IDs differ')
    # Reconcile the physical bank statements month-by-month, excluding GBP-only valuation adjustments.
    groups=defaultdict(list)
    for t in tx.values():groups[t['bank_account_id'],monthid[t['transaction_date'][:7]]].append(t)
    for bid,bk in banks.items():
        n=D(bk['opening_balance']);minimum=n
        require(n==opening[bid],'Bank opening mismatch '+bid)
        for pp in periods:
            pid=pp['fiscal_period_id'];rr=recmonth[bid,pid];start=n
            require(rr['reconciliation_status']=='DRAFT' and rr['statement_start_date']==pp['start_date'] and
                rr['statement_end_date']==pp['end_date'] and D(rr['statement_opening_balance'])==n,'Bank month header changed')
            for t in sorted(groups[bid,pid],key=lambda t:(t['transaction_date'],int(t['bank_transaction_id']))):
                n+=D(t['amount']);minimum=min(minimum,n)
                require(n==D(t['statement_balance']),'Bank statement replay failed')
            require(n-start==native_month[bid,pid] and n==D(rr['statement_closing_balance'])==D(rr['ledger_closing_balance']),
                'Physical bank month reconciliation failed '+str((bid,pid)))
        require(n==D(r['bank_accounts'][bid]['closing_native']) and minimum==D(r['bank_accounts'][bid]['minimum_native'])
            and minimum>=(D(5000) if bk['currency_code']=='GBP' else ZERO),'Native bank closing/reserve differs')
    print('Validating actual monthly party balances, FX movements and financial statements...',flush=True)
    projected=index(candidate(jd,j,'monthly_fx_statement_bridge'),'fiscal_period_id')
    integrated=index(candidate(ld,lg,'monthly_fx_ledger_validation'),'fiscal_period_id')
    require(set(projected)==set(integrated)==set(pi),'Monthly financial evidence coverage differs')
    party=Counter();bankbalances=Counter();cumul=Counter();prior_gain=ZERO;prior_bankgain=ZERO
    partychecks=0;bankchecks=0;monthly=[];controls=[]
    first_cash=sum(opening.values(),ZERO);prior_cash=first_cash
    for pp in periods:
        pid=pp['fiscal_period_id'];party.update(party_mov[pid]);bankbalances.update(bank_mov[pid]);cumul.update(mov[pid])
        keys=set(party)|set(sourceparty[pid])|set(partygain[pid])
        require(all(party[k]==sourceparty[pid][k]+partygain[pid][k] for k in keys),'Remeasured party-level control failed '+pid)
        require(all(bankbalances[k]==sourcebank[pid][k]+bankgain[pid][k] for k in banks),'Remeasured bank control failed '+pid)
        partychecks+=len(keys);bankchecks+=len(banks)
        for code in sorted(CONTROL):
            ks=[k for k in keys if k[0]==code]
            expected=sum((sourceparty[pid][k]+partygain[pid][k] for k in ks),ZERO)
            actual=sum((party[k] for k in ks),ZERO)
            require(cumul[code]==actual==expected,'GL control total mismatch')
            controls.append(dict(fiscal_period_id=pid,account_code=code,party_or_bank_id='ALL',checks=len(ks),
                actual_gbp=actual,expected_gbp=expected,difference_gbp=actual-expected))
        for bid,bk in banks.items():
            code=codebyid[bk['account_id']];actual=bankbalances[bid];expected=sourcebank[pid][bid]+bankgain[pid][bid]
            require(cumul[code]==actual==expected,'GL bank total mismatch')
            controls.append(dict(fiscal_period_id=pid,account_code=code,party_or_bank_id=bid,checks=1,actual_gbp=actual,
                expected_gbp=expected,difference_gbp=actual-expected))
        unrealised=gain_total[pid]-prior_gain
        totalbg=sum(bankgain[pid].values(),ZERO);bankunreal=totalbg-prior_bankgain
        require(gl_realised[pid]==realised_expected[pid] and gl_unrealised[pid]==unrealised and valuation_cash[pid]==bankunreal,
            'Monthly realised/unrealised FX decomposition differs '+pid)
        pf=audit.statement(mov[pid],codes);bs=audit.statement(cumul,codes)
        require(pf['net_fx_gain']==realised_expected[pid]+unrealised,'Monthly FX income mismatch')
        cash=sum((cumul[k] for k in bankcodes),ZERO);exchange=real_cash[pid]+bankunreal
        require(spotflow[pid]['INTERNAL_TRANSFER']==carryflow[pid]['INTERNAL_TRANSFER']==0 and
            sum(carryflow[pid].values(),ZERO)==sum(spotflow[pid].values(),ZERO)+real_cash[pid] and
            prior_cash+sum(spotflow[pid].values(),ZERO)+exchange==cash,'Monthly direct cash-flow bridge failed '+pid)
        debits=sum((max(a,ZERO) for a in cumul.values()),ZERO);credits=sum((max(-a,ZERO) for a in cumul.values()),ZERO)
        require(debits==credits,'Monthly trial balance differs')
        row=dict(fiscal_period_id=pid,period_start=pp['start_date'],period_end=pp['end_date'],
            **{k:pf[k] for k in PNL},realised_fx_gain=realised_expected[pid],unrealised_fx_gain=unrealised,
            closing_unrealised_fx=gain_total[pid],closing_assets=bs['assets'],closing_liabilities=bs['liabilities'],
            closing_equity=bs['equity'],opening_cash=prior_cash,
            operating_cash_flow=spotflow[pid]['OPERATING'],investing_cash_flow=spotflow[pid]['INVESTING'],
            financing_cash_flow=spotflow[pid]['FINANCING'],internal_transfers=spotflow[pid]['INTERNAL_TRANSFER'],
            realised_bank_fx_effect=real_cash[pid],unrealised_bank_fx_effect=bankunreal,exchange_effect_on_cash=exchange,
            closing_cash=cash,balance_sheet_difference=bs['balance_sheet_difference'],
            cash_flow_difference=prior_cash+sum(spotflow[pid].values(),ZERO)+exchange-cash,
            closing_trial_balance_debit=debits,closing_trial_balance_credit=credits)
        pr=projected[pid];it=integrated[pid]
        require(row['net_fx_gain']==D(pr['remeasured_month_fx_gain_gbp']) and row['profit_before_tax']==D(pr['remeasured_profit_before_tax_gbp'])
            and cash==D(pr['closing_cash_gbp']) and exchange==D(pr['exchange_effect_on_cash_gbp']),'Projected FX result differs '+pid)
        eqnum(row,it,('net_revenue','gross_profit','ebitda','ebit','net_fx_gain','profit_before_tax','closing_assets',
            'closing_liabilities','closing_equity','opening_cash','closing_cash','operating_cash_flow','investing_cash_flow',
            'financing_cash_flow','exchange_effect_on_cash','closing_trial_balance_debit','closing_trial_balance_credit',
            'balance_sheet_difference','cash_flow_difference'),'Stage 129 actual statements differ '+pid)
        monthly.append(row);prior_cash=cash;prior_gain=gain_total[pid];prior_bankgain=totalbg
    trial=index(candidate(ld,lg,'trial_balance'),'account_code')
    require(set(trial)==set(codes),'Trial balance account coverage differs')
    for code,t in trial.items():
        require(turn[code]==[D(t['debit_turnover_gbp']),D(t['credit_turnover_gbp'])]
            and cumul[code]==D(t['closing_debit_gbp'])-D(t['closing_credit_gbp']),'Final trial balance differs '+code)
    final=audit.statement(cumul,codes)
    require(all(sum((x[k] for x in monthly),ZERO)==final[k] for k in PNL),'Monthly P&L aggregation differs')
    final.update(opening_cash=first_cash,closing_cash=prior_cash,terminal_bank_valuation=prior_bankgain,
        cash_bridge_difference=ZERO,closing_trial_balance_debit=monthly[-1]['closing_trial_balance_debit'],
        closing_trial_balance_credit=monthly[-1]['closing_trial_balance_credit'],
        gross_margin_pct=final['gross_profit']*100/final['net_revenue'],
        ebitda_margin_pct=final['ebitda']*100/final['net_revenue'])
    for k,x in fs['financial_statements_gbp'].items():
        require(k in final and abs(final[k]-D(x))<=(D('0.000000000000000000001') if k.endswith('_pct') else ZERO),
            'Cumulative financial statement changed '+k)
    cash=dict(opening_cash=first_cash,
        operating_cash_flow=sum((x['operating_cash_flow'] for x in monthly),ZERO),
        investing_cash_flow=sum((x['investing_cash_flow'] for x in monthly),ZERO),
        financing_cash_flow=sum((x['financing_cash_flow'] for x in monthly),ZERO),
        internal_transfers=sum((x['internal_transfers'] for x in monthly),ZERO),
        realised_bank_fx_effect=sum(real_cash.values(),ZERO),terminal_bank_fx_effect=prior_bankgain,
        exchange_effect_on_cash=sum((x['exchange_effect_on_cash'] for x in monthly),ZERO),
        closing_cash=prior_cash,cash_flow_difference=ZERO)
    cash['net_cash_flows']=sum((cash[k] for k in ('operating_cash_flow','investing_cash_flow','financing_cash_flow','internal_transfers')),ZERO)
    require(cash['opening_cash']+cash['net_cash_flows']+cash['exchange_effect_on_cash']==cash['closing_cash']
        and all(cash[k]==D(x) for k,x in fs['cash_flow_statement_gbp'].items()),'Full-period direct cash flow changed')
    annual=annualise(monthly,periods)
    require(len(annual)==5 and all(sum((a[k] for a in annual),ZERO)==final[k] for k in PNL),'Annual financial aggregation differs')
    debit=sum((a[0] for a in turn.values()),ZERO);credit=sum((a[1] for a in turn.values()),ZERO)
    require(debit==credit==D(lg['total_debit_turnover_gbp'])==D(lg['total_credit_turnover_gbp']),'Integrated turnover differs')
    print('Writing final monthly, annual and cumulative financial evidence...',flush=True)
    out=Path(tempfile.mkdtemp(prefix='fx_learning_final_financials_',dir=cal))
    outputs={'financial_statements.csv':[dict(metric=k,amount_gbp=str(x)) for k,x in final.items() if not k.endswith('_pct')],
        'cash_flow_statement.csv':[dict(metric=k,amount_gbp=str(x)) for k,x in cash.items()],
        'monthly_financial_statements.csv':monthly,'annual_financial_statements.csv':annual,
        'monthly_fx_control_validation.csv':controls}
    for name,rows in outputs.items():
        write_csv(out/name,rows);check=list(age.rows(out/name))
        require(len(check)==len(rows) and all(all(x[k]==str(val) for k,val in y.items()) for x,y in zip(check,rows)),
            'Financial evidence readback differs '+name)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        fx_valuation_sha256=hashes[vp],general_ledger_sha256=hashes[gp],bank_reconciliation_sha256=hashes[rp],
        financial_statements_sha256=hashes[fp],monthly_revaluation_plan_sha256=hashes[jp],monthly_fx_journal_integration_sha256=hashes[lp_report],
        commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],valuation_workspace=v['plan_path'],
        gl_workspace=gl['plan_path'],reconciliation_workspace=r['plan_path'],statements_workspace=fs['plan_path'],
        monthly_revaluation_workspace=j['plan_path'],monthly_gl_workspace=lg['plan_path'],plan_path=str(out.relative_to(root)),
        evidence_file_count=len(outputs),row_counts={Path(n).stem:len(x) for n,x in outputs.items()},
        journal_count=len(headers),journal_line_count=len(lineids),accounts_reconciled=len(accounts),
        bank_transactions_matched=len(seen),foreign_bank_transactions_matched=len(seen_fx),bank_months_reconciled=len(rec),
        months_checked=len(monthly),years_checked=len(annual),monthly_foreign_positions_verified=len(positions),
        monthly_party_control_checks=partychecks,monthly_bank_control_checks=bankchecks,
        fx_valuation_and_reversal_journals_verified=len(valuation_jids),
        interim_revaluation_journals_verified=j['interim_revaluation_journal_count'],
        interim_reversal_journals_verified=j['interim_reversal_journal_count'],
        terminal_valuation_journals_verified=len(valuation_jids)-len(ev),customer_supplier_replay=side_stats,
        financial_statements_gbp=final,cash_flow_statement_gbp=cash,realised_fx_gbp=sum(realised_expected.values(),ZERO),
        unrealised_fx_gbp=prior_gain,net_fx_gain_gbp=final['net_fx_gain'],
        total_debit_turnover_gbp=debit,total_credit_turnover_gbp=credit,
        monthly_party_control_pass=True,monthly_bank_valuation_pass=True,native_bank_reconciliation_pass=True,
        exact_fx_journal_pairs_pass=True,original_ledger_prefix_preserved=True,trial_balance_pass=True,
        monthly_financial_statements_pass=True,annual_financial_statements_pass=True,monthly_direct_cash_flow_pass=True,
        full_period_financial_totals_preserved=True,fx_financial_statements_validated=True,
        interim_revaluation_complete=True,fx_integration_complete=True,
        financial_statement_basis='Validated draft GBP functional ledger with all 60 month-end monetary positions remeasured and prior month entries reversed; no PostgreSQL posting certification.',
        interim_policy=j['interim_policy'],posting_policy=lg['posting_policy'],monetary_advance_policy=j['monetary_advance_policy'],
        cash_flow_policy=j['cash_flow_policy'],budget_status='DRAFT',ageing_realism_approved=b['ageing_realism_approved'],
        capital_calibrated=False,learning_generation_ready=False,database_loaded=False,baseline_unchanged=True,
        sha256={n:age.sha(out/n) for n in outputs},
        scope='Independent validation of integrated draft multi-currency GL; direct source replay, 60-month party and native bank checks, exact interim/terminal revaluation and offsets, monthly/annual/full financial statements. FX candidate complete for budget calibration; formal policy sign-off, budgeting, canonical generation and SQL certification pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7l_learning_final_fx_financial_validation.json'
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
