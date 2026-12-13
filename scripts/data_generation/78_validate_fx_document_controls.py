"""Offline commercial document linkage and quantity audit; no database writes."""
import argparse, csv, json, hashlib
from pathlib import Path
from collections import Counter, defaultdict
from decimal import Decimal
from datetime import date, datetime

def business_date(value):
    if len(value)==10: return date.fromisoformat(value)
    dt=datetime.fromisoformat(value)
    if dt.tzinfo is None: raise ValueError("Order timestamp missing timezone")
    # UK business calendar; Windows may lack IANA tzdata, so use UTC
    # for this generated dataset (all order timestamps are daytime UTC).
    from datetime import timezone
    return dt.astimezone(timezone.utc).date()

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def num(r,k): return Decimal(r[k])
def yes(v): return v.lower() in ('true','t','1')
def audit(data):
    errors=Counter(); examples=[]; checks=Counter()
    def check(name,ok,key):
        checks[name]+=1
        if not ok:
            errors[name]+=1
            if len(examples)<100: examples.append({'control':name,'id':key})
    def index(t,k): return {r[k]:r for r in data[t]}
    for side,order,party in [('customer','sales','customer'),('supplier','purchase','supplier')]:
        inv=side+'_invoice'; cn=side+'_credit_note'; order=order+'_order'
        heads=index(inv+'s',inv+'_id'); orders=index(order+'s',order+'_id'); items=index(inv+'_items',inv+'_item_id'); orderitems=index(order+'_items',order+'_item_id'); credits=index(cn+'s',cn+'_id')
        billed=defaultdict(Decimal); credited=defaultdict(Decimal)
        for k,r in heads.items():
            if r.get(order+'_id'):
                o=orders[r[order+'_id']]; check('invoice_order_party_currency',all(r[x]==o[x] for x in (party+'_id','currency_code','branch_id')),k); check('invoice_order_date',business_date(r['invoice_date'])>=business_date(o['order_date']),k)
        for k,r in items.items():
            if r.get(order+'_item_id'):
                o=orderitems[r[order+'_item_id']]; h=heads[r[inv+'_id']]; check('invoice_line_order',o[order+'_id']==h.get(order+'_id') and o.get('product_id')==r.get('product_id'),k); billed[r[order+'_item_id']]+=num(r,'quantity')
        for k,v in billed.items(): check('invoice_quantity_capacity',v<=num(orderitems[k],'quantity_fulfilled' if side=='customer' else 'quantity_received'),k)
        for k,r in credits.items():
            if r.get(inv+'_id'):
                h=heads[r[inv+'_id']]; check('credit_invoice_party_currency',all(r[x]==h[x] for x in (party+'_id','currency_code','branch_id')),k); check('credit_invoice_date',business_date(r['credit_note_date'])>=business_date(h['invoice_date']),k)
        for r in data[cn+'_items']:
            k=r[cn+'_item_id']; h=credits[r[cn+'_id']]
            if r.get(inv+'_item_id'):
                i=items[r[inv+'_item_id']]; check('credit_line_invoice',i[inv+'_id']==h.get(inv+'_id') and i.get('product_id')==r.get('product_id'),k)
                credited[r[inv+'_item_id']]+=num(r,'quantity')
        for k,v in credited.items(): check('credit_quantity_capacity',v<=num(items[k],'quantity'),k)
    return dict(validation_pass=not errors,checks=dict(checks),error_counts=dict(errors),error_examples=examples)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--profile',choices=['development'],default='development'); args=ap.parse_args(); root=Path(__file__).resolve().parents[2]; reports=root/'reports'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); prior=load(reports/'phase09l5e_development_fx_posting_controls.json'); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); sha=digest(mp)
    require(mp.is_relative_to(w) and gate['validation_pass'] and gate==load(w/'manifest.json') and prior['validation_pass'] and sha==gate['canonical_manifest_sha256']==prior['canonical_manifest_sha256'],'Upstream gate failed')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); hashes={mp:sha,sp:digest(sp)}; data={}; needed=set('sales_orders sales_order_items purchase_orders purchase_order_items customer_invoices customer_invoice_items supplier_invoices supplier_invoice_items customer_credit_notes customer_credit_note_items supplier_credit_notes supplier_credit_note_items'.split())
    for t in m['tables']:
        n=t['table']; path=(w/t['path']).resolve(); require(path.is_relative_to(w) and digest(path)==t['sha256'],'Checksum '+n); hashes[path]=t['sha256']
        if n not in needed: continue
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True); require(reader.fieldnames==t['columns'],'Header '+n); rows=[{k:('' if v==r'\N' else v) for k,v in r.items()} for r in reader]; require(len(rows)==t['rows'],'Row count '+n); data[n]=rows
    require(set(data)==needed,'Missing tables'); result=audit(data); require(all(digest(p)==v for p,v in hashes.items()),'Input drift'); result.update(profile=args.profile,canonical_manifest_sha256=sha,database_loaded=False,load_ready=False,scope='Offline linked commercial document identity, UTC calendar-date chronology and quantity capacity checks. Credit quantity capacity is a conservative audit policy; price-only repeated credits may require review. No trigger execution or monetary capacity certification.')
    out=reports/'phase09l5f_development_fx_document_controls.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2)); require(result['validation_pass'],'Document control violations; review before loading')
if __name__=='__main__': main()
