"""Generate calibrated operational CSVs in a separate workspace; never promote automatically."""
import argparse, csv, json, hashlib, os, shutil, importlib.util
from pathlib import Path
from collections import defaultdict
from decimal import Decimal as D
from datetime import datetime, timezone
from generators.common import rounded, provenance

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8'))
def read(p):
    with p.open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def module(name):
    p=Path(__file__).with_name(name); spec=importlib.util.spec_from_file_location('stage_'+name[:2],p); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def main(root):
    reports=root/'reports'; lock=reports/'.generation_development.lock'; fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        base=root/'data/generated/development'; plan=root/'data/calibration/development/density_calibration'; gate=load(reports/'phase09l2c_development_operational_plan_validation.json'); manifest=load(plan/'manifest.json'); mh=digest(base/'canonical_dataset_manifest.json')
        require(gate['validation_pass'] and gate['commercial_gate_pass'] and gate['replay_pass'] and gate['manifest_sha256']==mh and gate['plan_manifest_sha256']==digest(plan/'manifest.json'),'Stale plan gate')
        inputs={base/'canonical_dataset_manifest.json':mh,plan/'manifest.json':digest(plan/'manifest.json')}
        for t in load(base/'canonical_dataset_manifest.json')['tables']: inputs[root/t['path']]=t['sha256']
        for name,h in manifest['sha256'].items(): inputs[plan/name]=h
        require(all(digest(p)==h for p,h in inputs.items()),'Input checksum mismatch')
        cfg=load(plan/'candidate_development.json'); policies=read(plan/'inventory_policy.csv'); purchases=read(plan/'replenishment_orders.csv'); demand=read(plan/'demand_lines.csv'); fills={(x['order_id'],x['line_number']):int(x['fulfilled_units']) for x in read(plan/'demand_fulfilment.csv')}
        pol={(int(x['product_id']),int(x['warehouse_id'])):x for x in policies}; positive={k:v for k,v in pol.items() if int(v['opening_units'])>0}
        cfg['targets'].update(inventory_balances=len(positive),purchase_orders=len(purchases),purchase_order_items=len(purchases))
        work=root/'data/calibration/development'/('operational_workspace_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')); work.mkdir(); target=work/'data/generated/development'; target.mkdir(parents=True); (work/'reports').mkdir(); (work/'config').mkdir(); (work/'config/development.json').write_text(json.dumps(cfg,indent=2),encoding='utf-8'); shutil.copytree(root/'data/data_dictionary',work/'data/data_dictionary')
        for folder in ('reference','organisation','commercial','accounting_foundation'): shutil.copytree(base/folder,target/folder)
        opening=module('12_generate_opening_balances.py'); procurement=module('13_generate_procurement.py'); sales=module('14_generate_sales.py'); inventory=module('15_generate_inventory.py')
        original=opening.build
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
            require(sum(b['quantity_on_hand'] for b in balances)==gate['opening_units'],'Opening quantity mismatch')
            return rows,dict(cash_gbp=str(cash),inventory_gbp=str(stock),equity_gbp=str(eq),debits_gbp=str(eq),credits_gbp=str(eq))
        opening.build=opening_build;opening.main(work,'development')
        def purchase_build(c,m):
            products={x['product_id']:x for x in m['products']}; suppliers={x['supplier_id']:x for x in m['suppliers']}; whs={x['warehouse_id']:x for x in m['warehouses']}; taxes={x['tax_rate_id']:D(x['tax_rate']) for x in m['tax_rates']}; staff=defaultdict(list)
            for e in m['employees']:staff[e['branch_id']].append(int(e['employee_id']))
            headers=[];lines=[];events=[]
            for i,x in enumerate(purchases,1):
                p=products[x['product_id']]; w=whs[x['warehouse_id']]; s=suppliers[p['default_supplier_id']]; q=int(x['units']); cost=D(p['standard_unit_cost']); tid=p['default_tax_rate_id']; rate=taxes[tid]; gross=rounded(q*cost); tax=rounded(gross*rate/100); day=x['order_date']; due=x['receipt_date']; buyer,approver=staff[w['branch_id']][:2]
                headers.append(dict(purchase_order_id=i,purchase_order_number=f'PO-{i:09}',supplier_id=int(s['supplier_id']),branch_id=int(w['branch_id']),warehouse_id=int(w['warehouse_id']),ordered_by_employee_id=buyer,approved_by_employee_id=approver,order_date=day+'T09:00:00+00:00',approved_at=day+'T10:00:00+00:00',expected_delivery_date=due,cancelled_at=None,purchase_type='INVENTORY',purchase_status='RECEIVED',currency_code='GBP',exchange_rate_to_gbp=D(1),payment_terms_days=int(s['payment_terms_days']),subtotal_amount=gross,discount_amount=D(0),shipping_amount=D(0),tax_amount=tax,**provenance('SYNTHETIC','development-calibrated-procurement')))
                lines.append(dict(purchase_order_item_id=i,purchase_order_id=i,line_number=1,product_id=int(p['product_id']),item_type='INVENTORY',quantity_ordered=q,quantity_received=q,quantity_cancelled=0,unit_cost=cost,discount_amount=D(0),tax_rate_id=int(tid),tax_rate_applied=rate,tax_amount=tax,expected_delivery_date=due,line_status='RECEIVED'))
                events.append(dict(purchase_order_id=i,purchase_order_item_id=i,product_id=int(p['product_id']),warehouse_id=int(w['warehouse_id']),receipt_at=due+'T15:00:00+00:00',quantity=q,unit_cost_gbp=str(cost),receipt_value_gbp=str(gross),performed_by_employee_id=int(w['manager_id'])))
            events.sort(key=lambda e:(e['receipt_at'],e['purchase_order_item_id']));return headers,lines,events
        procurement.build=purchase_build;procurement.main(work,'development')
        def sales_build(c,m,receipts):
            products={x['product_id']:x for x in m['products']};taxes={x['tax_rate_id']:D(x['tax_rate']) for x in m['tax_rates']};staff=defaultdict(list);groups=defaultdict(list)
            for e in m['employees']:staff[e['branch_id']].append(int(e['employee_id']))
            for x in demand:groups[x['order_id']].append(x)
            headers=[];lines=[];events=[]
            for oid,group in sorted(groups.items(),key=lambda x:int(x[0])):
                i=int(oid);x=group[0];day=x['order_date'];typ=x['order_type'];emp=staff[x['branch_id']][i%len(staff[x['branch_id']])];subtotal=tax_total=D(0);ordered=fulfilled=cancelled=0
                for a in sorted(group,key=lambda x:int(x['line_number'])):
                    p=products[a['product_id']];q=int(a['ordered_units']);cancel=int(a['cancelled_units']);f=fills.get((oid,a['line_number']),0);require(0<=f<=q-cancel,'Invalid fill');price=D(p['wholesale_unit_price' if typ=='WHOLESALE' else 'retail_unit_price']);gross=rounded(q*price);tid=p['default_tax_rate_id'];rate=taxes[tid];tax=rounded(gross*rate/100);subtotal+=gross;tax_total+=tax;ordered+=q;fulfilled+=f;cancelled+=cancel;lid=len(lines)+1
                    lines.append(dict(sales_order_item_id=lid,sales_order_id=i,line_number=int(a['line_number']),product_id=int(a['product_id']),warehouse_id=int(a['warehouse_id']),quantity_ordered=q,quantity_fulfilled=f,quantity_cancelled=cancel,unit_price=price,estimated_unit_cost_gbp=D(p['standard_unit_cost']),discount_amount=D(0),tax_rate_id=int(tid),tax_rate_applied=rate,tax_amount=tax,line_status='CANCELLED' if cancel==q else 'FULFILLED' if f==q else 'PARTIALLY_FULFILLED' if f else 'PENDING'))
                    if f:events.append(dict(sales_order_id=i,sales_order_item_id=lid,product_id=int(a['product_id']),warehouse_id=int(a['warehouse_id']),fulfilment_at=day+'T16:00:00+00:00',quantity=f,performed_by_employee_id=emp))
                require(cancelled in (0,ordered),'Partial cancellation unsupported');cancel=cancelled==ordered
                headers.append(dict(sales_order_id=i,order_number=f'SO-{i:09}',customer_id=int(x['customer_id']),branch_id=int(x['branch_id']),employee_id=emp,order_date=day+'T10:00:00+00:00',required_delivery_date=day,cancelled_at=day+'T11:00:00+00:00' if cancel else None,cancellation_reason='Synthetic customer cancellation' if cancel else None,order_type=typ,sales_channel='SALES_REP' if typ=='WHOLESALE' else ['IN_STORE','ONLINE'][i%2],order_status='CANCELLED' if cancel else 'FULFILLED' if fulfilled==ordered else 'PARTIALLY_FULFILLED' if fulfilled else 'CONFIRMED',currency_code='GBP',exchange_rate_to_gbp=D(1),subtotal_amount=subtotal,discount_amount=D(0),shipping_amount=D(0),tax_amount=tax_total,**provenance('SYNTHETIC','development-calibrated-sales')))
            return headers,lines,events
        sales.build=sales_build;sales.main(work,'development');inventory.main(work,'development')
        inv=load(target/'inventory/manifest.json')['inventory_reconciliation'];actual={(x['product_id'],x['warehouse_id']):D(x['quantity_on_hand']) for x in read(target/'inventory/inventory_balances.csv')};expected={(x['product_id'],x['warehouse_id']):D(x['closing_units']) for x in read(plan/'closing_positions.csv')}
        require(all(actual.get(k,D(0))==v for k,v in expected.items()) and set(actual)<=set(expected),'Closing position mismatch')
        for a,b in [('opening_units','opening_units'),('received_units','received_units'),('issued_units','fulfilled_units'),('closing_units','closing_units')]:require(D(inv[a])==D(gate[b]),'Quantity mismatch '+a)
        require(D(inv['value_difference_gbp'])==0 and D(inv['quantity_difference'])==0,'Inventory reconciliation failed');require(all(digest(p)==h for p,h in inputs.items()),'Original input changed')
        report=dict(validation_pass=True,profile='development',workspace=str(work.relative_to(root)),manifest_sha256=mh,plan_manifest_sha256=gate['plan_manifest_sha256'],orders=len({x['order_id'] for x in demand}),sales_lines=len(demand),purchase_lines=len(purchases),inventory_reconciliation=inv,closing_positions_checked=len(expected),active_inputs_unchanged=True,operational_integration_complete=True,financial_regeneration_complete=False,calibration_applied=False,database_loaded=False)
        (work/'reports/integration_report.json').write_text(json.dumps(report,indent=2),encoding='utf-8');(reports/'phase09l2c2_development_operational_integration.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
