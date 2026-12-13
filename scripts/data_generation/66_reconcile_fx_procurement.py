"""Match receipt carrying values to supplier invoices; isolated GBP posting bridge."""
import argparse,csv,json,os,tempfile,importlib.util
from pathlib import Path
from decimal import Decimal as D, ROUND_HALF_UP
from collections import defaultdict,Counter
spec=importlib.util.spec_from_file_location('h',Path(__file__).with_name('54_validate_fx_readiness.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
def q(x):return x.quantize(D('.01'),rounding=ROUND_HALF_UP)
def reconcile(receipts,headers,items):
    stock=defaultdict(lambda:[D(0),D(0)]); groups=defaultdict(list); heads={r['supplier_invoice_id']:r for r in headers};h.require(len(heads)==len(headers),'Duplicate invoice')
    for r in receipts:
        k=r['purchase_order_item_id'];a,v=stock[k];stock[k]=[a+D(r['quantity']),v+D(r['receipt_value_gbp'])]
    received=sum(v for a,v in stock.values());units=sum(a for a,v in stock.values());seen=set();tot=Counter();out=[]
    for r in items:
        k=r['supplier_invoice_item_id'];h.require(k not in seen,'Duplicate invoice line');seen.add(k);groups[r['supplier_invoice_id']].append(r)
    h.require(set(groups)==set(heads),'Invoice coverage mismatch')
    for iid,p in sorted(heads.items(),key=lambda x:(x[1]['invoice_date'],int(x[0]))):
        gross=discount=tax=matched=billed=D(0)
        for r in groups[iid]:
            k=r['purchase_order_item_id'];a,v=stock[k];z=D(r['quantity']);h.require(0<z<=a,'Invoice exceeds receipt quantity: '+k);cost=v if z==a else q(v*z/a);stock[k]=[a-z,v-cost];matched+=cost;billed+=z;gross+=q(z*D(r['unit_cost']));discount+=D(r['discount_amount']);tax+=D(r['tax_amount']);h.require(D(r['recoverable_tax_amount'])==D(r['tax_amount']),'Unsupported nonrecoverable VAT')
        h.require((gross,discount,tax)==tuple(D(p[k]) for k in ('subtotal_amount','discount_amount','tax_amount')),'Invoice header mismatch: '+iid)
        rate=D(p['exchange_rate_to_gbp']);h.require(rate>0 and D(p['shipping_amount'])==0,'Unsupported rate/shipping');payable=q((gross-discount+tax)*rate);vat=q(tax*rate);variance=payable-vat-matched;h.require(matched+vat+variance==payable,'Posting imbalance');out.append(dict(supplier_invoice_id=iid,posting_date=p['accounting_date'],branch_id=p['branch_id'],supplier_id=p['supplier_id'],currency_code=p['currency_code'],grni_gbp=str(matched),vat_gbp=str(vat),payable_gbp=str(payable),purchase_variance_gbp=str(variance)));tot.update({'matched':matched,'vat':vat,'payable':payable,'variance':variance,'billed':billed});tot['foreign_invoices']+=p['currency_code']!='GBP'
    closing=sum(v for a,v in stock.values());remaining=sum(a for a,v in stock.values());h.require(received==tot['matched']+closing and units==tot['billed']+remaining,'GRNI reconciliation');return out,dict(receipts_gbp=str(received),matched_grni_gbp=str(tot['matched']),closing_grni_gbp=str(closing),vat_gbp=str(tot['vat']),payable_gbp=str(tot['payable']),purchase_variance_gbp=str(tot['variance']),received_units=str(units),invoiced_units=str(tot['billed']),uninvoiced_units=str(remaining),foreign_invoices=tot['foreign_invoices'],difference_gbp='0.00')
def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    try:
        cap=h.load(reports/'phase09l3b_development_capital_integration.json');cal=(root/'data/calibration/development').resolve();w=(root/cap['workspace']).resolve();m=w/'data/generated/development/canonical_dataset_manifest.json';h.require(w.parent==cal and cap['validation_pass'] and h.digest(m)==cap['manifest_sha256'],'Capital gate');hashes={m:h.digest(m)}
        for t in h.load(m)['tables']:
            f=(w/t['path']).resolve();h.require(f.is_relative_to(w) and h.digest(f)==t['sha256'],'Baseline checksum');hashes[f]=t['sha256']
        def gate(stage):
            g=h.load(reports/('phase09l'+stage+'.json'));p=(root/g['plan_path']).resolve();h.require(p.parent==cal and g['validation_pass'] and g['workspace']==cap['workspace'] and g['manifest_sha256']==cap['manifest_sha256'] and g==h.load(p/'manifest.json'),'Gate mismatch')
            for n,v in g['sha256'].items():
                f=(p/n).resolve();h.require(f.parent==p and h.digest(f)==v,'FX checksum');hashes[f]=v
            return g,p
        c,cp=gate('4d4_development_fx_commercial_integration');i,ip=gate('4d7_development_fx_inventory_integration');h.require(i['commercial_workspace']==c['plan_path'],'Dependency mismatch');rows,result=reconcile(h.read(ip/'receipt_events.csv'),h.read(cp/'supplier_invoices.csv'),h.read(cp/'supplier_invoice_items.csv'));h.require(D(result['receipts_gbp'])==D(i['inventory_reconciliation']['receipts_gbp']),'Inventory receipt mismatch');out=Path(tempfile.mkdtemp(prefix='fx_procurement_bridge_',dir=cal));f=out/'supplier_invoice_posting_bridge.csv'
        with f.open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        h.require(all(h.digest(p)==v for p,v in hashes.items()),'Source changed');r=dict(validation_pass=True,profile='development',workspace=cap['workspace'],manifest_sha256=cap['manifest_sha256'],commercial_workspace=c['plan_path'],inventory_workspace=i['plan_path'],plan_path=str(out.relative_to(root)),invoice_count=len(rows),reconciliation=result,sha256={f.name:h.digest(f)},baseline_unchanged=True,fx_integration_complete=False,database_loaded=False,load_ready=False,scope='Supplier invoice GBP posting bridge only; variance account mapping and GL regeneration pending. Do not load.');h.save(out/'manifest.json',r);h.save(reports/'phase09l4d8_development_fx_procurement_reconciliation.json',r);print(json.dumps(r,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--profile',choices=['development'],default='development');a.parse_args();main(Path(__file__).resolve().parents[2])
