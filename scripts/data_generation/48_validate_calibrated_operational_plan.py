"""Pre-integration gate: replay selected plan against its exact inputs."""
import argparse, importlib.util, json, os
from pathlib import Path
from datetime import date
from collections import defaultdict

def main(root):
    spec=importlib.util.spec_from_file_location('simulation',Path(__file__).with_name('45_simulate_inventory_replenishment.py')); s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s)
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        out=reports/'phase09l2c_development_operational_plan_validation.json';out.unlink(missing_ok=True)
        folder=root/'data/calibration/development/density_calibration'; prior=reports/'phase09l2b2_development_density_calibration.json';r=s.load(prior);base=root/'data/generated/development/canonical_dataset_manifest.json';mh=s.digest(base)
        s.require(r==s.load(folder/'manifest.json') and r['validation_pass'] and r['commercial_gate_pass'] and r['manifest_sha256']==mh,'Stale or rejected plan')
        inputs={p:s.digest(p) for p in (base,prior,folder/'manifest.json')};masters={}
        for t in s.load(base)['tables']:
            p=root/t['path'];s.require(s.digest(p)==t['sha256'],'Canonical checksum mismatch');inputs[p]=t['sha256']
            if t['table'] in ('products','customers','warehouses'):masters[t['table']]=s.read(p)
        for name,h in r['sha256'].items():
            p=folder/name;s.require(s.digest(p)==h,'Plan checksum mismatch');inputs[p]=h
        cfg=s.load(folder/'candidate_development.json');lines=s.read(folder/'demand_lines.csv');pol=s.read(folder/'inventory_policy.csv');orders=defaultdict(list)
        products={x['product_id'] for x in masters['products']};customers={x['customer_id']:x for x in masters['customers']};warehouses={x['warehouse_id']:x for x in masters['warehouses']}
        for x in lines:
            s.require(x['product_id'] in products and x['customer_id'] in customers and x['warehouse_id'] in warehouses,'Unknown master key');c=customers[x['customer_id']];w=warehouses[x['warehouse_id']];s.require(c['home_branch_id']==x['branch_id']==w['branch_id'] and c['customer_type']==x['order_type'],'Master dimension mismatch');orders[x['order_id']].append(x)
        for k,rows in orders.items():
            s.require(len(rows)==3 and len({x['line_number'] for x in rows})==3,'Order line count mismatch');s.require(all(len({x[f] for x in rows})==1 for f in ('order_date','customer_id','branch_id','warehouse_id','order_type')),'Inconsistent order header')
        s.require(len(orders)==cfg['targets']['sales_orders']==r['selected']['sales_orders'] and len(lines)==cfg['targets']['sales_order_items'],'Candidate volume mismatch')
        result=s.simulate(lines,pol,date.fromisoformat(cfg['start_date']),date.fromisoformat(cfg['end_date']))
        for name,rows in zip(('replenishment_orders','demand_fulfilment','closing_positions'),result[:3]):
            s.require([{k:str(v) for k,v in x.items()} for x in rows]==s.read(folder/(name+'.csv')),'Replay mismatch '+name)
        s.require(all(r['selected'][k]==v for k,v in result[3].items()),'Metric replay mismatch')
        s.require(all(s.digest(p)==h for p,h in inputs.items()),'Input changed')
        report=dict(validation_pass=True,profile='development',manifest_sha256=mh,plan_manifest_sha256=inputs[folder/'manifest.json'],orders_checked=len(orders),lines_checked=len(lines),replay_pass=True,commercial_gate_pass=True,**result[3],active_inputs_unchanged=True,calibration_applied=False,generator_integration_complete=False,database_loaded=False)
        out.write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
