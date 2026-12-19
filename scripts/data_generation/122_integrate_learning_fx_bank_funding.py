"""Phase 09L7D: exact FX bank replay and paired opening funding journals.

Use the stage 120 cash plan and stage 121 physical subledgers. Retain the
original GBP transfer economics and transaction IDs. Prove per-bank liquidity,
native-currency balances, and opening equity in an isolated candidate. No
canonical promotion, bank carrying-value revaluation, or database loading.
"""
import argparse
import importlib.util
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ZERO=D(0)
NULLS=(None,'',r'\N')
CASH_TYPES=(('customer_payment',1),('supplier_payment',-1),
            ('customer_refund',-1),('supplier_refund',1))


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
    result={r[key]:r for r in rows}
    require(len(result)==len(rows),'Duplicate '+key)
    return result


def compare_gbp(row,old):
    for k in set(row)|set(old):
        a,b=row.get(k),old.get(k)
        if k=='exchange_rate_id':
            same=a==b or (a in NULLS and b in NULLS)
        elif k in ('amount','exchange_rate_to_gbp'):
            same=D(a)==D(b)
        else:
            same=a==b
        require(same,'Unplanned GBP cash change: '+k)


def cash_sources(age,fx,old_table,new_table,flows,rates,banks,bank_ids):
    lookup={r['source_type'].upper()+':'+r['source_id']:r for r in flows}
    require(len(lookup)==len(flows),'Duplicate planned cash source')
    sources={}
    counts=Counter()
    all_sources={}
    for typ,sign in CASH_TYPES:
        key=typ+'_id'
        daycol='payment_date' if typ.endswith('payment') else 'refund_date'
        old=index(old_table(typ+'s'),key)
        new=index(new_table(typ+'s'),key)
        require(set(old)==set(new),'Cash document IDs changed: '+typ)
        for k,r in new.items():
            before=old[k]
            ref=typ.upper()+':'+k
            require(before['currency_code']=='GBP' and D(before['exchange_rate_to_gbp'])==1
                    and D(before['amount'])>0 and D(r['amount'])>0,'Invalid cash document')
            require(r['bank_account_id'] in banks and
                    r['currency_code']==banks[r['bank_account_id']]['currency_code'],'Currency/bank mismatch')
            all_sources[ref]=(r,daycol,D(sign))
            if r['currency_code']=='GBP':
                require(ref not in lookup,'Expected converted source remained GBP')
                compare_gbp(r,before)
                continue
            f=lookup[ref]
            c=r['currency_code']
            rd,rid,rate=fx.spot(age,rates,c,r[daycol])
            require(c in bank_ids and r['bank_account_id']==bank_ids[c] and
                r[daycol]==before[daycol]==f['payment_date'] and
                f['original_bank_account_id']==before['bank_account_id'] and
                D(f['original_amount_gbp'])==D(before['amount'])*sign and
                f['currency_code']==c and f['rate_date']==rd and
                r['exchange_rate_id']==f['exchange_rate_id']==rid and
                D(r['exchange_rate_to_gbp'])==D(f['settlement_rate'])==rate and
                D(f['signed_cash_foreign'])==D(r['amount'])*sign and
                D(f['signed_cash_gbp'])==q(D(r['amount'])*sign*rate),
                'Cash plan or rate mismatch '+ref)
            allowed={'amount','bank_account_id','currency_code','exchange_rate_id','exchange_rate_to_gbp'}
            require(all(r.get(field)==before.get(field) for field in (set(r)|set(before))-allowed),
                    'Unplanned source identity change '+ref)
            sources[ref]=f
            counts[typ]+=1
    require(set(sources)==set(lookup),'Unmatched cash plan documents')
    return sources,all_sources,dict(counts)


