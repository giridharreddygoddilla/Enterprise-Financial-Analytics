"""Phase 09L7G: reconstruct the draft functional-GBP general ledger.

Preserve original journal headers and unaffected lines, replace affected
commercial and cash postings, rebase opening capital and add terminal-only
FX revaluations. Derive journal dimensions from source records, keep realised
bank/disbursement differences separate, and verify all 14 cash balances,
four subledger controls, warehouse/GRNI and trial balance. Isolated CSV only.
Foreign cash native amounts are attached in the next bank reconciliation step.
"""
import argparse
import csv
import importlib.util
import itertools
import json
import os
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULL=r'\N'
NULLS=(None,'',NULL)
DIMS=('branch_id','department_id','customer_id','supplier_id','product_id','warehouse_id','bank_account_id')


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


def total(r):
    return D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])+D(r['tax_amount'])


def index(rows,key):
    keyfun=key if callable(key) else lambda r:r[key]
    result={keyfun(r):r for r in rows}
    require(len(result)==len(rows),'Duplicate key')
    return result


def signed(r):
    return D(r['debit_amount_gbp'])-D(r['credit_amount_gbp'])


def yes(s):
    return str(s).lower() in ('true','t','1')


def fx_pair(gain,label):
    return ('7300' if gain>=0 else '7400',-gain,label)


def financials(bal,accounts):
    z=lambda c:bal.get(c,ZERO)
    revenue=-sum((z(c) for c in ('4100','4200','4400')),ZERO)
    gross=revenue-z('5100')-z('5300')
    ebitda=gross-sum((z(str(k)) for k in range(6100,6700,100)),ZERO)
    ebit=ebitda-z('6800')
    fx=-z('7300')-z('7400')
    pbt=ebit-z('7200')+fx
    types=Counter()
    for code,r in accounts.items():
        types[r['account_type']]+=z(code)
    assets=types['ASSET'];liabilities=-types['LIABILITY'];equity=-types['EQUITY']+pbt
    require(pbt==-types['REVENUE']-types['EXPENSE'] and assets==liabilities+equity,
            'Financial statement classification/balance sheet mismatch')
    return dict(net_revenue=revenue,gross_profit=gross,ebitda=ebitda,ebit=ebit,net_fx_gain=fx,
        profit_before_tax=pbt,assets=assets,liabilities=liabilities,equity=equity,
        balance_sheet_difference=assets-liabilities-equity)


