"""Read-only development diagnostics; warnings are not accounting failures."""
import argparse, csv, json, hashlib, os
from pathlib import Path
from collections import Counter, defaultdict
from decimal import Decimal as D
from datetime import date

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def require(ok,msg):
    if not ok: raise ValueError(msg)
def ratio(a,b,scale=1): return str((D(a)*scale/D(b)).quantize(D('.01'))) if b else None
def total(rows,k): return sum((D(r[k]) for r in rows),D(0))
def net(r): return D(r['subtotal_amount'])-D(r['discount_amount'])+D(r['shipping_amount'])
def main(root,profile):
    reports=root/'reports'; lock=reports/f'.generation_{profile}.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.close(fd)
    out=reports/f'phase09k4_{profile}_business_realism.json'
    try:
        out.unlink(missing_ok=True)
        base=root/'data/generated'/profile; mp=base/'canonical_dataset_manifest.json'; mh=digest(mp); m=read(mp); v=read(reports/f'phase09j5_{profile}_integrated_validation.json'); cfg=read(root/'config'/f'{profile}.json')
        require(m['profile']==v['profile']==profile and m['validation_pass'] and v['validation_pass'] and v['manifest_sha256']==mh,'Stale integrated validation')
        require(digest(root/'data/data_dictionary/schema_contract.json')==m['schema_sha256'],'Schema changed')
        paths={}; data={}
        for t in m['tables']:
            p=root/t['path']; require(p.resolve().is_relative_to(base.resolve()),'Invalid canonical path'); require(digest(p)==t['sha256'],'Checksum mismatch '+t['table']); paths[t['table']]=p
            with p.open(encoding='utf-8',newline='') as f:
                reader=csv.DictReader(f); require(reader.fieldnames==t['columns'],'Header mismatch'); rows=list(reader)
            require(len(rows)==t['rows'],'Row count mismatch'); data[t['table']]=rows
        require(len(data)==m['table_count'] and sum(map(len,data.values()))==m['total_rows'],'Coverage mismatch')
        s=v['financial_statements_gbp']; revenue=D(s['net_revenue']); end=date.fromisoformat(cfg['end_date']); start=date.fromisoformat(cfg['start_date']); days=(end-start).days+1
        orders=data['sales_orders']; items=data['sales_order_items']; invoices=data['customer_invoices']; moves=data['inventory_movements']; stock=data['inventory_balances']; purchases=data['purchase_order_items']
        monthly=defaultdict(lambda:D(0)); annual=defaultdict(lambda:D(0)); branch=defaultdict(lambda:D(0)); customer=defaultdict(lambda:D(0)); product=defaultdict(lambda:D(0))
        for r in invoices:
            n=net(r); monthly[r['invoice_date'][:7]]+=n; annual[r['invoice_date'][:4]]+=n; branch[r['branch_id']]+=n; customer[r['customer_id']]+=n
        for r in data['customer_invoice_items']: product[r['product_id']]+=D(r['quantity'])
        # Credit notes are separate from gross invoice revenue; no product revenue inferred.
        opening=sum((D(r['total_cost_gbp']) for r in moves if r['movement_type']=='OPENING_BALANCE'),D(0)); receipts=sum((D(r['quantity_change']) for r in moves if r['movement_type']=='PURCHASE_RECEIPT'),D(0)); sold=-sum((D(r['quantity_change']) for r in moves if r['movement_type']=='SALES_ISSUE'),D(0)); cogs=-sum((D(r['total_cost_gbp']) for r in moves if r['movement_type']=='SALES_ISSUE'),D(0)); closing=total(stock,'inventory_value_gbp'); avg=(opening+closing)/2
        sold_keys={(r['product_id'],r['warehouse_id']) for r in moves if r['movement_type']=='SALES_ISSUE'}; unsold=[r for r in stock if (r['product_id'],r['warehouse_id']) not in sold_keys and D(r['quantity_on_hand'])>0]
        ordered=total(items,'quantity_ordered'); fulfilled=total(items,'quantity_fulfilled'); cancelled=total(items,'quantity_cancelled')
        result=dict(validation_pass=True,profile=profile,manifest_sha256=mh,table_count=len(data),total_rows=m['total_rows'],period_days=days,financial_statements_gbp=s, sales=dict(order_count=len(orders),status_counts=dict(Counter(r['order_status'] for r in orders)),channel_counts=dict(Counter(r['sales_channel'] for r in orders)),ordered_units=str(ordered),fulfilled_units=str(fulfilled),fulfilment_pct=ratio(fulfilled,ordered,100),cancelled_units=str(cancelled),invoice_net_revenue_before_credits_gbp=str(sum(annual.values())),average_invoice_net_gbp=ratio(sum(annual.values()),len(invoices)),annual_invoice_net_gbp={k:str(x) for k,x in sorted(annual.items())},monthly_invoice_net_gbp={k:str(x) for k,x in sorted(monthly.items())},branch_invoice_net_gbp={k:str(x) for k,x in sorted(branch.items())}),inventory=dict(opening_value_gbp=str(opening),closing_value_gbp=str(closing),received_units=str(receipts),sold_units=str(sold),closing_units=str(total(stock,'quantity_on_hand')),receipt_to_sales_units=ratio(receipts,sold),inventory_growth_pct=ratio(closing-opening,opening,100),annualised_turnover_endpoint_average=ratio(cogs*D(365)/days,avg),closing_stock_days_at_historical_cogs=ratio(closing*days,cogs),unsold_stock_positions=len(unsold),unsold_stock_value_gbp=str(total(unsold,'inventory_value_gbp'))),customers=dict(master_count=len(data['customers']),invoiced_customers=len(customer),repeat_order_customers=sum(n>1 for n in Counter(r['customer_id'] for r in orders).values()),top_10_invoice_revenue_share_pct=ratio(sum(sorted(customer.values(),reverse=True)[:10]),sum(customer.values()),100)),products=dict(master_count=len(data['products']),invoiced_products=len(product),top_10_invoiced_unit_share_pct=ratio(sum(sorted(product.values(),reverse=True)[:10]),sum(product.values()),100)),procurement=dict(order_count=len(data['purchase_orders']),ordered_units=str(total(purchases,'quantity_ordered')),received_units=str(total(purchases,'quantity_received')),status_counts=dict(Counter(r['purchase_status'] for r in data['purchase_orders']))))
        for side in ('customer','supplier'):
            docs=data[side+'_invoices']; key=side+'_invoice_id'; residual={r[key]:net(r)+D(r['tax_amount']) for r in docs}
            for kind in ('payment','credit_note'):
                for r in data[f'{side}_{kind}_allocations']:
                    require(r['allocation_type']=='APPLICATION','Unsupported reversal'); residual[r[key]]-=D(r['allocated_amount'])
            require(all(x>=0 for x in residual.values()),'Negative residual'); buckets=defaultdict(lambda:D(0)); overdue=0
            for r in docs:
                amount=residual[r[key]]; age=(end-date.fromisoformat(r['due_date'])).days
                if amount>0:
                    bucket='not_due' if age<=0 else '1_30' if age<=30 else '31_60' if age<=60 else '61_90' if age<=90 else '91_plus'; buckets[bucket]+=amount; overdue+=int(age>0)
            result[side+'_credit']=dict(invoice_count=len(docs),open_invoices=sum(x>0 for x in residual.values()),overdue_invoices=overdue,outstanding_gbp=str(sum(residual.values())),ageing_gbp={k:str(x) for k,x in sorted(buckets.items())},payment_count=len(data[side+'_payments']))
        currency={t:dict(Counter(r['currency_code'] for r in data[t])) for t in ('sales_orders','purchase_orders','customer_invoices','supplier_invoices','customer_payments','supplier_payments','bank_transactions')}; result['currency_counts']=currency
        result['profitability']=dict(gross_margin_pct=ratio(D(s['gross_profit']),revenue,100),ebitda_margin_pct=ratio(D(s['ebitda']),revenue,100),pretax_margin_pct=ratio(D(s['profit_before_tax']),revenue,100),five_year_revenue_to_opening_cash_pct=ratio(revenue,D(s['opening_cash']),100))
        result['coverage']=dict(expenses=len(data['expenses']),assets=len(data['fixed_assets']),loans=len(data['loans']),budget_versions=len(data['budget_versions']),budget_rows=len(data['budgets']),bank_transactions=len(data['bank_transactions']))
        warnings=[]
        if sold and receipts/sold>2: warnings.append('Receipts exceed twice sales units; calibrate procurement to demand.')
        if cogs and closing*days/cogs>365: warnings.append('Closing stock exceeds one year of historical COGS; investigate overstock.')
        if revenue<D(s['opening_cash']): warnings.append('Cumulative revenue below opening cash; review scale calibration.')
        if all(set(x)<= {'GBP'} for x in currency.values()): warnings.append('No non-GBP operational transactions in inspected tables.')
        result.update(warnings=warnings,realism_certified=False,database_loaded=False,semantic_mapping_complete=False,scope='Descriptive development diagnostics; GBP-only invoice and allocation calculations; draft snapshots; heuristic warnings not industry benchmarks; turnover uses opening/closing average; no budget accuracy or retention cohort validation.')
        require(digest(mp)==mh and all(digest(paths[t['table']])==t['sha256'] for t in m['tables']),'Dataset changed during analysis')
        tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out); print(json.dumps(result,indent=2))
    finally: lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development'],default='development'); main(Path(__file__).resolve().parents[2],p.parse_args().profile)
