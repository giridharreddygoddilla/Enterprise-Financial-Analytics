"""Independent draft GL financial statement and cash bridge validation."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def signed(l):return D(l['debit_amount_gbp'])-D(l['credit_amount_gbp'])
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(w.parent==cal and cap['validation_pass'] and h.digest(m)==cap['manifest_sha256'],'Capital gate');hashes={m:h.digest(m)}
        for t in h.load(m)['tables']:
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch '+stage)
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        s,sp=gate('4d5_development_fx_subledger_integration');b,bp=gate('4d6_development_fx_bank_integration');i,ip=gate('4d7_development_fx_inventory_integration');p,pp=gate('4d8_development_fx_procurement_reconciliation');g,gp=gate('4e_development_fx_general_ledger');r,rp=gate('4f_development_fx_bank_reconciliation');h.require(r['gl_workspace']==g['plan_path'] and r['bank_workspace']==b['plan_path'] and b['subledger_workspace']==s['plan_path'],'Dependency mismatch')
        accounts={a['account_id']:a for a in h.read(sp/'accounts.csv')};heads={a['journal_entry_id']:a for a in h.read(gp/'journal_entries.csv')};banks={a['bank_account_id']:a for a in h.read(sp/'bank_accounts.csv')};lines=h.read(rp/'journal_entry_lines.csv');old={l['journal_entry_line_id']:l for l in h.read(gp/'journal_entry_lines.csv')};bal=defaultdict(D);journal=defaultdict(D);turn=defaultdict(lambda:[D(0),D(0)]);cash=defaultdict(D);flows=defaultdict(D);seen=set();opening=D(0);valuation=D(0)
        for l in lines:
            lid=l['journal_entry_line_id'];h.require(lid not in seen and lid in old,'Line identity mismatch');seen.add(lid);o=old[lid];h.require(all(l[k]==o[k] for k in ('journal_entry_id','account_id','debit_amount_gbp','credit_amount_gbp')),'Functional line changed');j=heads[l['journal_entry_id']];a=accounts[l['account_id']];code=a['account_code'];v=signed(l);bal[code]+=v;journal[l['journal_entry_id']]+=v;turn[code][0]+=D(l['debit_amount_gbp']);turn[code][1]+=D(l['credit_amount_gbp']);bid=l.get('bank_account_id')
            if bid in banks:
                cash[bid]+=v;key=j['posting_event_key']
                if key.startswith('OPENING:'):opening+=v
                elif key.startswith('FX_REVALUE:'):valuation+=v
                else:flows[l['cash_flow_category']]+=v
        h.require(seen==set(old) and set(journal)==set(heads) and all(v==0 for v in journal.values()),'Journal balance or coverage');h.require(len(heads)==g['journal_count'] and len(lines)==g['line_count'],'Counts changed')
        tb={x['account_code']:D(x['closing_debit_gbp'])-D(x['closing_credit_gbp']) for x in h.read(gp/'trial_balance.csv')};h.require(dict(bal)==tb,'Trial balance mismatch')
        for bid,v in cash.items():h.require(v==D(r['bank_accounts'][bid]['closing_gbp']),'Bank closing mismatch')
        z=lambda c:bal.get(c,D(0));revenue=-sum(z(c) for c in ('4100','4200','4400'));gross=revenue-z('5100')-z('5300');ebitda=gross-sum(z(str(c)) for c in range(6100,6700,100));ebit=ebitda-z('6800');fx=-z('7300')-z('7400');pbt=ebit-z('7200')+fx
        types=defaultdict(D)
        for a in accounts.values():types[a['account_type']]+=z(a['account_code'])
        assets=types['ASSET'];liabilities=-types['LIABILITY'];equity=-types['EQUITY']+pbt;closing=sum(cash.values());h.require(pbt==-types['REVENUE']-types['EXPENSE'],'Unclassified P&L account');h.require(assets==liabilities+equity,'Balance sheet mismatch');h.require(fx==D(g['realised_fx_gbp'])+D(g['unrealised_fx_gbp']),'FX mismatch');h.require(z('1300')==D(i['inventory_reconciliation']['closing_gbp']) and -z('2500')==D(p['reconciliation']['closing_grni_gbp']),'Inventory/GRNI mismatch');h.require(closing==D(g['closing_cash_gbp']) and opening+sum(flows.values())+valuation==closing,'Cash bridge mismatch');h.require(all(h.digest(f)==v for f,v in hashes.items()),'Input changed')
        metrics=dict(net_revenue=revenue,gross_profit=gross,ebitda=ebitda,ebit=ebit,net_fx_gain=fx,profit_before_tax=pbt,assets=assets,liabilities=liabilities,equity=equity,balance_sheet_difference=assets-liabilities-equity,opening_cash=opening,closing_cash=closing,terminal_bank_valuation=valuation,cash_bridge_difference=opening+sum(flows.values())+valuation-closing,trial_balance_difference=sum(bal.values()))
        out=Path(tempfile.mkdtemp(prefix='fx_financial_workspace_',dir=cal));f=out/'financial_statements.csv'
        with f.open('w',newline='',encoding='utf-8') as stream:
            writer=csv.writer(stream);writer.writerow(['metric','amount_gbp']);writer.writerows(metrics.items())
        report=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],plan_path=str(out.relative_to(root)),reconciliation_workspace=r['plan_path'],financial_statements_gbp={k:str(v) for k,v in metrics.items()},carrying_cash_movements_by_category_gbp={k:str(v) for k,v in flows.items()},sha256={f.name:h.digest(f)},baseline_unchanged=True,database_loaded=False,load_ready=False,fx_integration_complete=False,scope='Draft GL statement arithmetic and carrying-value cash bridge; not IAS 7 spot cash flow statement, independent full subledger reconciliation or database semantic certification.')
        h.save(out/'manifest.json',report);h.save(reports/'phase09l4g_development_fx_financial_statements.json',report);print(json.dumps(report,indent=2))
    finally:lock.unlink(missing_ok=True)
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