def replay(oldbanks,banks,tx,sources,all_sources,plan,rerouted):
    """Recalculate original and candidate statements, both daily and intraday."""
    old=index(oldbanks,'bank_account_id')
    new=index(banks,'bank_account_id')
    original={k:D(r['opening_balance']) for k,r in old.items()}
    old_min=original.copy()
    opening={k:D(r['opening_balance']) for k,r in new.items()}
    balances=opening.copy()
    lows=opening.copy()
    daily_net=defaultdict(lambda:ZERO)
    daily_out=defaultdict(lambda:ZERO)
    inflow=defaultdict(lambda:ZERO)
    outflow=defaultdict(lambda:ZERO)
    gbp_value=defaultdict(lambda:ZERO)
    matched=set()
    matched_docs=set()
    seen=set()
    references=set()
    newrows=[]
    actual_rerouted=[]
    for r0 in sorted(tx,key=lambda r:(r['transaction_date'],int(r['bank_transaction_id']))):
        r=r0.copy()
        k=r['bank_account_id']
        ident=r['bank_transaction_id']
        ref=r['transaction_reference']
        day=r['transaction_date']
        v=D(r['amount'])
        require(ident not in seen and k in old and r['currency_code']=='GBP' and
                D(r['exchange_rate_to_gbp'])==1 and v!=0,'Invalid baseline bank row '+ident)
        seen.add(ident)
        original[k]+=v
        old_min[k]=min(old_min[k],original[k])
        require(original[k]==D(r['statement_balance']),'Baseline statement mismatch '+ident)
        if ref in all_sources:
            require(ref not in matched_docs,'Cash document has multiple bank rows '+ref)
            matched_docs.add(ref)
            doc,daycol,sign=all_sources[ref]
            require(doc[daycol]==day,'Bank document date mismatch '+ref)
        if ref in sources:
            f=sources[ref]
            require(ref not in matched and f['original_bank_account_id']==k and
                    D(f['original_amount_gbp'])==v and f['payment_date']==day,
                    'Rerouted source identity mismatch '+ref)
            matched.add(ref)
            k=doc['bank_account_id']
            v=D(f['signed_cash_foreign'])
            r.update(bank_account_id=k,currency_code=f['currency_code'],amount=str(v),
                exchange_rate_to_gbp=f['settlement_rate'],exchange_rate_id=f['exchange_rate_id'],
                statement_reference=f'SYN-{k}-{day[:7].replace("-","")}')
        elif ref in all_sources:
            require(doc['currency_code']=='GBP' and doc['bank_account_id']==k and
                    D(doc['amount'])*sign==v,'Unconverted cash row/document mismatch '+ref)
        # All non-rerouted economic fields, including transfers and capital,
        # stay unchanged; only the calculated statement balance is replaced.
        require(k in new and r['currency_code']==new[k]['currency_code'] and
                (k,ref) not in references,'Target bank currency/reference mismatch')
        references.add((k,ref))
        balances[k]+=v
        lows[k]=min(lows[k],balances[k])
        daily_net[k,day]+=v
        daily_out[k,day]+=min(v,ZERO)
        inflow[k]+=max(v,ZERO)
        outflow[k]+=max(-v,ZERO)
        gbp_value[k]+=q(v*D(r['exchange_rate_to_gbp']))
        r['statement_balance']=str(balances[k])
        newrows.append(r)
        if ref in sources:
            actual_rerouted.append(dict(transaction_reference=ref,transaction_date=day,
                original_bank_account_id=r0['bank_account_id'],currency_code=r['currency_code'],
                signed_cash_foreign=str(v),projected_foreign_balance=str(balances[k]-opening[k])))
    require(matched==set(sources) and matched_docs==set(all_sources),
            'Bank documents not fully matched')
    require(actual_rerouted==rerouted,'Stage 120 exact rerouting sequence not reproduced')
    conservative=opening.copy()
    day_balance=opening.copy()
    for (k,day),v in sorted(daily_net.items(),key=lambda x:(x[0][1],x[0][0])):
        conservative[k]=min(conservative[k],day_balance[k]+daily_out[k,day])
        day_balance[k]+=v
    results={}
    for k,r in new.items():
        cur=r['currency_code']
        if cur=='GBP':
            p=plan['gbp_accounts'][k]
            require(old_min[k]==D(p['baseline_minimum_gbp']) and
                    opening[k]==D(p['proposed_opening_gbp']) and
                    balances[k]==D(p['proposed_closing_gbp']) and
                    conservative[k]==D(p['adjusted_minimum_gbp']) and
                    lows[k]==D(p['projected_minimum_gbp'])+D(p['additional_opening_gbp']) and
                    conservative[k]>=5000,'GBP bank funding/replay mismatch '+k)
        else:
            p=plan['foreign_accounts'][cur]
            require(opening[k]==D(p['proposed_opening_foreign']) and
                    balances[k]==D(p['proposed_closing_foreign']) and
                    conservative[k]==D(p['adjusted_minimum_foreign']) and
                    lows[k]==opening[k]-D(p['minimum_opening_foreign']) and
                    conservative[k]>=0,'Foreign bank funding/replay mismatch '+k)
        require(balances[k]==day_balance[k]==opening[k]+inflow[k]-outflow[k] and
                lows[k]>=conservative[k],'Independent bank reconciliation mismatch '+k)
        results[k]=dict(currency=cur,opening=opening[k],minimum=lows[k],
            conservative_minimum=conservative[k],inflow=inflow[k],outflow=outflow[k],
            closing=balances[k],net_transaction_value_gbp=gbp_value[k])
    require(len(newrows)==len(tx) and {r['bank_transaction_id'] for r in newrows}==seen,
            'Bank transaction identity mismatch')
    return newrows,results,original


