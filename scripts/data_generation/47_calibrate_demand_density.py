"""Isolated density and policy comparison using existing planning and simulation engines."""
import argparse, csv, json, os, math, tempfile, importlib.util, copy
from pathlib import Path
from datetime import date
from collections import Counter, defaultdict

def module(name):
    p=Path(__file__).with_name(name+'.py'); spec=importlib.util.spec_from_file_location(name,p); m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def evaluate(cfg, masters, targets, planner, sim):
    start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);days=(end-start).days+1
    rows=[];best=None
    for n in (1000,5000,10000):
        c=copy.deepcopy(cfg);c['targets'].update(sales_orders=n,sales_order_items=3*n)
        lines,base=planner.plan(c,masters['products'],masters['customers'],masters['warehouses'])
        sizes=defaultdict(list);daily=Counter()
        for r in lines:daily[r['product_id'],r['warehouse_id'],r['order_date']]+=r['ordered_units']-r['cancelled_units']
        for (p,w,d),q in daily.items():
            if q:sizes[p,w].append(q)
        for lead in (3,7,14):
            for coverage in (15,30,45):
                for quantile in (.5,.9,1):
                    policy=[]
                    for r in base:
                        x=r.copy();rate=r['forecast_units']/days;v=sorted(sizes[r['product_id'],r['warehouse_id']]);floor=v[math.ceil(len(v)*quantile)-1]
                        # Larger buffers for intermittent order sizes; shorter coverage for fast movers.
                        ss=max(math.ceil(rate*7),floor);rop=math.ceil(rate*lead)+ss;target=max(rop+1,math.ceil(rate*coverage)+ss)
                        x.update(opening_units=target,safety_units=ss,lead_days=lead,reorder_point=rop,target_units=target);policy.append(x)
                    result=sim.simulate(lines,policy,start,end);st=result[3]
                    metrics=[(st['fulfilment_pct'],targets['order_fulfilment_pct']),(st['annualised_unit_turnover'],targets['annual_inventory_turnover']),(st['closing_stock_days'],targets['closing_inventory_days'])]
                    penalty=sum(max(lo-v,0,v-hi)/(hi-lo) if v is not None else 1e6 for v,(lo,hi) in metrics)
                    row=dict(sales_orders=n,lead_days=lead,coverage_days=coverage,order_size_quantile=quantile,**st,target_penalty=round(penalty,8),targets_met=penalty==0);rows.append(row)
                    rank=(penalty,n,st['replenishment_lines'],lead,coverage,quantile)
                    if best is None or rank<best[0]:best=(rank,row,c,lines,policy,result)
    return rows,best

def main(root):
    planner=module('44_generate_demand_plan');s=module('45_simulate_inventory_replenishment');reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        base=root/'data/generated/development/canonical_dataset_manifest.json';mh=s.digest(base);m=s.load(base);folder=root/'data/calibration/development';cfgpath=root/'config/development.json';proposal=root/'config/business_calibration_proposal.json';cfg=s.load(cfgpath);pr=s.load(proposal);s.require(pr['baseline_manifest_sha256']==mh,'Stale proposal')
        inputs={p:s.digest(p) for p in (base,cfgpath,proposal,Path(__file__),Path(planner.__file__),Path(s.__file__))};masters={}
        for t in m['tables']:
            p=root/t['path'];s.require(s.digest(p)==t['sha256'],'Canonical mismatch');inputs[p]=t['sha256']
            if t['table'] in ('products','customers','warehouses'):masters[t['table']]=s.read(p)
        for sub,report in [('demand_plan','phase09l2a_development_demand_plan.json'),('replenishment_optimisation','phase09l2b1_development_replenishment_optimisation.json')]:
            p=reports/report;r=s.load(p);q=folder/sub/'manifest.json';s.require(r['validation_pass'] and r['manifest_sha256']==mh and r==s.load(q),'Stale evidence');inputs[p]=s.digest(p);inputs[q]=s.digest(q)
            for name,h in r['sha256'].items():
                p=folder/sub/name;s.require(s.digest(p)==h,'Evidence mismatch');inputs[p]=h
        lines,pol=planner.plan(cfg,masters['products'],masters['customers'],masters['warehouses']);original=s.read(folder/'demand_plan/demand_lines.csv');s.require([{k:str(v) for k,v in r.items()} for r in lines]==original,'Original demand replay mismatch')
        out=folder/'density_calibration';s.require(not out.exists(),'Output exists; archive before rerun');rows,best=evaluate(cfg,masters,pr['targets'],planner,s);_,selected,c,lines,policy,result=best
        s.require(result==s.simulate(lines,policy,date.fromisoformat(c['start_date']),date.fromisoformat(c['end_date'])),'Selected replay mismatch')
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            stage=Path(tmp)/'output';stage.mkdir();hashes={}
            for name,data in [('scenario_comparison',rows),('demand_lines',lines),('inventory_policy',policy),('replenishment_orders',result[0]),('demand_fulfilment',result[1]),('closing_positions',result[2])]:
                p=stage/(name+'.csv');s.require(bool(data),'Empty output '+name)
                with p.open('w',encoding='utf-8',newline='') as f:w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
                hashes[p.name]=s.digest(p)
            p=stage/'candidate_development.json';p.write_text(json.dumps(c,indent=2),encoding='utf-8');hashes[p.name]=s.digest(p)
            s.require(all(s.digest(p)==h for p,h in inputs.items()),'Input changed')
            report=dict(validation_pass=True,profile='development',manifest_sha256=mh,original_demand_replay_pass=True,scenarios_tested=len(rows),scenarios_meeting_targets=sum(r['targets_met'] for r in rows),selected=selected,commercial_gate_pass=selected['targets_met'],sha256=hashes,active_inputs_unchanged=True,calibration_applied=False,database_loaded=False,scope='In-sample unit-based density comparison; candidate configuration only; no financial regeneration')
            (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
        (reports/'phase09l2b2_development_density_calibration.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
