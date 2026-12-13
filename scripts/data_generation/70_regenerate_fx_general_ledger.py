"""Rebuild draft functional-GBP journals from verified FX bridges. Never loads DB."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def idx(rows,key):
    out={r[key]:r for r in rows};h.require(len(out)==len(rows),'Duplicate '+key);return out
def total(r):return sum(D(r[k])*s for k,s in [('subtotal_amount',1),('discount_amount',-1),('shipping_amount',1),('tax_amount',1)])
def fxline(g):return ('7300',-g) if g>=0 else ('7400',-g)
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(w.parent==cal and cap['validation_pass'] and h.digest(m)==cap['manifest_sha256'],'Capital gate');hashes={m:h.digest(m)};tables={t['table']:t for t in h.load(m)['tables']}
        for t in tables.values():
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def table(n):return h.read(w/tables[n]['path'])
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch '+stage)
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        c,cp=gate('4d4_development_fx_commercial_integration');s,sp=gate('4d5_development_fx_subledger_integration');b,bp=gate('4d6_development_fx_bank_integration');i,ip=gate('4d7_development_fx_inventory_integration');g,gp=gate('4d8_development_fx_procurement_reconciliation');r,rp=gate('4d9_development_fx_realised_bridge');v,vp=gate('4d10_development_fx_revaluation');k,kp=gate('4d11_development_fx_bank_carrying')
        for report,field,dep in [(s,'commercial_workspace',c),(b,'subledger_workspace',s),(i,'commercial_workspace',c),(i,'bank_workspace',b),(g,'inventory_workspace',i),(g,'commercial_workspace',c),(r,'commercial_workspace',c),(r,'subledger_workspace',s),(r,'bank_workspace',b),(r,'procurement_bridge',g),(v,'bank_workspace',b),(v,'realised_bridge',r),(k,'bank_workspace',b),(k,'revaluation_bridge',v)]:h.require(report[field]==dep['plan_path'],'Dependency mismatch '+field)
        h.require(i['inventory_reconciliation']['changed_movements']==0,'Changed inventory requires event regeneration')
        accounts=idx(h.read(sp/'accounts.csv'),'account_code');byid=idx(list(accounts.values()),'account_id');banks=idx(h.read(sp/'bank_accounts.csv'),'bank_account_id');bankcodes={bid:byid[x['account_id']]['account_code'] for bid,x in banks.items()};headers=table('journal_entries');oldlines=table('journal_entry_lines');groups=defaultdict(list)
        for l in oldlines:groups[l['journal_entry_id']].append(l)
        keys=idx(headers,'posting_event_key');opening=defaultdict(list)
        for l in h.read(bp/'opening_journal_entry_lines.csv'):opening[l['journal_entry_id']].append(l)
        replacements={};new=[];real=D(0);unreal=D(0)
        def replace(key,pairs,bank=None):
            h.require(key in keys and key not in replacements,'Missing/duplicate event '+key);h.require(sum(a for _,a in pairs)==0,'Unbalanced '+key);replacements[key]=(pairs,bank)
        tx=idx(h.read(bp/'bank_transactions.csv'),'transaction_reference');carry=idx(h.read(kp/'bank_fx_carrying_events.csv'),'bank_transaction_id');proc=idx(h.read(gp/'supplier_invoice_posting_bridge.csv'),'supplier_invoice_id')
        for side in ('customer','supplier'):
            customer=side=='customer';sign=D(1 if customer else -1);control='1200' if customer else '2100';advance='2400' if customer else '1510';vat='2200' if customer else '1400';adjust='4400' if customer else '5300';prefix=side.upper();docs={}
            for typ in ('invoice','payment','credit_note'):
                docs[typ]=idx(h.read((cp if typ=='invoice' else sp)/(side+'_'+typ+'s.csv')),side+'_'+typ+'_id')
            for ident,x in docs['invoice'].items():
                if x['currency_code']=='GBP':continue
                key=prefix+'_INVOICE:'+ident;gross=q(total(x)*D(x['exchange_rate_to_gbp']));tax=q(D(x['tax_amount'])*D(x['exchange_rate_to_gbp']))
                if customer:
                    rev=[byid[l['account_id']]['account_code'] for l in groups[keys[key]['journal_entry_id']] if byid[l['account_id']]['account_code'] not in (control,vat)];h.require(len(rev)==1,'Revenue mapping');pairs=[(control,gross),(rev[0],tax-gross),(vat,-tax)]
                else:
                    p=proc[ident];pairs=[('2500',D(p['grni_gbp'])),(vat,D(p['vat_gbp'])),('5300',D(p['purchase_variance_gbp'])),(control,-D(p['payable_gbp']))]
                replace(key,pairs)
            for ident,x in docs['credit_note'].items():
                if x['currency_code']=='GBP':continue
                gross=q(total(x)*D(x['exchange_rate_to_gbp']));tax=q(D(x['tax_amount'])*D(x['exchange_rate_to_gbp']));replace(prefix+'_CREDIT_NET:'+ident,[(adjust,sign*(gross-tax)),(advance,-sign*(gross-tax))]);replace(prefix+'_CREDIT_VAT:'+ident,[(vat,sign*tax),(advance,-sign*tax)])
            def cash(key,x,other):
                nonlocal real
                t=tx[key];e=carry[t['bank_transaction_id']];spot=D(e['spot_signed_gbp']);gain=D(e['realised_gain_gbp']);bank=bankcodes[t['bank_account_id']];replace(key,[(bank,spot+gain),(advance,other),fxline(spot+gain+other)],t['bank_account_id']);real+=spot+gain+other
            for ident,x in docs['payment'].items():
                if x['currency_code']!='GBP':cash(prefix+'_PAYMENT:'+ident,x,-sign*q(D(x['amount'])*D(x['exchange_rate_to_gbp'])))
            for e in h.read(rp/(side+'_realised_fx.csv')):
                typ=e['source_type'].removeprefix(side+'_');ident=e['source_id'];a=D(e['source_carrying_gbp']);z=D(e['target_carrying_gbp']);gain=D(e['realised_gain_gbp'])
                if typ=='refund':cash(prefix+'_REFUND:'+ident,e,sign*a)
                else:
                    key=prefix+('_PAYMENT_ALLOCATION:' if typ=='payment_allocation' else '_CREDIT_ALLOCATION:')+ident;replace(key,[(advance,sign*a),(control,-sign*z),fxline(gain)]);real+=gain
        for x in h.read(vp/'closing_fx_valuation.csv'):
            typ=x['position_type'];ident=x['position_id'];gain=D(x['net_fx_gain_gbp']);bank=None
            if typ=='bank':gain=D(k['bank_accounts'][ident]['unrealised_gain_gbp']);code=bankcodes[ident];bank=ident
            else:code={'customer_invoice':'1200','supplier_invoice':'2100','customer_credit_note':'2400','customer_payment':'2400','supplier_credit_note':'1510','supplier_payment':'1510'}[typ]
            if gain:new.append((typ,ident,code,gain,bank,x['valuation_date']));unreal+=gain
        h.require(real==D(k['net_realised_bank_gain_gbp'])+sum(D(x['net_realised_gain_gbp']) for x in r['results'].values()),'Realised FX mismatch');h.require(unreal==D(v['net_terminal_fx_gain_gbp'])-D(k['net_realised_bank_gain_gbp']),'Unrealised FX mismatch')
        lines=[];nextid=max(int(l['journal_entry_line_id']) for l in oldlines);periods=table('fiscal_periods');nextj=max(int(x['journal_entry_id']) for x in headers)
        def build(jid,pairs,template,bank):
            nonlocal nextid
            result=[]
            for code,amount in pairs:
                if not amount:continue
                nextid+=1;l=template.copy();l.update(journal_entry_line_id=str(nextid),journal_entry_id=jid,line_number=str(len(result)+1),account_id=accounts[code]['account_id'],currency_code='GBP',exchange_rate_to_gbp='1',debit_amount=str(max(amount,D(0))),credit_amount=str(max(-amount,D(0))),debit_amount_gbp=str(max(amount,D(0))),credit_amount_gbp=str(max(-amount,D(0))),bank_account_id=r'\N',cash_flow_category=r'\N');
                if 'exchange_rate_id' in l:l['exchange_rate_id']=r'\N'
                if bank and code==bankcodes[bank]:l.update(bank_account_id=bank,branch_id=banks[bank]['branch_id'],department_id=r'\N',cash_flow_category='OPERATING')
                result.append(l)
            h.require(len(result)>=2,'Empty journal');return result
        for x in headers:
            jid=x['journal_entry_id'];key=x['posting_event_key'];old=groups[jid]
            if jid in opening:lines.extend(opening[jid])
            elif key in replacements:lines.extend(build(jid,*[replacements[key][0],old[0],replacements[key][1]]))
            else:lines.extend(old)
        for typ,ident,code,gain,bank,day in new:
            nextj+=1;jid=str(nextj);p=[x for x in periods if x['start_date']<=day<=x['end_date'] and x['period_status']=='OPEN'];h.require(len(p)==1,'Period missing');key='FX_REVALUE:'+typ+':'+ident;head={f:r'\N' for f in headers[0]};head.update(journal_entry_id=jid,journal_reference=f'JE-FX-{nextj:09}',fiscal_period_id=p[0]['fiscal_period_id'],entry_date=day,journal_type='SYSTEM',journal_status='DRAFT',functional_currency_code='GBP',posting_event_key=key,description=key,prepared_by_employee_id=headers[0]['prepared_by_employee_id'],is_system_generated='true',source_type='FX_REVALUATION',source_id=ident);headers.append(head);template={f:r'\N' for f in oldlines[0]};template['line_description']=key;ls=build(jid,[(code,gain),fxline(gain)],template,bank)
            for l in ls:l['cash_flow_category']=r'\N'
            lines.extend(ls)
        net=defaultdict(D);bal=defaultdict(D)
        for l in lines:
            amount=D(l['debit_amount_gbp'])-D(l['credit_amount_gbp']);net[l['journal_entry_id']]+=amount;bal[byid[l['account_id']]['account_code']]+=amount
        h.require(set(net)=={x['journal_entry_id'] for x in headers} and all(x==0 for x in net.values()),'Journal balance mismatch')
        for bid,code in bankcodes.items():
            expected=D(b['bank_accounts'][bid]['closing']) if banks[bid]['currency_code']=='GBP' else D(k['bank_accounts'][bid]['closing_gbp']);h.require(bal[code]==expected,'Bank GL mismatch '+bid+': '+str(bal[code])+' != '+str(expected))
        h.require(bal['1300']==D(i['inventory_reconciliation']['closing_gbp']) and -bal['2500']==D(g['reconciliation']['closing_grni_gbp']),'Inventory/GRNI mismatch')
        h.require(all(h.digest(p)==z for p,z in hashes.items()),'Input changed');out=Path(tempfile.mkdtemp(prefix='fx_gl_workspace_',dir=cal));files={}
        for name,rows in [('journal_entries',headers),('journal_entry_lines',lines),('trial_balance',[dict(account_code=code,closing_debit_gbp=str(max(a,D(0))),closing_credit_gbp=str(max(-a,D(0)))) for code,a in sorted(bal.items())])]:
            f=out/(name+'.csv');fields=list(dict.fromkeys(key for row in rows for key in row));
            with f.open('w',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=fields,restval=r'\N');writer.writeheader();writer.writerows(rows)
            files[f.name]=h.digest(f)
        report=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],plan_path=str(out.relative_to(root)),journal_count=len(headers),line_count=len(lines),replaced_journals=len(replacements),revaluation_journals=len(new),realised_fx_gbp=str(real),unrealised_fx_gbp=str(unreal),closing_cash_gbp=str(sum(bal[c] for c in bankcodes.values())),trial_balance_difference_gbp=str(sum(bal.values())),sha256=files,baseline_unchanged=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Draft functional GBP journal reconstruction; terminal valuation only; schema and bank reconciliation compatibility pending. Do not load.')
        h.save(out/'manifest.json',report);h.save(reports/'phase09l4e_development_fx_general_ledger.json',report);print(json.dumps(report,indent=2))
    finally:lock.unlink(missing_ok=True)
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