def build_plan(commercial,prior,bankrows,carrying,procbridge,valuation_rows,inventory_events,
               old_inventory_events,revenue_events,accounts,banks,headerkeys):
    """Build exact journal-change plan and identify new/absent zero-tax events."""
    changes={}
    additions={}
    omitted=set()
    byid={r['account_id']:r for r in accounts.values()}
    bankcodes={k:byid[r['account_id']]['account_code'] for k,r in banks.items()}
    transactions=index(bankrows,'transaction_reference')
    carry=index(carrying,'bank_transaction_id')
    procurement=index(procbridge,'supplier_invoice_id')
    revenues=index(revenue_events,'customer_invoice_id')
    real_gross=Counter()
    realised_matched=set()
    def add(key,pairs,source,bank_id=None,optional=False):
        require(key not in changes and key not in additions and key not in omitted,'Duplicate planned journal '+key)
        pairs=[(code,amount,label) for code,amount,label in pairs if amount!=0]
        require(sum((x[1] for x in pairs),ZERO)==0,'Unbalanced journal plan '+key)
        if not pairs:
            require(optional,'Empty nonoptional journal '+key)
            if key in headerkeys:
                omitted.add(key)
            return
        require(len(pairs)>=2 and all(code in accounts for code,_,_ in pairs),'Invalid journal account/line coverage '+key)
        rec=dict(pairs=pairs,source=source,bank_id=bank_id)
        if key in headerkeys:
            changes[key]=rec
        else:
            require(optional,'Missing baseline journal '+key)
            additions[key]=rec
    original_inventory=index(old_inventory_events,'posting_event_key')
    new_inventory=index(inventory_events,'posting_event_key')
    require(set(original_inventory)==set(new_inventory),'Inventory event identity mismatch')
    for key,r in new_inventory.items():
        old=original_inventory[key]
        require(all(r[f]==old[f] for f in r if f!='amount_gbp'),'Unexpected inventory dimensions changed')
        a=D(r['amount_gbp'])
        if a!=D(old['amount_gbp']):
            add(key,[(r['debit_account_code'],a,'Inventory'),(r['credit_account_code'],-a,'Inventory')],
                dict(day=r['posting_date'],branch_id=r['branch_id'],warehouse_id=r['warehouse_id'],product_id=r['product_id']))
    for side in ('customer','supplier'):
        customer=side=='customer'
        sign=D(1 if customer else -1)
        control='1200' if customer else '2100'
        advance='2400' if customer else '1510'
        vat='2200' if customer else '1400'
        adjust='4400' if customer else '5300'
        prefix=side.upper()
        docs={t:index(commercial(side+'_'+t+'s'),side+'_'+t+'_id') for t in ('invoice','payment','credit_note','refund')}
        def source(r,daycol):
            return dict(day=r[daycol],branch_id=r['branch_id'],**{side+'_id':r[side+'_id']})
        for k,r in docs['invoice'].items():
            if r['currency_code']=='GBP':
                continue
            gross=q(total(r)*D(r['exchange_rate_to_gbp']))
            tax=q(D(r['tax_amount'])*D(r['exchange_rate_to_gbp']))
            key=prefix+'_INVOICE:'+k
            if customer:
                rev=revenues[k]
                require(rev['customer_id']==r['customer_id'] and rev['posting_date']==r['accounting_date']
                    and rev['revenue_account_code'] in ('4100','4200'),'Customer revenue mapping mismatch '+key)
                pairs=[(control,gross,'Invoice recognition'),(rev['revenue_account_code'],tax-gross,'Revenue'),
                    (vat,-tax,'VAT')]
            else:
                p=procurement[k]
                require(p['currency_code']==r['currency_code'] and p['posting_date']==r['accounting_date']
                    and D(p['payable_gbp'])==gross and D(p['vat_gbp'])==tax,'Supplier invoice bridge mismatch '+key)
                pairs=[('2500',D(p['grni_gbp']),'GRNI release'),(vat,tax,'VAT'),
                    ('5300',D(p['purchase_variance_gbp']),'Purchase-price variance'),(control,-gross,'Invoice recognition')]
            add(key,pairs,source(r,'accounting_date'))
        for k,r in docs['credit_note'].items():
            if r['currency_code']=='GBP':
                continue
            gross=q(total(r)*D(r['exchange_rate_to_gbp']))
            tax=q(D(r['tax_amount'])*D(r['exchange_rate_to_gbp']))
            net=gross-tax
            src=source(r,'accounting_date')
            add(prefix+'_CREDIT_NET:'+k,[(adjust,sign*net,'Credit net'),(advance,-sign*net,'Credit net')],src)
            # Currency conversion can introduce/remove a one-cent tax posting.
            # A missing baseline VAT event is derived from the same credit note.
            src=dict(src,source_type=prefix+'_CREDIT_VAT',source_id=k)
            add(prefix+'_CREDIT_VAT:'+k,[(vat,sign*tax,'Credit VAT'),(advance,-sign*tax,'Credit VAT')],src,optional=True)
        def cash(key,r,other,subgain):
            t=transactions[key]
            e=carry[t['bank_transaction_id']]
            spot=D(e['spot_signed_gbp']);bankgain=D(e['realised_gain_gbp'])
            bid=t['bank_account_id'];bankvalue=spot+bankgain
            require(key not in realised_matched and t['currency_code']==r['currency_code']
                and t['transaction_date']==r['accounting_date'] and t['bank_account_id']==r['bank_account_id']
                and abs(D(t['amount']))==D(r['amount']) and spot+other==subgain
                and bankvalue*D(t['amount'])>0,'Bank carrying/source mismatch '+key)
            realised_matched.add(key)
            pairs=[(bankcodes[bid],bankvalue,'Cash historical carrying'),(advance,other,'Advance settlement'),
                fx_pair(bankgain,'Realised bank disposal FX'),fx_pair(subgain,'Realised subledger settlement FX')]
            add(key,pairs,source(r,'accounting_date'),bid)
            for g in (bankgain,subgain):
                real_gross['gain']+=max(ZERO,g);real_gross['loss']+=max(ZERO,-g)
        for k,r in docs['payment'].items():
            if r['currency_code']!='GBP':
                cash(prefix+'_PAYMENT:'+k,r,-sign*q(D(r['amount'])*D(r['exchange_rate_to_gbp'])),ZERO)
        seen=set()
        for e in prior(side+'_realised_fx'):
            typ=e['source_type'].removeprefix(side+'_')
            k=e['source_id']
            require((typ,k) not in seen,'Duplicate realised event')
            seen.add((typ,k))
            a=D(e['source_carrying_gbp']);z=D(e['target_carrying_gbp']);gain=D(e['realised_gain_gbp'])
            require(gain==sign*(a-z),'Realised gain classification mismatch')
            if typ=='refund':
                r=docs['refund'][k]
                require(D(e['amount_foreign'])==D(r['amount']) and e['event_date']==r['refund_date'],
                    'Refund bridge identity mismatch')
                cash(prefix+'_REFUND:'+k,r,sign*a,gain)
            else:
                require(typ in ('payment_allocation','credit_note_allocation'),'Unknown realised event type')
                label='_PAYMENT_ALLOCATION:' if typ=='payment_allocation' else '_CREDIT_ALLOCATION:'
                key=prefix+label+k
                r=docs['invoice'][e['target_document_id']]
                src=source(r,'accounting_date');src['day']=e['event_date']
                add(key,[(advance,sign*a,'Source carrying release'),(control,-sign*z,'Invoice carrying release'),
                    fx_pair(gain,'Realised allocation FX')],src)
                real_gross['gain']+=max(ZERO,gain);real_gross['loss']+=max(ZERO,-gain)
    require(realised_matched=={r['transaction_reference'] for r in bankrows if r['currency_code']!='GBP'},
            'Foreign bank movement did not receive a journal plan')
    terminal={}
    terminal_gross=Counter()
    for r in valuation_rows:
        gain=D(r['net_fx_gain_gbp'])
        require(gain==D(r['position_sign'])*(D(r['closing_value_gbp'])-D(r['historical_carrying_gbp'])),
                'Terminal position gain mismatch')
        if not gain:
            continue
        typ=r['position_type'];ident=r['position_id'];code=r['account_code'];bid=None
        src=dict(day=r['valuation_date'],branch_id=r['branch_id'],source_type='FX_REVALUATION',source_id=ident)
        if typ=='bank':
            bid=ident
            require(code==bankcodes[bid] and banks[bid]['branch_id']==r['branch_id'],'Bank valuation dimension mismatch')
        else:
            side,kind=typ.split('_',1)
            require(side in ('customer','supplier') and kind in ('invoice','payment','credit_note')
                and code==(('1200' if kind=='invoice' else '2400') if side=='customer'
                          else ('2100' if kind=='invoice' else '1510')),'Valuation control mapping mismatch')
            src[side+'_id']=r['party_id']
        key='FX_REVALUE:'+typ+':'+ident
        require(key not in terminal and key not in headerkeys,'Duplicate terminal journal')
        terminal[key]=dict(pairs=[(code,gain,'Terminal monetary revaluation'),fx_pair(gain,'Unrealised FX')],
            source=src,bank_id=bid)
        terminal_gross['gain']+=max(ZERO,gain);terminal_gross['loss']+=max(ZERO,-gain)
    return changes,additions,omitted,terminal,real_gross,terminal_gross


