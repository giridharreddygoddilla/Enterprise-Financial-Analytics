"""Chronological forecast simulation, isolated from canonical financial data."""
import argparse,csv,json,hashlib,os,tempfile
from pathlib import Path
from datetime import date,timedelta
from collections import defaultdict,Counter

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def read(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def simulate(lines,policies,start,end):
    key=lambda r:(r['product_id'],r['warehouse_id'])
    policy={key(r):r for r in policies};require(len(policy)==len(policies),'Duplicate policy')
    demand=defaultdict(list);forecast=Counter();seen=set()
    for r in lines:
        d=date.fromisoformat(r['order_date']);q=int(r['ordered_units']);c=int(r['cancelled_units']); ident=(r['order_id'],r['line_number']);require(ident not in seen and start<=d<=end and 0<=c<=q,'Invalid demand');seen.add(ident)
        if q>c:require(key(r) in policy,'Missing policy');forecast[key(r)]+=q-c;demand[d].append(r)
    stock={k:int(r['opening_units']) for k,r in policy.items()};opening=stock.copy();pending=Counter();receipts=defaultdict(list);orders=[];fills=[];received=Counter();sold=Counter();lost=Counter();stockdays=0
    for k,r in policy.items():require(forecast[k]==int(r['forecast_units']) and stock[k]>=0 and 0<=int(r['reorder_point'])<=int(r['target_units']) and int(r['lead_days'])>0,'Invalid policy')
    d=start
    while d<=end:
        for k,q in receipts.pop(d,[]):stock[k]+=q;pending[k]-=q;received[k]+=q
        for r in demand[d]:
            k=key(r);q=int(r['ordered_units'])-int(r['cancelled_units']);f=min(q,stock[k]);stock[k]-=f;sold[k]+=f;lost[k]+=q-f;fills.append(dict(order_id=r['order_id'],line_number=r['line_number'],order_date=d.isoformat(),product_id=k[0],warehouse_id=k[1],demand_units=q,fulfilled_units=f,unfulfilled_units=q-f))
        for k,r in sorted(policy.items()):
            ip=stock[k]+pending[k];arrival=d+timedelta(days=int(r['lead_days']));q=max(0,int(r['target_units'])-ip)
            if ip<=int(r['reorder_point']) and q and arrival<=end:
                pending[k]+=q;receipts[arrival].append((k,q));orders.append(dict(plan_id=len(orders)+1,product_id=k[0],warehouse_id=k[1],order_date=d.isoformat(),receipt_date=arrival.isoformat(),units=q))
            require(stock[k]>=0 and pending[k]>=0,'Negative stock or pipeline')
        stockdays+=sum(stock.values());d+=timedelta(days=1)
    positions=[]
    for k in sorted(policy):
        require(opening[k]+received[k]-sold[k]==stock[k] and sold[k]+lost[k]==forecast[k] and pending[k]==0,'Position reconciliation failed')
        positions.append(dict(product_id=k[0],warehouse_id=k[1],opening_units=opening[k],received_units=received[k],fulfilled_units=sold[k],unfulfilled_units=lost[k],closing_units=stock[k]))
    days=(end-start).days+1;total=sum(forecast.values());issued=sum(sold.values());avg=stockdays/days
    stats=dict(forecast_units=total,opening_units=sum(opening.values()),received_units=sum(received.values()),fulfilled_units=issued,unfulfilled_units=sum(lost.values()),closing_units=sum(stock.values()),replenishment_lines=len(orders),inventory_positions=len(positions),fulfilment_pct=round(100*issued/total,2) if total else None,average_daily_closing_stock_units=round(avg,4),annualised_unit_turnover=round(issued*365/days/avg,4) if avg else None,closing_stock_days=round(sum(stock.values())*days/issued,2) if issued else None,negative_stock_positions=0,quantity_difference=0)
    return orders,fills,positions,stats

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        base=root/'data/generated/development/canonical_dataset_manifest.json';mh=digest(base);m=load(base);plan=root/'data/calibration/development/demand_plan';prior=reports/'phase09l2a_development_demand_plan.json';p=load(prior);cfgpath=root/'config/development.json';cfg=load(cfgpath)
        require(p['validation_pass'] and p['manifest_sha256']==mh and p==load(plan/'manifest.json'),'Stale demand evidence');inputs={base:mh,prior:digest(prior),cfgpath:digest(cfgpath),plan/'manifest.json':digest(plan/'manifest.json')}
        for t in m['tables']:
            f=root/t['path'];require(digest(f)==t['sha256'],'Canonical CSV mismatch');inputs[f]=t['sha256']
        for name in ('demand_lines.csv','inventory_policy.csv'):
            f=plan/name;require(digest(f)==p['sha256'][name],'Demand CSV mismatch');inputs[f]=p['sha256'][name]
        lines=read(plan/'demand_lines.csv');policies=read(plan/'inventory_policy.csv');require(len(lines)==p['demand_lines'] and len(policies)==p['inventory_positions'],'Plan count mismatch')
        args=(lines,policies,date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']));result=simulate(*args);require(result==simulate(*args),'Non deterministic simulation');orders,fills,positions,stats=result;require(stats['forecast_units']==p['forecast_units'] and stats['opening_units']==p['planned_opening_units'],'Plan totals mismatch')
        out=plan.parent/'replenishment_simulation';require(not out.exists(),'Output exists; preserve or rename before rerun')
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            stage=Path(tmp)/'output';stage.mkdir();hashes={}
            for name,rows,fields in [('replenishment_orders',orders,'plan_id product_id warehouse_id order_date receipt_date units'),('demand_fulfilment',fills,'order_id line_number order_date product_id warehouse_id demand_units fulfilled_units unfulfilled_units'),('closing_positions',positions,'product_id warehouse_id opening_units received_units fulfilled_units unfulfilled_units closing_units')]:
                f=stage/(name+'.csv')
                with f.open('w',encoding='utf-8',newline='') as h:w=csv.DictWriter(h,fieldnames=fields.split());w.writeheader();w.writerows(rows)
                hashes[f.name]=digest(f)
            require(all(digest(f)==h for f,h in inputs.items()),'Input changed')
            report=dict(validation_pass=True,profile='development',manifest_sha256=mh,**stats,sha256=hashes,active_inputs_unchanged=True,calibration_applied=False,database_loaded=False,scope='Daily lost-sales simulation; fixed lead times, full receipts, no supplier constraints or financial valuation; unit turnover proxy only')
            (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
        (reports/'phase09l2b_development_replenishment_simulation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
