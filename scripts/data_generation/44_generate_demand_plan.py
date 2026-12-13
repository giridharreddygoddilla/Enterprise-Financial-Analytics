"""Read-only baseline demand planning prototype; no generator replacement."""
import argparse,csv,hashlib,json,os,random,tempfile,math
from pathlib import Path
from datetime import date,timedelta
from collections import Counter,defaultdict

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def require(ok,msg):
    if not ok:raise ValueError(msg)
def plan(cfg,products,customers,warehouses):
    r=random.Random(cfg['seed']+4401); a=cfg['assumptions']; n=cfg['targets']['sales_orders']; count=cfg['targets']['sales_order_items']; start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);days=[start+timedelta(days=i) for i in range((end-start).days+1)]
    require(0<n<=count and products and customers and warehouses,'Invalid demand inputs')
    products=sorted(products,key=lambda x:int(x['product_id']));r.shuffle(products); weights=[1/(i+1)**0.7 for i in range(len(products))]; pools=defaultdict(list); wh=defaultdict(list)
    for c in customers:pools[c['customer_type']].append(c)
    for w in warehouses:wh[w['branch_id']].append(w['warehouse_id'])
    dates=sorted(r.choices(days,weights=[a['monthly_seasonality_weights'][d.month-1]*(1+a['annual_order_growth'])**(d.year-start.year) for d in days],k=n)); rows=[]; demand=Counter()
    for i,d in enumerate(dates,1):
        typ='WHOLESALE' if r.random()<a['wholesale_order_share'] else 'RETAIL'; c=r.choice(pools[typ] or customers);typ=c['customer_type'];wid=r.choice(wh[c['home_branch_id']]);cancel=r.random()<0.05
        for j,p in enumerate(r.choices(products,weights=weights,k=count//n+(i<=count%n)),1):
            q=r.randint(5,20) if typ=='WHOLESALE' else r.randint(1,4);pid=p['product_id'];rows.append(dict(order_id=i,line_number=j,order_date=d.isoformat(),customer_id=c['customer_id'],branch_id=c['home_branch_id'],warehouse_id=wid,product_id=pid,order_type=typ,ordered_units=q,cancelled_units=q if cancel else 0));demand[pid,wid]+=0 if cancel else q
    positions=[]
    for (pid,wid),q in sorted(demand.items()):
        if not q:continue
        daily=q/len(days); safety=math.ceil(daily*10); opening=math.ceil(daily*35);lead=14;rop=math.ceil(daily*lead)+safety;target=max(rop,math.ceil(daily*45)+safety)
        positions.append(dict(product_id=pid,warehouse_id=wid,forecast_units=q,average_daily_units=round(daily,8),opening_units=opening,safety_units=safety,lead_days=lead,reorder_point=rop,target_units=target))
    require(len(rows)==count and len({x['order_id'] for x in rows})==n,'Demand count mismatch');require(sum(x['forecast_units'] for x in positions)==sum(x['ordered_units']-x['cancelled_units'] for x in rows),'Demand reconciliation failed')
    return rows,positions

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        base=root/'data/generated/development'; mp=base/'canonical_dataset_manifest.json';mh=digest(mp);m=load(mp); prior=load(reports/'phase09l1_development_business_calibration.json');proposal=root/'config/business_calibration_proposal.json';cfgpath=root/'config/development.json';cfg=load(cfgpath)
        require(prior['validation_pass'] and prior['baseline_preserved'] and prior['manifest_sha256']==mh and load(proposal)['baseline_manifest_sha256']==mh,'Stale baseline');require(m['profile']=='development' and m['validation_pass'],'Invalid manifest')
        inputs={mp:digest(mp),proposal:digest(proposal),cfgpath:digest(cfgpath)}; masters={}
        for t in m['tables']:
            p=root/t['path'];h=digest(p);require(h==t['sha256'],'CSV mismatch: '+t['table']);inputs[p]=h
            if t['table'] in ('products','customers','warehouses'):
                with p.open(encoding='utf-8',newline='') as f:masters[t['table']]=list(csv.DictReader(f))
        rows,positions=plan(cfg,masters['products'],masters['customers'],masters['warehouses']);require((rows,positions)==plan(cfg,masters['products'],masters['customers'],masters['warehouses']),'Non-deterministic plan')
        out=root/'data/calibration/development/demand_plan';out.parent.mkdir(parents=True,exist_ok=True);require(not out.exists(),'Demand plan exists; preserve or rename before rerun')
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            stage=Path(tmp)/'demand_plan';stage.mkdir();hashes={}
            for name,data in [('demand_lines',rows),('inventory_policy',positions)]:
                p=stage/(name+'.csv');require(bool(data),'Empty plan')
                with p.open('w',encoding='utf-8',newline='') as f:w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
                hashes[p.name]=digest(p)
            require(all(digest(p)==h for p,h in inputs.items()),'Input changed during planning')
            report=dict(validation_pass=True,profile='development',manifest_sha256=mh,orders=cfg['targets']['sales_orders'],demand_lines=len(rows),ordered_units=sum(x['ordered_units'] for x in rows),cancelled_units=sum(x['cancelled_units'] for x in rows),forecast_units=sum(x['forecast_units'] for x in positions),inventory_positions=len(positions),planned_opening_units=sum(x['opening_units'] for x in positions),sha256=hashes,active_inputs_unchanged=True,calibration_applied=False,database_loaded=False,scope='Forecast prototype; no purchase receipts, stock simulation or financial regeneration')
            (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
        (reports/'phase09l2a_development_demand_plan.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