def validate_transfers(transfers,before,after):
    """Check both immutable GBP legs by ID and prove zero net transfer cash."""
    old=index(before,'bank_transaction_id')
    new=index(after,'bank_transaction_id')
    ids=set()
    total=ZERO
    for t in transfers:
        require(t['transfer_status']=='COMPLETED' and t['from_currency_code']==t['to_currency_code']=='GBP'
            and D(t['transfer_exchange_rate'])==1 and D(t['transfer_fee'])==D(t['fee_value_gbp'])==0
            and D(t['amount_sent'])==D(t['amount_received'])==D(t['sent_value_gbp'])==D(t['received_value_gbp'])>0,
            'Unsupported historical transfer')
        for idcol,bank,amount in [('outgoing_bank_transaction_id','from_bank_account_id',-D(t['amount_sent'])),
                ('incoming_bank_transaction_id','to_bank_account_id',D(t['amount_received']))]:
            k=t[idcol];a,b=old[k],new[k]
            require(k not in ids and a['bank_account_id']==t[bank] and a['transaction_date']==t['transfer_date']
                and D(a['amount'])==amount and a['currency_code']=='GBP'
                and a['external_reference']==t['transfer_reference'],'Transfer leg mismatch')
            require(all(a.get(f)==b.get(f) for f in set(a)|set(b) if f!='statement_balance'),
                    'Historical transfer economic fields changed')
            ids.add(k)
            total+=amount
    require(ids=={r['bank_transaction_id'] for r in before if r['transaction_type'] in ('TRANSFER_OUT','TRANSFER_IN')}
            and total==0,'Transfer coverage or net cash mismatch')
    return len(ids)