def make_lines(jid,key,plan,old,accounts,byid,banks,fields,nextid,terminal=False):
    """Prefer the original same-account template; use source dimensions for new lines."""
    source=plan['source'];bid=plan['bank_id']
    existing=defaultdict(list)
    for row in old:
        existing[byid[row['account_id']]['account_code']].append(row)
    fallback=next((row for row in old if row.get('bank_account_id') in NULLS),None)
    result=[]
    for code,amount,label in plan['pairs']:
        if amount==0:
            continue
        require(amount==q(amount),'Journal amount not in GBP minor units')
        account=accounts[code]
        row={f:NULL for f in fields}
        template=existing[code][0] if existing[code] else fallback
        if template:
            for d in DIMS:
                if d in fields:row[d]=template.get(d,NULL)
        # Actual source party and business branch, not the central FX bank's
        # branch, are retained for nonbank counterparty and FX lines.
        for d in DIMS:
            if d in fields and d in source:row[d]=source[d]
        row['bank_account_id']=NULL
        row['cash_flow_category']=NULL
        if bid is not None and account['account_id']==banks[bid]['account_id']:
            row['bank_account_id']=bid
            row['branch_id']=banks[bid]['branch_id']
            row['department_id']=NULL
            if not terminal:
                row['cash_flow_category']='OPERATING'
        nextid+=1
        row.update(journal_entry_line_id=str(nextid),journal_entry_id=jid,line_number=str(len(result)+1),
            account_id=account['account_id'],currency_code='GBP',exchange_rate_to_gbp='1',
            debit_amount=str(max(amount,ZERO)),credit_amount=str(max(-amount,ZERO)),
            debit_amount_gbp=str(max(amount,ZERO)),credit_amount_gbp=str(max(-amount,ZERO)),
            line_description=key+' | '+label)
        if 'exchange_rate_id' in row:
            row['exchange_rate_id']=NULL
        result.append(row)
    require(len(result)>=2 and sum((signed(r) for r in result),ZERO)==0,'Reconstructed journal not balanced '+key)
    return result,nextid


def verify_header(h,periods,seen):
    k=h['journal_entry_id']
    p=periods[h['fiscal_period_id']]
    require(k not in seen and h['journal_status']=='DRAFT' and h['functional_currency_code']=='GBP'
        and p['period_status']=='OPEN' and p['start_date']<=h['entry_date']<=p['end_date'],
        'Journal header not eligible for draft posting '+k)
    seen.add(k)


