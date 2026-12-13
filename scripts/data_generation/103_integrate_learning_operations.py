"""Isolated demand replay and replenishment policy experiment; no canonical writes."""
import tempfile,shutil, argparse,csv,json,hashlib,random,math,sys,importlib.util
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
    opt=reports/'phase09l6j_learning_replenishment_optimisation.json'; gate=load(opt)
    require(gate['validation_pass'] and gate['calibration_pass'] and gate['previous_simulation_sha256']==sha(previous) and gate['opening_report_sha256']==sha(prior),'Invalid optimisation evidence')
    selected=gate['selected_scenario']; lead=selected['lead_days']; cover=selected['coverage_days']; quantile=selected['lead_demand_quantile']
    policies=[]; purchases=[]; closing={}; sold=0; opening_value=D(0); held=D(0); cogs=D(0)
    for key in sorted(positions):
        series=demand[key]; window=sum(series[d] for d in range(lead)); samples=[window]
        for d in range(lead,days):
            window+=series[d]-series[d-lead];samples.append(window)
        samples.sort(); reorder=samples[math.ceil(quantile*len(samples))-1]; target=reorder+math.ceil(sum(series.values())/days*cover)
        stock=target; pending={}; on_order=0; unit=cost[key[0]]; opening_value+=stock*unit
        policies.append(dict(product_id=key[0],warehouse_id=key[1],opening_units=target,reorder_point=reorder,target_units=target,safety_units=max(0,reorder-math.ceil(sum(series.values())/days*lead))))
        for day in range(days):
            received=pending.pop(day,0);stock+=received;on_order-=received
            q=min(stock,series[day]);stock-=q;sold+=q;cogs+=q*unit;held+=stock*unit
            position=stock+on_order
            if position<=reorder and target>position and day+lead<days:
                qty=target-position;pending[day+lead]=qty;on_order+=qty
                purchases.append(dict(product_id=key[0],warehouse_id=key[1],units=qty,order_date=str(start+timedelta(days=day)),receipt_date=str(start+timedelta(days=day+lead))))
        require(stock>=0 and on_order==0,'Invalid pipeline');closing[key]=stock
    require(len(purchases)==selected['purchase_events'] and sum(x['units'] for x in purchases)==selected['purchase_receipt_units'] and sum(closing.values())==selected['closing_units'] and round(100*sold/total,4)==selected['fulfilment_pct'] and opening_value==D(selected['opening_inventory_gbp']),'Selected scenario replay mismatch')
    work=Path(tempfile.mkdtemp(prefix='operational_learning_',dir=w.parent)); shutil.copytree(w,work,dirs_exist_ok=True); target=work/'data/generated/learning'; shutil.rmtree(target/'opening_balances')
    cfg['targets'].update(inventory_balances=sum(x['opening_units']>0 for x in policies),purchase_orders=len(purchases),purchase_order_items=len(purchases)); (work/'config/learning.json').write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    from generators.common import rounded,provenance
    def module(stage):
        paths=list((work/'scripts/data_generation').glob(f'{stage:02}_*.py'));require(len(paths)==1,'Ambiguous stage');spec=importlib.util.spec_from_file_location('stage_'+str(stage),paths[0]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
    opening,procurement,sales,inventory=[module(i) for i in (12,13,14,15)]
    positive={(int(x['product_id']),int(x['warehouse_id'])):x for x in policies if x['opening_units']>0}; original=opening.build
    def opening_build(c,m):
        # Reuse original bank and journal construction, then rebuild stock and warehouse journal values.
        cc=json.loads(json.dumps(c)); cc['targets']['inventory_balances']=len(m['products'])*len(m['warehouses']); rows,_=original(cc,m)
        balances=[];moves=[]; totals=defaultdict(D); products={int(x['product_id']):x for x in m['products']}
        for b,v in zip(rows['inventory_balances'],rows['inventory_movements']):
            k=(b['product_id'],b['warehouse_id']); p=positive.get(k)
            if p is None: continue
            q=D(p['opening_units']); val=rounded(q*D(products[k[0]]['standard_unit_cost'])); avg=rounded(val/q,4); i=len(balances)+1
            b.update(inventory_balance_id=i,quantity_on_hand=q,inventory_value_gbp=val,average_unit_cost_gbp=avg,reorder_level=D(p['reorder_point']),reorder_quantity=D(p['target_units']),safety_stock_quantity=D(p['safety_units']))
            v.update(inventory_movement_id=i,movement_reference=f'IM-OPEN-{i:09}',quantity_change=q,unit_cost_gbp=avg,total_cost_gbp=val,average_cost_after_gbp=avg); balances.append(b);moves.append(v);totals[k[1]]+=val
        rows['inventory_balances']=balances;rows['inventory_movements']=moves
        lines=rows['journal_entry_lines']; headers=rows['journal_entries']; newh=[];newl=[]
        for h in headers:
            pair=[x for x in lines if x['journal_entry_id']==h['journal_entry_id']]; debit=pair[0]; wid=debit['warehouse_id']
            if wid is not None:
                val=totals[wid]
                if not val: continue
                debit.update(debit_amount=val,debit_amount_gbp=val);pair[1].update(credit_amount=val,credit_amount_gbp=val)
            j=len(newh)+1;h.update(journal_entry_id=j,journal_reference=f'JE-OPEN-{j:09}',posting_event_key=f'OPENING:{j}');newh.append(h)
            for l in pair:l.update(journal_entry_id=j,journal_entry_line_id=len(newl)+1);newl.append(l)
        rows['journal_entries']=newh;rows['journal_entry_lines']=newl;cash=sum(x['opening_balance'] for x in rows['bank_accounts']);stock=sum(totals.values());eq=cash+stock
        require(sum(b['quantity_on_hand'] for b in balances)==sum(x['opening_units'] for x in policies),'Opening quantity mismatch')
        return rows,dict(cash_gbp=str(cash),inventory_gbp=str(stock),equity_gbp=str(eq),debits_gbp=str(eq),credits_gbp=str(eq))
    opening.build=opening_build;opening.main(work,'learning')
    def purchase_build(c,m):
        products={x['product_id']:x for x in m['products']}; suppliers={x['supplier_id']:x for x in m['suppliers']}; whs={x['warehouse_id']:x for x in m['warehouses']}; taxes={x['tax_rate_id']:D(x['tax_rate']) for x in m['tax_rates']}; staff=defaultdict(list)
        for e in m['employees']:staff[e['branch_id']].append(int(e['employee_id']))
        headers=[];lines=[];events=[]
        for i,x in enumerate(purchases,1):
            p=products[x['product_id']]; w=whs[x['warehouse_id']]; s=suppliers[p['default_supplier_id']]; q=int(x['units']); cost=D(p['standard_unit_cost']); tid=p['default_tax_rate_id']; rate=taxes[tid]; gross=rounded(q*cost); tax=rounded(gross*rate/100); day=x['order_date']; due=x['receipt_date']; buyer,approver=staff[w['branch_id']][:2]
            headers.append(dict(purchase_order_id=i,purchase_order_number=f'PO-{i:09}',supplier_id=int(s['supplier_id']),branch_id=int(w['branch_id']),warehouse_id=int(w['warehouse_id']),ordered_by_employee_id=buyer,approved_by_employee_id=approver,order_date=day+'T09:00:00+00:00',approved_at=day+'T10:00:00+00:00',expected_delivery_date=due,cancelled_at=None,purchase_type='INVENTORY',purchase_status='RECEIVED',currency_code='GBP',exchange_rate_to_gbp=D(1),payment_terms_days=int(s['payment_terms_days']),subtotal_amount=gross,discount_amount=D(0),shipping_amount=D(0),tax_amount=tax,**provenance('SYNTHETIC','learning-calibrated-procurement')))
            lines.append(dict(purchase_order_item_id=i,purchase_order_id=i,line_number=1,product_id=int(p['product_id']),item_type='INVENTORY',quantity_ordered=q,quantity_received=q,quantity_cancelled=0,unit_cost=cost,discount_amount=D(0),tax_rate_id=int(tid),tax_rate_applied=rate,tax_amount=tax,expected_delivery_date=due,line_status='RECEIVED'))
            events.append(dict(purchase_order_id=i,purchase_order_item_id=i,product_id=int(p['product_id']),warehouse_id=int(w['warehouse_id']),receipt_at=due+'T15:00:00+00:00',quantity=q,unit_cost_gbp=str(cost),receipt_value_gbp=str(gross),performed_by_employee_id=int(w['manager_id'])))
        events.sort(key=lambda e:(e['receipt_at'],e['purchase_order_item_id']));return headers,lines,events
    procurement.build=purchase_build;procurement.main(work,'learning')
    sales.main(work,'learning'); inventory.main(work,'learning')
    inv=load(target/'inventory/manifest.json')['inventory_reconciliation']; actual={(x['product_id'],x['warehouse_id']):D(x['quantity_on_hand']) for x in read(target/'inventory/inventory_balances.csv')}
    require(all(actual.get(k,D(0))==v for k,v in closing.items()) and set(actual)<=set(closing),'Closing positions mismatch')
    require(D(inv['issued_units'])==sold and D(inv['received_units'])==selected['purchase_receipt_units'] and D(inv['value_difference_gbp'])==0 and D(inv['quantity_difference'])==0,'Inventory reconciliation failed')
    require(all(sha(f)==h for f,h in fingerprints.items()),'Input changed')
    result=dict(validation_pass=True,profile='learning',workspace=str(work.relative_to(root)),optimisation_sha256=sha(opt),selected_scenario=selected,inventory_reconciliation=inv,closing_positions_checked=len(closing),operational_integration_complete=True,wac_business_metrics_certified=False,learning_generation_ready=False,database_loaded=False,scope='Isolated operational generation and quantity reconciliation; WAC business metrics and funding calibration pending.')
    dest=reports/'phase09l6k_learning_operational_integration.json';dest.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2));print('Report:',dest)
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:raise SystemExit('BLOCKED: '+str(e))