def opening_journals(headers,lines,accounts,oldbanks,newbanks,summary,plan):
    """Rebase each funded bank's original opening debit and equity credit."""
    accounts=index(accounts,'account_id')
    old=index(oldbanks,'bank_account_id')
    new=index(newbanks,'bank_account_id')
    opening=[r.copy() for r in headers if r['journal_type']=='OPENING']
    hi=index(opening,'journal_entry_id')
    rows=[r.copy() for r in lines if r['journal_entry_id'] in hi]
    index(rows,'journal_entry_line_id')
    groups=defaultdict(list)
    for r in rows:
        groups[r['journal_entry_id']].append(r)
    require(set(groups)==set(hi),'Opening journal line coverage')
    def validate(rows,banks):
        debit=credit=stock=ZERO
        cash={}
        for ji,g in groups.items():
            h=hi[ji]
            require(len(g)==2 and h['functional_currency_code']=='GBP','Unsupported opening journal structure')
            d=[r for r in g if D(r['debit_amount_gbp'])>0]
            c=[r for r in g if D(r['credit_amount_gbp'])>0]
            require(len(d)==len(c)==1 and d[0] is not c[0],'Opening journal entry not a debit/credit pair')
            dr,cr=d[0],c[0]
            v=D(dr['debit_amount_gbp'])
            require(accounts[cr['account_id']]['account_code']=='3100' and cr['bank_account_id'] in NULLS
                and D(cr['credit_amount_gbp'])==v,'Opening equity pair mismatch')
            for r in g:
                require(r['currency_code']=='GBP' and D(r['exchange_rate_to_gbp'])==1
                    and D(r['debit_amount'])==D(r['debit_amount_gbp'])
                    and D(r['credit_amount'])==D(r['credit_amount_gbp'])
                    and (D(r['debit_amount'])==0 or D(r['credit_amount'])==0),
                    'Opening currency or amount mismatch')
            k=dr['bank_account_id']
            if k not in NULLS:
                require(k not in cash and k in banks and dr['account_id']==banks[k]['account_id']
                    and dr['branch_id']==banks[k]['branch_id'] and h['entry_date']==banks[k]['opening_balance_date']
                    and v==D(banks[k]['opening_balance']),'Opening bank debit mismatch '+k)
                cash[k]=v
            else:
                require(accounts[dr['account_id']]['account_code']=='1300','Unexpected nonbank opening account')
                stock+=v
            debit+=v;credit+=D(cr['credit_amount_gbp'])
        require(set(cash)=={k for k,b in banks.items() if D(b['opening_balance'])>0}
            and debit==credit==sum(cash.values(),ZERO)+stock,'Opening trial balance mismatch')
        return dict(opening_cash_gbp=sum(cash.values(),ZERO),opening_inventory_gbp=stock,
            opening_equity_gbp=credit,opening_debits_gbp=debit,opening_credits_gbp=credit)
    initial=validate(rows,old)
    require(all(initial[k]==D(summary[k]) for k in ('opening_cash_gbp','opening_inventory_gbp','opening_equity_gbp')),
            'Certified GBP opening evidence mismatch')
    adjustments={}
    for k,b in old.items():
        delta=D(new[k]['opening_balance'])-D(b['opening_balance'])
        require(delta==D(plan['gbp_accounts'][k]['additional_opening_gbp']) and delta>=0,
                'Funding delta mismatch '+k)
        if not delta:
            continue
        dr=next(r for r in rows if r['bank_account_id']==k and D(r['debit_amount_gbp'])>0)
        cr=next(r for r in groups[dr['journal_entry_id']] if D(r['credit_amount_gbp'])>0)
        for r,typ in [(dr,'debit'),(cr,'credit')]:
            for col in (typ+'_amount',typ+'_amount_gbp'):
                r[col]=str(D(r[col])+delta)
        adjustments[k]=delta
    require(all(D(b['opening_balance'])==0 for k,b in new.items() if k not in old),
            'Nonzero FX opening needs separate foreign contribution policy')
    revised=validate(rows,new)
    total=sum(adjustments.values(),ZERO)
    require(total==D(plan['additional_gbp_bank_opening_funding']) and
        revised['opening_cash_gbp']==initial['opening_cash_gbp']+total and
        revised['opening_equity_gbp']==initial['opening_equity_gbp']+total and
        revised['opening_inventory_gbp']==initial['opening_inventory_gbp'],
        'Opening capital reconciliation mismatch')
    return opening,rows,dict(before=initial,after=revised,additional_funding_by_bank_gbp=adjustments,
        opening_journals_adjusted=len(adjustments),additional_opening_equity_gbp=total)


