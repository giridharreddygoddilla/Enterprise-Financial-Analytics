"""Read-only financial realism diagnostics on the isolated calibrated workspace."""
import argparse, csv, hashlib, json, os
from pathlib import Path
from decimal import Decimal as D
from datetime import date, timedelta
from collections import defaultdict, Counter

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def ratio(a,b,scale=1): return str((a*D(scale)/b).quantize(D('.01'))) if b else None

def main(root):
    reports=root/'reports'; lock=reports/'.generation_development.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    try:
        gate=load(reports/'phase09l2c3_development_financial_regeneration.json'); work=(root/gate['workspace']).resolve(); cal=(root/'data/calibration/development').resolve()
        require(work.parent==cal and work.name.startswith('financial_workspace_'),'Invalid workspace')
        require(gate['validation_pass'] and gate['financial_regeneration_complete'] and gate==load(work/'reports/financial_regeneration_report.json'),'Invalid regeneration evidence')
        base=work/'data/generated/development'; mp=base/'canonical_dataset_manifest.json'; mh=digest(mp); require(mh==gate['manifest_sha256'],'Manifest mismatch'); m=load(mp)
        paths={}; data={}; needed={'inventory_movements','inventory_balances','sales_orders','sales_order_items','purchase_orders','customer_invoices','customer_payments','supplier_invoices','supplier_payments'}
        for t in m['tables']:
            p=(work/t['path']).resolve(); require(p.is_relative_to(base.resolve()) and digest(p)==t['sha256'],'Invalid canonical file '+t['table']); paths[t['table']]=(p,t['sha256'])
            if t['table'] in needed:
                with p.open(encoding='utf-8',newline='') as f:
                    reader=csv.DictReader(f); require(reader.fieldnames==t['columns'],'Header mismatch'); rows=list(reader)
                require(len(rows)==t['rows'],'Row count mismatch'); data[t['table']]=rows
        require(len(paths)==gate['table_count']==53 and sum(t['rows'] for t in m['tables'])==gate['total_rows'],'Coverage mismatch')
        cfg=load(work/'config/development.json'); start=date.fromisoformat(cfg['start_date']); end=date.fromisoformat(cfg['end_date']); days=(end-start).days+1
        # Opening movements are dated at the beginning of the simulation. Daily closing value includes all movements on that date.
        changes=defaultdict(D); opening=D(0); cogs=D(0)
        for r in data['inventory_movements']:
            # movement date field is verified against the actual schema below
            day=date.fromisoformat(r['movement_date'][:10]); value=D(r['total_cost_gbp']); require(start<=day<=end,'Movement outside period'); changes[day]+=value
            if r['movement_type']=='OPENING_BALANCE': opening+=value
            if r['movement_type']=='SALES_ISSUE': cogs-=value
        running=D(0); accumulated=D(0)
        for i in range(days):
            running+=changes[start+timedelta(days=i)]; require(running>=0,'Negative aggregate inventory value'); accumulated+=running
        closing=sum((D(r['inventory_value_gbp']) for r in data['inventory_balances']),D(0)); require(running==closing,'Inventory value mismatch')
        fs=gate['financial_statements_gbp']; revenue=D(fs['net_revenue']); annual=defaultdict(D)
        for r in data['customer_invoices']: annual[r['invoice_date'][:4]]+=D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])
        years=sorted(annual); growth={b:ratio(annual[b]-annual[a],annual[a],100) for a,b in zip(years,years[1:])}
        items=data['sales_order_items']; ordered=sum((D(r['quantity_ordered']) for r in items),D(0)); cancelled=sum((D(r['quantity_cancelled']) for r in items),D(0)); fulfilled=sum((D(r['quantity_fulfilled']) for r in items),D(0))
        metrics=dict(gross_margin_pct=ratio(D(fs['gross_profit']),revenue,100),ebitda_margin_pct=ratio(D(fs['ebitda']),revenue,100),annualised_value_turnover=ratio(cogs*365,accumulated),closing_inventory_days=ratio(closing*days,cogs),fulfilment_excluding_cancelled_pct=ratio(fulfilled,ordered-cancelled,100),five_year_revenue_to_opening_cash_pct=ratio(revenue,D(fs['opening_cash']),100))
        targets={'gross_margin_pct':(30,45),'ebitda_margin_pct':(5,15),'annualised_value_turnover':(4,8),'closing_inventory_days':(45,90),'fulfilment_excluding_cancelled_pct':(90,97)}
        checks={k:metrics[k] is not None and D(lo)<=D(metrics[k])<=D(hi) for k,(lo,hi) in targets.items()}
        currencies={k:dict(Counter(r['currency_code'] for r in data[k])) for k in ('sales_orders','purchase_orders','customer_invoices','supplier_invoices','customer_payments','supplier_payments')}
        result=dict(validation_pass=True,profile='development',workspace=gate['workspace'],manifest_sha256=mh,metrics=metrics,target_checks=checks,annual_invoice_net_before_credits_gbp={k:str(annual[k]) for k in years},annual_invoice_growth_pct=growth,currency_counts=currencies,opening_inventory_gbp=str(opening),closing_inventory_gbp=str(closing),average_daily_inventory_gbp=ratio(accumulated,D(days)),inventory_issue_cost_gbp=str(cogs),financial_statements_gbp=fs,capital_review_required=revenue<D(fs['opening_cash']),calibration_applied=False,database_loaded=False,realism_certified=False,scope='Read-only GBP diagnostics; daily closing inventory valuation; annual invoice revenue before credits; rounded KPI gates; no capital or FX changes.')
        require(digest(mp)==mh and all(digest(p)==h for p,h in paths.values()),'Workspace changed')
        out=reports/'phase09l3_development_financial_realism.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); os.replace(tmp,out); print(json.dumps(result,indent=2))
    finally: lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); p.parse_args(); main(Path(__file__).resolve().parents[2])
