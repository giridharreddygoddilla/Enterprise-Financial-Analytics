"""Compare deterministic inventory policies using the unchanged script 45 engine."""
import argparse, csv, json, os, math, tempfile, importlib.util
from pathlib import Path
from datetime import date
from collections import defaultdict, Counter

def main(root):
    source=Path(__file__).with_name('45_simulate_inventory_replenishment.py')
    spec=importlib.util.spec_from_file_location('simulation45',source); s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s)
    reports=root/'reports'; lock=reports/'.generation_development.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        base=root/'data/generated/development/canonical_dataset_manifest.json'; mh=s.digest(base); m=s.load(base)
        folder=root/'data/calibration/development'; plan=folder/'demand_plan'; sim=folder/'replenishment_simulation'
        inputs={base:mh,source:s.digest(source),Path(__file__):s.digest(Path(__file__))}
        for sub,report in [(plan,'phase09l2a_development_demand_plan.json'),(sim,'phase09l2b_development_replenishment_simulation.json')]:
            p=reports/report; r=s.load(p); s.require(r['validation_pass'] and r['manifest_sha256']==mh and r==s.load(sub/'manifest.json'),'Stale evidence: '+report)
            inputs[p]=s.digest(p);inputs[sub/'manifest.json']=s.digest(sub/'manifest.json')
            for name,h in r['sha256'].items():
                f=sub/name;s.require(s.digest(f)==h,'Changed CSV: '+name);inputs[f]=h
        prior=r
        for t in m['tables']:
            f=root/t['path'];s.require(s.digest(f)==t['sha256'],'Canonical CSV changed');inputs[f]=t['sha256']
        cfgpath=root/'config/development.json'; proposal=root/'config/business_calibration_proposal.json';cfg=s.load(cfgpath); targets=s.load(proposal)['targets'];inputs[cfgpath]=s.digest(cfgpath);inputs[proposal]=s.digest(proposal)
        start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);days=(end-start).days+1
        lines=s.read(plan/'demand_lines.csv');policies=s.read(plan/'inventory_policy.csv')
        baseline=s.simulate(lines,policies,start,end)[3];s.require(all(prior[k]==v for k,v in baseline.items()),'Baseline replay mismatch')
        # Daily aggregate order sizes, including multiple lines for a position.
        daily=Counter()
        for r in lines:daily[r['product_id'],r['warehouse_id'],r['order_date']]+=int(r['ordered_units'])-int(r['cancelled_units'])
        sizes=defaultdict(list)
        for (p,w,d),q in daily.items():
            if q:sizes[p,w].append(q)
        def candidate(lead,safety,coverage,quantile):
            result=[]
            for r in policies:
                x=r.copy(); q=int(r['forecast_units']);rate=q/days; vals=sorted(sizes[r['product_id'],r['warehouse_id']]); floor=vals[max(0,math.ceil(len(vals)*quantile)-1)] if vals and quantile else 0
                ss=max(math.ceil(rate*safety),floor);rop=math.ceil(rate*lead)+ss;target=max(rop+1,math.ceil(rate*coverage)+ss)
                x.update(opening_units=target,safety_units=ss,lead_days=lead,reorder_point=rop,target_units=target);result.append(x)
            return result
        def score(stats):
            f=stats['fulfilment_pct'] or 0;t=stats['annualised_unit_turnover'] or 0;d=stats['closing_stock_days'] or 1e6
            ranges=[(f,targets['order_fulfilment_pct']),(t,targets['annual_inventory_turnover']),(d,targets['closing_inventory_days'])]
            penalty=sum(max(lo-v,0,v-hi)/(hi-lo) for v,(lo,hi) in ranges)
            return penalty
        rows=[];best=None
        scenarios=[('baseline',policies,14,10,45,0)]
        for lead in (3,7,14):
            for safety in (7,14):
                for coverage in (15,30,45):
                    for quantile in (0,.5,.9):
                        scenarios.append((f'L{lead}_S{safety}_C{coverage}_Q{quantile}',candidate(lead,safety,coverage,quantile),lead,safety,coverage,quantile))
        for name,policy,lead,safety,coverage,q in scenarios:
            result=s.simulate(lines,policy,start,end);stats=result[3];penalty=score(stats);row=dict(scenario=name,lead_days=lead,safety_days=safety,coverage_days=coverage,order_size_quantile=q,**stats,target_penalty=round(penalty,8),targets_met=penalty==0);rows.append(row)
            rank=(penalty,stats['replenishment_lines'],stats['average_daily_closing_stock_units'],name)
            if best is None or rank<best[0]:best=(rank,row,policy,result)
        _,selected,policy,result=best;s.require(result==s.simulate(lines,policy,start,end),'Selected replay mismatch')
        out=folder/'replenishment_optimisation';s.require(not out.exists(),'Output exists; preserve or rename before rerun')
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            stage=Path(tmp)/'output';stage.mkdir();hashes={}
            for name,data in [('scenario_comparison',rows),('selected_inventory_policy',policy),('replenishment_orders',result[0]),('demand_fulfilment',result[1]),('closing_positions',result[2])]:
                f=stage/(name+'.csv');s.require(bool(data),'Empty output: '+name)
                with f.open('w',encoding='utf-8',newline='') as h:w=csv.DictWriter(h,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
                hashes[f.name]=s.digest(f)
            s.require(all(s.digest(f)==h for f,h in inputs.items()),'Input changed')
            report=dict(validation_pass=True,profile='development',manifest_sha256=mh,baseline_replay_pass=True,scenarios_tested=len(rows),scenarios_meeting_targets=sum(r['targets_met'] for r in rows),selected=selected,commercial_gate_pass=selected['targets_met'],sha256=hashes,active_inputs_unchanged=True,calibration_applied=False,database_loaded=False,scope='In-sample scenario comparison; unit-based metrics; no financial regeneration or out-of-sample validation')
            (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8');os.rename(stage,out)
        (reports/'phase09l2b1_development_replenishment_optimisation.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