def run(root):
    scripts=Path(__file__).resolve().parent
    age=module(scripts/'115_validate_learning_ageing_realism.py','stage115')
    pricing=module(scripts/'119_plan_learning_fx_pricing.py','stage119')
    fx=module(scripts/'120_plan_learning_fx_subledger_cashflows.py','stage120')
    commercial=module(scripts/'121_integrate_learning_fx_commercial_subledgers.py','stage121')
    reports=root/'reports'
    bp=reports/'phase09l6z_learning_ageing_financial_integration.json'
    pp=reports/'phase09l7a_learning_fx_pricing_plan.json'
    sp=reports/'phase09l7b_learning_fx_subledger_cashflow_plan.json'
    cp=reports/'phase09l7c_learning_fx_commercial_subledger_integration.json'
    hashes={p:age.sha(p) for p in (bp,pp,sp,cp)}
    b,p,s,c=(age.load(f) for f in (bp,pp,sp,cp))
    require(all(r['validation_pass'] and r['profile']=='learning' and r['workspace']==b['workspace']
        and r['canonical_manifest_sha256']==b['canonical_manifest_sha256'] and not r['database_loaded']
        for r in (b,p,s,c)) and b['gbp_financial_integration_complete'] and s['projected_reserve_pass']
        and s['exact_fx_subledger_plan_complete'] and c['commercial_csv_integration_complete']
        and c['subledger_csv_integration_complete'] and c['bank_master_candidate_complete']
        and c['exact_plan_reproduced'] and c['source_document_ids_preserved']
        and c['zero_source_records_removed'] and c['baseline_unchanged']
        and p['gbp_baseline_sha256']==hashes[bp] and s['pricing_plan_sha256']==hashes[pp]==c['pricing_plan_sha256']
        and c['subledger_plan_sha256']==hashes[sp] and c['subledger_plan_path']==s['plan_path']
        and c['pricing_plan_path']==p['plan_path']==s['pricing_plan_path'],'FX stage dependency gate failed')
    cal=(root/'data/calibration/learning').resolve()
    w=(root/b['workspace']).resolve()
    require(w.parent==cal and w.name.startswith('ageing_financial_learning_'),'Unsafe baseline path')
    def gate(r,prefix,count):
        path=(root/r['plan_path']).resolve()
        require(path.parent==cal and path.name.startswith(prefix) and r==age.load(path/'manifest.json')
                and len(r['sha256'])==count,'Incorrect plan manifest')
        hashes[path/'manifest.json']=age.sha(path/'manifest.json')
        for name,h in r['sha256'].items():
            f=(path/name).resolve()
            require(f.parent==path and age.sha(f)==h,'Plan checksum mismatch '+name)
            hashes[f]=h
        return path
    gate(p,'fx_learning_pricing_',8)
    sd=gate(s,'fx_learning_subledger_',4)
    cd=gate(c,'fx_learning_commercial_',22)
    base=w/'data/generated/learning'
    mp=base/'canonical_dataset_manifest.json'
    cfgp=w/'config/learning.json'
    hashes.update({mp:age.sha(mp),cfgp:age.sha(cfgp)})
    require(hashes[mp]==b['canonical_manifest_sha256'] and
        hashes[cfgp]==b['configuration_sha256']==p['configuration_sha256']==c['configuration_sha256'],
        'Baseline manifest/configuration changed')
    m,cfg=age.load(mp),age.load(cfgp)
    require(m['validation_pass'] and m['profile']==cfg['profile']=='learning' and
        m['table_count']==len(m['tables'])==53 and m['total_rows']==b['total_rows'],'Baseline manifest coverage')
    paths={};counts={}
    for t in m['tables']:
        f=(w/t['path']).resolve()
        require(f.is_relative_to(base) and t['table'] not in paths and age.sha(f)==t['sha256'],
                'Baseline CSV changed '+t['table'])
        paths[t['table']]=f
        counts[t['table']]=t['rows']
        hashes[f]=t['sha256']
    require(sum(counts.values())==m['total_rows'],'Baseline row total mismatch')
    for folder,digest in m['upstream_manifest_sha256'].items():
        f=(base/folder/'manifest.json').resolve()
        require(f.is_relative_to(base) and age.sha(f)==digest,'Upstream manifest changed')
        hashes[f]=digest
    def old_table(n):
        rs=list(age.rows(paths[n]))
        require(len(rs)==counts[n],'Baseline row count mismatch '+n)
        return rs
    def new_table(n):
        rs=list(age.rows(cd/(n+'.csv')))
        require(len(rs)==c['row_counts'][n],'Candidate row count mismatch '+n)
        return rs
    bank0=old_table('bank_accounts')
    banks=new_table('bank_accounts')
    accounts=new_table('accounts')
    expect_ac,expect_ba,ids=commercial.bank_masters(old_table('accounts'),bank0,s)
    require(accounts==expect_ac and banks==expect_ba and ids==c['foreign_bank_ids'],
            'Candidate bank master plan cannot be reproduced')
    rates,_,coverage=pricing.audit_rates(age,old_table('exchange_rates'),date.fromisoformat(cfg['start_date']),
        date.fromisoformat(cfg['end_date']))
    require(coverage==p['rate_coverage'],'Historical rates changed')
    flows=list(age.rows(sd/'foreign_cashflows.csv'))
    rerouted=list(age.rows(sd/'rerouted_cashflows.csv'))
    sources,docs,foreign_counts=cash_sources(age,fx,old_table,new_table,flows,rates,index(banks,'bank_account_id'),ids)
    require(foreign_counts==s['cashflow_counts'] and len(sources)==s['matched_cashflows']==c['foreign_cash_documents'],
            'Foreign cash count mismatch')
    print('Replaying',counts['bank_transactions'],'bank transactions...',flush=True)
    before=old_table('bank_transactions')
    tx,stats,old_closing=replay(bank0,banks,before,sources,docs,s,rerouted)
    require(sum(old_closing.values(),ZERO)==D(b['financial_statements_gbp']['closing_cash']),
            'Original GBP closing cash mismatch')
    transfers=old_table('bank_transfers')
    transfer_legs=validate_transfers(transfers,before,tx)
    print('Rebasing paired opening capital journals...',flush=True)
    oh,ol,funding=opening_journals(old_table('journal_entries'),old_table('journal_entry_lines'),
                                   accounts,bank0,banks,b['opening_summary'],s)
    require(funding['after']['opening_cash_gbp']==D(c['proposed_opening_cash_gbp']),
            'Candidate opening cash mismatch')
    out=Path(tempfile.mkdtemp(prefix='fx_learning_bank_',dir=cal))
    files={}
    row_counts={}
    for name,rows in [('bank_transactions',tx),('opening_journal_entries',oh),('opening_journal_entry_lines',ol)]:
        f=out/(name+'.csv')
        commercial.write_csv(f,rows)
        verified=list(age.rows(f))
        require(len(verified)==len(rows) and all(all(x.get(k,r'\N')==v for k,v in r.items())
            for x,r in zip(verified,rows)),'CSV readback mismatch '+name)
        files[f.name]=age.sha(f)
        row_counts[name]=len(rows)
    require(all(age.sha(f)==h for f,h in hashes.items()),'Immutable input changed')
    gbp=[v for v in stats.values() if v['currency']=='GBP']
    foreign={v['currency']:v for v in stats.values() if v['currency']!='GBP'}
    result=dict(validation_pass=True,profile='learning',workspace=b['workspace'],
        canonical_manifest_sha256=hashes[mp],configuration_sha256=hashes[cfgp],
        commercial_integration_sha256=hashes[cp],subledger_plan_sha256=hashes[sp],
        commercial_workspace=c['plan_path'],subledger_plan_path=s['plan_path'],
        plan_path=str(out.relative_to(root)),table_count=len(files),row_counts=row_counts,
        bank_transactions=len(tx),bank_accounts=stats,foreign_bank_ids=ids,
        foreign_cashflows=foreign_counts,matched_foreign_cashflows=len(sources),
        matched_cash_documents=len(docs),bank_transaction_ids_preserved=True,
        frozen_transfers_preserved=True,transfers_checked=len(transfers),transfer_legs_checked=transfer_legs,
        opening_funding=funding,gbp_opening_cash=sum((v['opening'] for v in gbp),ZERO),
        gbp_closing_cash=sum((v['closing'] for v in gbp),ZERO),
        minimum_gbp_bank_balance=min(v['minimum'] for v in gbp),
        minimum_conservative_gbp_bank_balance=min(v['conservative_minimum'] for v in gbp),
        foreign_closing_cash={k:v['closing'] for k,v in foreign.items()},
        independent_cash_replay_pass=True,bank_cash_replay_pass=True,opening_funding_reconciled=True,
        projected_reserve_pass=True,bank_funding_final=True,bank_carrying_values_complete=False,
        sha256=files,baseline_unchanged=True,fx_integration_complete=False,
        ageing_realism_approved=b['ageing_realism_approved'],capital_calibrated=False,
        learning_generation_ready=False,database_loaded=False,
        scope='Isolated physical bank transactions and opening journal subset. Exact cash rerouting, GBP reserve and nonnegative native-currency balances, unchanged transfer economics, and paired opening GBP equity funding. Foreign carrying values, inventory, GL, reconciliation, budget and SQL pending. Do not load.')
    payload=json.dumps(result,indent=2,default=str)+'\n'
    (out/'manifest.json').write_text(payload,encoding='utf-8')
    dest=reports/'phase09l7d_learning_fx_bank_integration.json'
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