def verify_group(h,rows,byid,banks,dimids,ids,balances,turnover):
    require(len(rows)>=2 and sorted(int(r['line_number']) for r in rows)==list(range(1,len(rows)+1)),
            'Invalid journal line sequence '+h['posting_event_key'])
    n=ZERO
    for r in rows:
        ident=r['journal_entry_line_id'];a=byid[r['account_id']]
        require(ident not in ids and r['journal_entry_id']==h['journal_entry_id']
            and yes(a['is_active']) and yes(a['is_postable']),'Invalid line ID/account '+ident)
        ids.add(ident)
        dr=D(r['debit_amount_gbp']);cr=D(r['credit_amount_gbp'])
        require(dr>=0 and cr>=0 and (dr>0)!=(cr>0)
            and dr==q(dr)==D(r['debit_amount']) and cr==q(cr)==D(r['credit_amount'])
            and r['currency_code']=='GBP' and D(r['exchange_rate_to_gbp'])==1,
            'Invalid draft functional line '+ident)
        for d in DIMS:
            v=r.get(d)
            if v not in NULLS:
                require(v in dimids[d],'Unknown journal dimension '+d+' '+ident)
        if r.get('department_id') not in NULLS:
            require(dimids['department_id'][r['department_id']]['branch_id']==r['branch_id'],'Department branch mismatch')
        if r.get('bank_account_id') not in NULLS:
            b=banks[r['bank_account_id']]
            require(b['account_id']==r['account_id'] and b['branch_id']==r['branch_id'],'Bank account/branch mismatch')
        code=a['account_code']
        balances[code]+=dr-cr;turnover[code][0]+=dr;turnover[code][1]+=cr;n+=dr-cr
    require(n==0,'Unbalanced journal '+h['posting_event_key'])


def cash_match_plan(bankrows,carry):
    e=index(carry,'bank_transaction_id')
    result={}
    for r in bankrows:
        kind=r['transaction_type'];key=r['transaction_reference']
        key=r['external_reference'] if kind.startswith('TRANSFER_') else key+':SETTLEMENT' if kind=='EXPENSE' else key
        lookup=(key,r['bank_account_id'],r['transaction_date'])
        require(lookup not in result,'Ambiguous bank journal match '+str(lookup))
        amount=D(r['amount'])
        expected=amount if r['currency_code']=='GBP' else D(e[r['bank_transaction_id']]['spot_signed_gbp'])+D(e[r['bank_transaction_id']]['realised_gain_gbp'])
        result[lookup]=(expected,r['bank_transaction_id'])
    return result


