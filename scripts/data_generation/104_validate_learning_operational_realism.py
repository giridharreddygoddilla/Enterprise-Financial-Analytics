"""Independent chronological inventory replay and operational KPI gate."""
import argparse,csv,json,hashlib
from pathlib import Path
from collections import defaultdict,Counter
from datetime import date,datetime,timedelta
from decimal import Decimal as D, ROUND_HALF_UP

def require(ok,msg):
    if not ok: raise ValueError(msg)
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def rnd(v,n=2):return v.quantize(D(10)**-n,rounding=ROUND_HALF_UP)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--profile',choices=['learning'],default='learning');a=p.parse_args();root=a.root.resolve();reports=root/'reports';prior=reports/'phase09l6k_learning_operational_integration.json';g=load(prior);opt=reports/'phase09l6j_learning_replenishment_optimisation.json';o=load(opt)
    require(g['validation_pass'] and g['operational_integration_complete'] and g['profile']=='learning' and g['optimisation_sha256']==sha(opt) and g['selected_scenario']==o['selected_scenario'] and o['calibration_pass'],'Invalid evidence')
    w=(root/g['workspace']).resolve();require(w.parent==(root/'data/calibration/learning').resolve() and w.name.startswith('operational_learning_'),'Unsafe workspace');base=w/'data/generated/learning';cfg=load(w/'config/learning.json');start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);days=(end-start).days+1
    data={};deps={};fingerprints={prior:sha(prior),opt:sha(opt)};counts={}
    for folder in ['reference','organisation','commercial','accounting_foundation','opening_balances','procurement','sales','inventory']:
        f=base/folder/'manifest.json';m=load(f);require(m['validation_pass'] and m['profile']=='learning','Invalid manifest');require('upstream_manifest_sha256' not in m or m['upstream_manifest_sha256']==deps,'Dependency mismatch');deps[folder]=sha(f);fingerprints[f]=deps[folder]
        for name,h in m['sha256'].items():
            f=base/folder/(name+'.csv');require(sha(f)==h,'CSV checksum mismatch '+name);fingerprints[f]=h;rows=read(f);require(len(rows)==m['rows'][name],'Row count mismatch '+name);counts[name]=len(rows)
            if name in ['inventory_movements','inventory_balances','sales_orders','sales_order_items','purchase_order_items']:data[name]=rows
    require(load(base/'inventory/manifest.json')['inventory_reconciliation']==g['inventory_reconciliation'],'Inventory evidence mismatch')
    stock={};changes=defaultdict(D);totals=Counter();units=Counter();seen=set();sales=Counter();purchases=Counter();annual=defaultdict(D)
    moves=sorted(data['inventory_movements'],key=lambda r:(datetime.fromisoformat(r['movement_date']),int(r['inventory_movement_id'])))
    for r in moves:
        ident=r['inventory_movement_id'];require(ident not in seen,'Duplicate movement');seen.add(ident);k=(r['product_id'],r['warehouse_id']);day=datetime.fromisoformat(r['movement_date']).date();require(start<=day<=end,'Movement outside horizon');q,v=stock.get(k,(D(0),D(0)));delta=D(r['quantity_change']);value=D(r['total_cost_gbp']);kind=r['movement_type'];require(D(r['quantity_before'])==q and D(r['average_cost_before_gbp'])==(rnd(v/q,4) if q else 0),'Before-state mismatch '+ident)
        if kind=='OPENING_BALANCE':require(k not in stock and delta>0 and value>=0,'Invalid opening')
        elif kind=='PURCHASE_RECEIPT':require(delta>0 and value>=0,'Invalid receipt');purchases[r['purchase_order_item_id']]+=delta
        elif kind=='SALES_ISSUE':
            require(delta<0 and -delta<=q and value==-(v if -delta==q else rnd(v*(-delta)/q)),'WAC issue mismatch '+ident);sales[r['sales_order_item_id']]-=delta;annual[str(day.year)]-=value
        else:raise ValueError('Unexpected movement '+kind)
        q+=delta;v+=value;require(q>=0 and v>=0 and (q!=0 or v==0),'Negative or residual stock');require(D(r['average_cost_after_gbp'])==(rnd(v/q,4) if q else 0),'After-state mismatch '+ident);stock[k]=(q,v);changes[day]+=value;totals[kind]+=value;units[kind]+=delta
    balances={(r['product_id'],r['warehouse_id']):(D(r['quantity_on_hand']),D(r['inventory_value_gbp'])) for r in data['inventory_balances']};require(len(balances)==len(data['inventory_balances']) and balances==stock,'Closing snapshot mismatch')
    for name,key,field,actual in [('sales_order_items','sales_order_item_id','quantity_fulfilled',sales),('purchase_order_items','purchase_order_item_id','quantity_received',purchases)]:
        expected={r[key]:D(r[field]) for r in data[name]};require(len(expected)==len(data[name]) and set(actual)<=set(expected) and all(actual[k]==v for k,v in expected.items()),'Line quantity mismatch '+name)
    ordered=sum(D(r['quantity_ordered']) for r in data['sales_order_items']);cancelled=sum(D(r['quantity_cancelled']) for r in data['sales_order_items']);fulfilled=sum(sales.values());running=D(0);accumulated=D(0)
    for i in range(days):
        running+=changes[start+timedelta(days=i)];require(running>=0,'Negative daily inventory');accumulated+=running
    cogs=-totals['SALES_ISSUE'];require(accumulated>0 and cogs>0 and ordered>cancelled,'Invalid KPI denominator');require(running==sum(v for q,v in stock.values()),'Daily closing mismatch')
    metrics={'fulfilment_pct':fulfilled*100/(ordered-cancelled),'inventory_turnover':cogs*365/accumulated,'inventory_days':accumulated/cogs,'closing_inventory_days':running*days/cogs};limits={'fulfilment_pct':(90,97),'inventory_turnover':(4,8),'inventory_days':(45,90)};checks={k:lo<=metrics[k]<=hi for k,(lo,hi) in limits.items()};passed=all(checks.values());require(all(sha(f)==h for f,h in fingerprints.items()),'Input changed')
    result=dict(validation_pass=True,profile='learning',workspace=g['workspace'],operational_report_sha256=sha(prior),table_count=len(counts),total_rows=sum(counts.values()),movement_count=len(moves),positions_checked=len(stock),negative_stock_positions=0,metrics={k:str(rnd(v,4)) for k,v in metrics.items()},target_checks=checks,annual_cogs_gbp={k:str(v) for k,v in sorted(annual.items())},average_daily_inventory_gbp=str(rnd(accumulated/days)),wac_business_metrics_certified=passed,capital_calibrated=False,learning_generation_ready=False,database_loaded=False,scope='Independent CSV WAC replay and unrounded KPI gates; daily closing average inventory, 365-day annualisation. No SQL or funding calibration.')
    dest=reports/'phase09l6l_learning_operational_realism.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
