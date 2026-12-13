"""Isolated demand replay and replenishment policy experiment; no canonical writes."""
import argparse,csv,json,hashlib,random,math,sys,importlib.util
from pathlib import Path
from collections import defaultdict,Counter
from datetime import date,timedelta
from decimal import Decimal as D

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def require(ok,msg):
    if not ok:raise ValueError(msg)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--profile',choices=['learning'],default='learning');a=p.parse_args();root=a.root.resolve();reports=root/'reports';prior=reports/'phase09l6h_learning_opening_runtime.json';g=load(prior);mfile=reports/'phase09l6g_learning_master_runtime.json';m=load(mfile)
    w=(root/g['workspace']).resolve();require(w.parent==(root/'data/calibration/learning').resolve() and w.name.startswith('opening_test_'),'Unsafe workspace');require(g['validation_pass'] and g['profile']=='learning' and g['master_report_sha256']==sha(mfile),'Invalid evidence');base=w/'data/generated/learning';cfgfile=w/'config/learning.json';require(sha(cfgfile)==m['configuration_sha256'],'Config changed');cfg=load(cfgfile);require(cfg['targets']['sales_orders']==25000,'Unexpected sales target')
    data={}; fingerprints={cfgfile:sha(cfgfile)}
    for stage,folder in [(8,'reference'),(9,'organisation'),(10,'commercial'),(11,'accounting_foundation'),(12,'opening_balances')]:
        f=base/folder/'manifest.json';h=g['opening_manifest_sha256'] if stage==12 else m['manifest_sha256'][str(stage)];require(sha(f)==h,'Manifest changed');fingerprints[f]=h;manifest=load(f)
        for name,h in manifest['sha256'].items():
            f=base/folder/(name+'.csv');require(sha(f)==h,'CSV changed: '+name);fingerprints[f]=h;data[name]=read(f)
    # Reuse actual sales generator to preserve its random draw sequence. Zero receipts
    # affect fulfilment only, not the requested quantities or customer/product choices.
    scripts=w/'scripts/data_generation'; candidates=list(scripts.glob('14_*.py'));require(len(candidates)==1,'Ambiguous stage 14');sys.path.insert(0,str(scripts));spec=importlib.util.spec_from_file_location('learning_sales',candidates[0]);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    cfg['targets']['sales_order_items']=75000
    headers,lines,_=mod.build(cfg,data,[]);require(len(headers)==25000 and len(lines)==75000,'Demand count mismatch');dates={str(x['sales_order_id']):date.fromisoformat(x['order_date'][:10]) for x in headers};start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);days=(end-start).days+1
    demand=defaultdict(Counter);cost={str(x['product_id']):D(x['standard_unit_cost']) for x in data['products']};positions={(str(x['product_id']),str(x['warehouse_id'])) for x in data['inventory_balances']}
    for x in lines:
        key=(str(x['product_id']),str(x['warehouse_id']));require(key in positions,'Unknown position');q=int(x['quantity_ordered'])-int(x['quantity_cancelled']);demand[key][(dates[str(x['sales_order_id'])]-start).days]+=q
    total=sum(sum(v.values()) for v in demand.values());require(total>0,'No demand');results=[]
    previous=reports/'phase09l6i_learning_demand_simulation.json';old=load(previous)
    require(old['validation_pass'] and not old['calibration_pass'] and old['opening_report_sha256']==sha(prior) and old['noncancelled_demand_units']==total,'Previous simulation evidence mismatch')
    # Empirical lead-time demand quantiles, including zero-demand days.
    thresholds={}
    for lead in (7,14,21):
        for key in sorted(positions):
            series=demand[key];window=sum(series[d] for d in range(lead));samples=[window]
            for d in range(lead,days):
                window+=series[d]-series[d-lead];samples.append(window)
            samples.sort()
            thresholds[lead,key]={q:samples[math.ceil(q*len(samples))-1] for q in (.80,.90,.95)}
    for lead in (7,14,21):
        for cover in (15,30,45,60):
            for quantile in (.80,.90,.95):
                sold=0;stock_value_days=D(0);cogs=D(0);opening=D(0);receipts=0;orders=0;closing=0
                for key in sorted(positions):
                    series=demand[key];rate=sum(series.values())/days
                    reorder=thresholds[lead,key][quantile];target=reorder+math.ceil(rate*cover)
                    stock=target;unit=cost[key[0]];opening+=stock*unit;pending={};on_order=0;held_days=0;issued=0
                    for day in range(days):
                        received=pending.pop(day,0);stock+=received;on_order-=received
                        q=min(stock,series[day]);stock-=q;issued+=q;held_days+=stock
                        position=stock+on_order
                        if position<=reorder and target>position and day+lead<days:
                            qty=target-position;pending[day+lead]=qty;on_order+=qty;receipts+=qty;orders+=1
                    require(stock>=0 and on_order==0,'Invalid closing stock or pipeline');closing+=stock;sold+=issued;cogs+=issued*unit;stock_value_days+=held_days*unit
                avg=stock_value_days/days;annual=cogs*D('365.25')/days;turn=float(annual/avg) if avg else 0;ful=100*sold/total;invdays=365.25/turn if turn else None
                results.append(dict(lead_days=lead,coverage_days=cover,lead_demand_quantile=quantile,fulfilment_pct=round(ful,4),inventory_turnover=round(turn,4),inventory_days=round(invdays,4) if invdays else None,opening_inventory_gbp=str(opening),purchase_receipt_units=receipts,purchase_events=orders,closing_units=closing,passes=90<=ful<=97 and 4<=turn<=8 and invdays is not None and 45<=invdays<=90))
        print('Completed lead time:',lead,flush=True)
    require(all(sha(f)==h for f,h in fingerprints.items()),'Input changed');passed=[x for x in results if x['passes']];selected=min(passed,key=lambda x:abs(x['fulfilment_pct']-94)) if passed else None
    result=dict(previous_simulation_sha256=sha(previous),validation_pass=True,profile='learning',opening_report_sha256=sha(prior),workspace=g['workspace'],sales_orders=len(headers),sales_order_items=len(lines),noncancelled_demand_units=total,inventory_positions=len(positions),scenarios=results,passing_scenarios=len(passed),selected_scenario=selected,calibration_pass=bool(passed),learning_generation_ready=False,database_loaded=False,scope='Demand replay with full-horizon empirical lead-time quantiles and standard-cost valuation; in-sample policy calibration, not a forward-looking forecast. Planning experiment only; not chronological WAC, no canonical CSV writes or SQL. No passing scenario is a calibration blocker, not an execution failure.')
    dest=reports/'phase09l6j_learning_replenishment_optimisation.json';tmp=dest.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2),encoding='utf-8');tmp.replace(dest);print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