def validate_cash_group(h,rows,expected,used,opening,valuation,categories):
    for r in rows:
        bid=r.get('bank_account_id')
        if bid in NULLS:
            continue
        v=signed(r)
        key=h['posting_event_key']
        if key.startswith('OPENING:'):
            opening[bid]+=v
        elif key.startswith('FX_REVALUE:'):
            require(r.get('cash_flow_category') in NULLS,'Valuation incorrectly classified as a cash flow')
            valuation[bid]+=v
        else:
            k=key,bid,h['entry_date']
            require(k in expected and k not in used and expected[k][0]==v,'Cash functional journal mismatch '+str(k))
            used.add(k)
            categories[r['cash_flow_category']]+=v


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    commercial=module(scripts/'121_integrate_learning_fx_commercial_subledgers.py','stage121')
    reports=root/'reports'
    names=('phase09l6z_learning_ageing_financial_integration.json','phase09l7a_learning_fx_pricing_plan.json',
        'phase09l7b_learning_fx_subledger_cashflow_plan.json','phase09l7c_learning_fx_commercial_subledger_integration.json',
        'phase09l7d_learning_fx_bank_integration.json','phase09l7e_learning_fx_inventory_procurement.json',
        'phase09l7f_learning_fx_gains_losses.json')
    bp,pp,sp,cp,kp,ip,vp=(reports/n for n in names)
    hashes={f:age.sha(f) for f in (bp,pp,sp,cp,kp,ip,vp)}
    b,p,s,c,bank,i,v=(age.load(f) for f in (bp,pp,sp,cp,kp,ip,vp))
    require(all(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256'] and not r['database_loaded']
        for r in (b,p,s,c,bank,i,v)) and b['gbp_financial_integration_complete']
        and c['commercial_csv_integration_complete'] and c['subledger_csv_integration_complete']
        and bank['bank_cash_replay_pass'] and bank['opening_funding_reconciled'] and bank['bank_funding_final']
        and i['inventory_csv_integration_complete'] and i['procurement_bridge_complete']
        and v['realised_fx_bridge_complete'] and v['bank_carrying_values_complete'] and v['terminal_valuation_complete']
        and all(r['baseline_unchanged'] for r in (p,s,c,bank,i,v))
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]==c['pricing_plan_sha256']
        and c['subledger_plan_sha256']==hashes[sp]==bank['subledger_plan_sha256']==v['subledger_plan_sha256']
        and bank['commercial_integration_sha256']==hashes[cp]==i['commercial_integration_sha256']==v['commercial_integration_sha256']
        and i['bank_integration_sha256']==hashes[kp]==v['bank_integration_sha256']
        and v['inventory_procurement_sha256']==hashes[ip]
        and v['commercial_workspace']==i['commercial_workspace']==bank['commercial_workspace']==c['plan_path']
        and v['bank_workspace']==i['bank_workspace']==bank['plan_path'] and v['inventory_workspace']==i['plan_path']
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
    inv=gate(i,'fx_learning_inventory_',5);vd=gate(v,'fx_learning_valuation_',6)
    base=w/'data/generated/learning';mp=base/'canonical_dataset_manifest.json';cfgp=w/'config/learning.json'
    hashes.update({mp:age.sha(mp),cfgp:age.sha(cfgp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
        hashes[cfgp]==b['configuration_sha256']==p['configuration_sha256']==c['configuration_sha256']
        ==bank['configuration_sha256']==i['configuration_sha256']==v['configuration_sha256'],
        'Baseline manifest/configuration changed')
    m,cfg=age.load(mp),age.load(cfgp)
    require(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and
        m['table_count']==len(m['tables'])==53 and m['total_rows']==b['total_rows'],'Baseline manifest coverage')
    paths={};counts={};columns={};up={}
    for t in m['tables']:
        f=(w/t['path']).resolve()
        require(f.is_relative_to(base) and t['table'] not in paths and age.sha(f)==t['sha256'],'Baseline CSV changed '+t['table'])
        paths[t['table']]=f;counts[t['table']]=t['rows'];columns[t['table']]=t['columns'];hashes[f]=t['sha256']
    require(sum(counts.values())==m['total_rows'],'Baseline row total mismatch')
    for folder,digest in m['upstream_manifest_sha256'].items():
        f=(base/folder/'manifest.json').resolve()
        require(f.is_relative_to(base) and age.sha(f)==digest,'Upstream manifest changed')
        hashes[f]=digest;up[folder]=age.load(f)
    def old_table(n):
        data=list(age.rows(paths[n]))
        require(len(data)==counts[n],'Baseline table count mismatch '+n)
        return data
    def candidate(path,report,n):
        data=list(age.rows(path/(n+'.csv')))
        require(len(data)==report['row_counts'][n],'Candidate row count mismatch '+n)
        return data
    ct=lambda n:candidate(cd,c,n)
    vt=lambda n:candidate(vd,v,n)
    def aux(folder,n):
        f=(base/folder/(n+'.csv')).resolve()
        require(f.is_relative_to(base) and age.sha(f)==up[folder][n+'_sha256'],'Auxiliary input changed '+n)
        hashes[f]=up[folder][n+'_sha256']
        data=list(age.rows(f))
        require(len(data)==up[folder][n],'Auxiliary count mismatch '+n)
        return data
    ac=index(ct('accounts'),'account_code');byid=index(list(ac.values()),'account_id')
    banks=index(ct('bank_accounts'),'bank_account_id')
    periods=index(old_table('fiscal_periods'),'fiscal_period_id')
    dimtables=dict(branch_id='branches',department_id='departments',customer_id='customers',
        supplier_id='suppliers',product_id='products',warehouse_id='warehouses')
    dimids={k:index(old_table(t),k) for k,t in dimtables.items()};dimids['bank_account_id']=banks
    headers=old_table('journal_entries');bykey=index(headers,'posting_event_key');byjid=index(headers,'journal_entry_id')
    require(len(headers)==counts['journal_entries'],'Original header count mismatch')
    headerfields=columns['journal_entries'];linefields=columns['journal_entry_lines']
    openhdr=index(candidate(bd,bank,'opening_journal_entries'),'journal_entry_id')
    openlines=defaultdict(list)
    for r in candidate(bd,bank,'opening_journal_entry_lines'):
        openlines[r['journal_entry_id']].append(r)
    require(set(openhdr)==set(openlines)=={r['journal_entry_id'] for r in headers if r['journal_type']=='OPENING'},
        'Opening journal ID coverage mismatch')
    for k,h in openhdr.items():
        require(h==byjid[k],'Opening journal header changed')
    print('Building affected journal posting plans...',flush=True)
    tx=candidate(bd,bank,'bank_transactions')
    carry=vt('bank_fx_carrying_events')
    changes,adds,omitted,terminal,real,unreal=build_plan(ct,vt,tx,carry,
        candidate(inv,i,'supplier_invoice_posting_bridge'),vt('closing_fx_valuation'),
        candidate(inv,i,'inventory_accounting_events'),aux('inventory','inventory_accounting_events'),
        aux('customer_invoices','customer_invoice_accounting_events'),ac,banks,bykey)
    require(real['gain']==D(v['gross_realised_gains_gbp']) and real['loss']==D(v['gross_realised_losses_gbp'])
        and unreal['gain']==D(v['gross_unrealised_gains_gbp']) and unreal['loss']==D(v['gross_unrealised_losses_gbp']),
        'FX planned gross gains/losses differ from stage 124')
    expected_cash=cash_match_plan(tx,carry)
    require(len(expected_cash)==bank['bank_transactions'],'Cash match plan coverage mismatch')
    # Stream original lines, rather than retaining the entire large journal
    # table in memory. First find the maximum original identity.
    nextid=0;original_line_count=0
    for r in age.rows(paths['journal_entry_lines']):
        nextid=max(nextid,int(r['journal_entry_line_id']));original_line_count+=1
    require(original_line_count==counts['journal_entry_lines'],'Original journal line count mismatch')
    nextjid=max(int(k) for k in byjid)
    out=Path(tempfile.mkdtemp(prefix='fx_learning_gl_',dir=cal))
    print('Candidate workspace:',out,flush=True)
    bal=Counter();turn=defaultdict(lambda:[ZERO,ZERO]);headers_seen=set();line_ids=set()
    oldbal=Counter();oldturn=defaultdict(lambda:[ZERO,ZERO]);oldids=set();oldheaders=set()
    usedcash=set();opening=Counter();valuation=Counter();categories=Counter()
    affected=set();visited=set();suppressed=set();kept_lines=0;replaced_lines=0;new_line_count=0
    hp=out/'journal_entries.csv';lp=out/'journal_entry_lines.csv'
    def period(day):
        eligible=[r for r in periods.values() if r['start_date']<=day<=r['end_date'] and r['period_status']=='OPEN']
        require(len(eligible)==1,'Missing open fiscal period '+day)
        return eligible[0]['fiscal_period_id']
    with hp.open('w',encoding='utf-8',newline='') as hf,lp.open('w',encoding='utf-8',newline='') as lf:
        hw=csv.DictWriter(hf,fieldnames=headerfields,restval=NULL);hw.writeheader()
        lw=csv.DictWriter(lf,fieldnames=linefields,restval=NULL);lw.writeheader()
        def write(h,rows):
            verify_header(h,periods,headers_seen)
            verify_group(h,rows,byid,banks,dimids,line_ids,bal,turn)
            validate_cash_group(h,rows,expected_cash,usedcash,opening,valuation,categories)
            hw.writerow(h);lw.writerows(rows)
        print('Streaming original draft journals...',flush=True)
        for jid,group in itertools.groupby(age.rows(paths['journal_entry_lines']),key=lambda r:r['journal_entry_id']):
            require(jid not in visited and jid in byjid,'Original journal groups are not unique/contiguous')
            visited.add(jid)
            old=list(group);h=byjid[jid];key=h['posting_event_key']
            verify_header(h,periods,oldheaders)
            # Baseline bank dimensions refer to the same existing GBP IDs and
            # account IDs, although opening cash is higher in the candidate.
            verify_group(h,old,byid,banks,dimids,oldids,oldbal,oldturn)
            if jid in openlines:
                rows=openlines[jid]
                require({r['journal_entry_line_id'] for r in rows}=={r['journal_entry_line_id'] for r in old},
                    'Opening line identity changed')
                write(h,rows)
                kept_lines+=len(rows)
            elif key in omitted:
                suppressed.add(key)
                replaced_lines+=len(old)
                continue
            elif key in changes:
                plan=changes[key]
                require(plan['source']['day']==h['entry_date'],'Replacement journal date mismatch '+key)
                rows,nextid=make_lines(jid,key,plan,old,ac,byid,banks,linefields,nextid)
                write(h,rows);affected.add(key);replaced_lines+=len(old);new_line_count+=len(rows)
            else:
                write(h,old);kept_lines+=len(old)
            if len(visited)%50000==0:
                print('  Original journals checked:',len(visited),flush=True)
        require(visited==set(byjid) and affected==set(changes) and suppressed==omitted and len(oldids)==original_line_count,
            'Original journal coverage mismatch')
        print('Adding new credit-tax journals if needed...',flush=True)
        def new_header(key,plan):
            nonlocal nextjid
            nextjid+=1;src=plan['source'];jid=str(nextjid)
            h={f:NULL for f in headerfields}
            h.update(journal_entry_id=jid,journal_reference=f'JE-FX-{nextjid:09}',
                fiscal_period_id=period(src['day']),entry_date=src['day'],journal_type='SYSTEM',journal_status='DRAFT',
                functional_currency_code='GBP',posting_event_key=key,description=key,
                prepared_by_employee_id=headers[0]['prepared_by_employee_id'],is_system_generated='true',
                source_type=src['source_type'],source_id=src['source_id'])
            return h
        for key,plan in sorted(adds.items()):
            h=new_header(key,plan)
            rows,nextid=make_lines(h['journal_entry_id'],key,plan,[],ac,byid,banks,linefields,nextid)
            write(h,rows);new_line_count+=len(rows)
        # Historical controls must reconcile before terminal FX is applied.
        for code,expected in v['historical_subledger_controls_signed_gbp'].items():
            require(bal[code]==D(expected),'Historical subledger control mismatch '+code+': '+str(bal[code]))
        for bid,r in banks.items():
            code=byid[r['account_id']]['account_code']
            expected=D(bank['bank_accounts'][bid]['closing']) if r['currency_code']=='GBP' else D(v['bank_accounts'][bid]['carrying_gbp'])
            require(bal[code]==expected and opening[bid]==D(r['opening_balance']),
                'Historical bank control mismatch '+bid)
        require(-bal['7300']==real['gain'] and bal['7400']==real['loss'],'Historical realised FX GL mismatch')
        historical=dict(bal)
        print('Adding',len(terminal),'terminal revaluation journals...',flush=True)
        for key,plan in sorted(terminal.items()):
            h=new_header(key,plan)
            rows,nextid=make_lines(h['journal_entry_id'],key,plan,[],ac,byid,banks,linefields,nextid,True)
            write(h,rows);new_line_count+=len(rows)
    require(usedcash==set(expected_cash),'Unmatched cash journal lines')
    require(len(headers_seen)==len(headers)-len(omitted)+len(adds)+len(terminal)
        and len(line_ids)==kept_lines+new_line_count and original_line_count==kept_lines+replaced_lines,
        'Journal counts do not reconcile')
    baseline=financials(oldbal,ac)
    certified=b['financial_statements_gbp']
    require(all(baseline[k]==D(certified[k]) for k in ('net_revenue','gross_profit','ebitda','ebit',
        'profit_before_tax','assets','liabilities','equity')) and oldbal['7300']==oldbal['7400']==0,
        'Original GBP financial statements could not be reproduced')
    baseline_tb_debit=sum((max(ZERO,a) for a in oldbal.values()),ZERO)
    baseline_tb_credit=sum((max(ZERO,-a) for a in oldbal.values()),ZERO)
    require(baseline_tb_debit==D(certified['closing_trial_balance_debit']) and
            baseline_tb_credit==D(certified['closing_trial_balance_credit']),'Original trial balance mismatch')
    require(all(bal[k]==D(expected) for k,expected in v['expected_terminal_subledger_controls_signed_gbp'].items()),
        'Terminal subledger control mismatch')
    require(all(bal[code]-historical.get(code,ZERO)==D(amount) for code,amount in v['valuation_adjustments_signed_gbp'].items()),
        'Terminal carrying-value adjustment mismatch')
    require(-bal['7300']==real['gain']+unreal['gain'] and bal['7400']==real['loss']+unreal['loss']
        and -bal['7300']-bal['7400']==D(v['net_total_fx_gain_gbp']),'Final FX gain/loss account mismatch')
    require(bal['1300']==D(i['inventory_reconciliation']['closing_gbp'])
        and bal['5100']==D(i['inventory_reconciliation']['cogs_gbp'])
        and -bal['2500']==D(i['reconciliation']['closing_grni_gbp'])
        and -bal['3100']==D(bank['opening_funding']['after']['opening_equity_gbp']),
        'Inventory/COGS/GRNI/opening equity check failed')
    bank_results={}
    for bid,r in banks.items():
        code=byid[r['account_id']]['account_code']
        expected=D(bank['bank_accounts'][bid]['closing']) if r['currency_code']=='GBP' else D(v['bank_accounts'][bid]['closing_gbp'])
        require(bal[code]==expected,'Terminal bank balance mismatch '+bid)
        bank_results[bid]=dict(currency=r['currency_code'],closing_native=bank['bank_accounts'][bid]['closing'],
            historical_carrying_gbp=historical[code],terminal_adjustment_gbp=valuation[bid],closing_gbp=bal[code])
    closing_cash=sum((r['closing_gbp'] for r in bank_results.values()),ZERO)
    opening_cash=sum(opening.values(),ZERO)
    require(closing_cash==D(v['gbp_functional_closing_cash']) and
        opening_cash==D(bank['gbp_opening_cash']) and
        closing_cash==opening_cash+sum(categories.values(),ZERO)+sum(valuation.values(),ZERO),
        'Functional carrying cash bridge mismatch')
    require(categories['INTERNAL_TRANSFER']==0,'Internal transfers not zero-net')
    debits=sum((max(a,ZERO) for a in bal.values()),ZERO);credits=sum((max(-a,ZERO) for a in bal.values()),ZERO)
    require(debits==credits and sum(x[0] for x in turn.values())==sum(x[1] for x in turn.values()),'Trial balance mismatch')
    fs=financials(bal,ac)
    fs.update(opening_cash=opening_cash,closing_cash=closing_cash,terminal_bank_valuation=sum(valuation.values(),ZERO),
        cash_bridge_difference=ZERO,closing_trial_balance_debit=debits,closing_trial_balance_credit=credits)
    fs['gross_margin_pct']=fs['gross_profit']*100/fs['net_revenue']
    fs['ebitda_margin_pct']=fs['ebitda']*100/fs['net_revenue']
    tb=[dict(account_code=code,account_name=r['account_name'],debit_turnover_gbp=str(turn[code][0]),
        credit_turnover_gbp=str(turn[code][1]),closing_debit_gbp=str(max(bal[code],ZERO)),
        closing_credit_gbp=str(max(-bal[code],ZERO))) for code,r in sorted(ac.items())]
    tbp=out/'trial_balance.csv';commercial.write_csv(tbp,tb)
    # Independently read the actual CSVs back and verify counts/functional totals.
    readheaders=sum(1 for _ in age.rows(hp));readlines=0;readbal=Counter();readgross=Counter()
    for r in age.rows(lp):
        readlines+=1;readbal[byid[r['account_id']]['account_code']]+=signed(r)
        readgross['debit']+=D(r['debit_amount_gbp']);readgross['credit']+=D(r['credit_amount_gbp'])
    require(readheaders==len(headers_seen) and readlines==len(line_ids) and
        all(readbal[k]==bal[k] for k in set(readbal)|set(bal)) and readgross['debit']==readgross['credit'],
        'Actual output CSV readback differs')
    files={f.name:age.sha(f) for f in (hp,lp,tbp)}
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],bank_integration_sha256=hashes[kp],
        inventory_procurement_sha256=hashes[ip],fx_valuation_sha256=hashes[vp],
        commercial_workspace=c['plan_path'],bank_workspace=bank['plan_path'],
        inventory_workspace=i['plan_path'],valuation_workspace=v['plan_path'],
        plan_path=str(out.relative_to(root)),table_count=2,evidence_file_count=1,
        row_counts=dict(journal_entries=readheaders,journal_entry_lines=readlines,trial_balance=len(tb)),
        original_journal_count=len(headers),original_line_count=original_line_count,journal_count=readheaders,line_count=readlines,
        replaced_journals=len(changes),added_credit_tax_journals=len(adds),suppressed_zero_credit_tax_journals=len(omitted),
        revaluation_journals=len(terminal),opening_journals=len(openhdr),preserved_line_ids=kept_lines,
        accounts_reconciled=len(ac),matched_cash_journal_lines=len(usedcash),bank_accounts=bank_results,
        historical_controls_signed_gbp={k:historical[k] for k in v['historical_subledger_controls_signed_gbp']},
        terminal_controls_signed_gbp={k:bal[k] for k in v['expected_terminal_subledger_controls_signed_gbp']},
        realised_fx_gbp=real['gain']-real['loss'],unrealised_fx_gbp=unreal['gain']-unreal['loss'],
        gross_realised_gains_gbp=real['gain'],gross_realised_losses_gbp=real['loss'],
        gross_unrealised_gains_gbp=unreal['gain'],gross_unrealised_losses_gbp=unreal['loss'],
        net_total_fx_gain_gbp=fs['net_fx_gain'],closing_cash_gbp=closing_cash,
        trial_balance_difference_gbp=debits-credits,financial_statements_gbp=fs,
        carrying_cash_movements_by_category_gbp=dict(categories),
        inventory_and_grni_control_pass=True,opening_equity_pass=True,subledger_control_pass=True,
        balanced_draft_journals_pass=True,bank_functional_carrying_reconciliation_pass=True,
        general_ledger_reconstruction_complete=True,native_bank_lines_complete=False,
        interim_revaluation_complete=False,monetary_advance_policy=v['monetary_advance_policy'],
        sha256=files,baseline_unchanged=True,fx_integration_complete=False,
        ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope='Draft functional-GBP ledger, balanced original/changed and terminal journals; full control-account, bank carrying and trial balance checks. Native FX cash-line amounts and reconciliation, spot cash flow statement, interim exchange valuation policy, budget approval and SQL certification pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7g_learning_fx_general_ledger.json'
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
