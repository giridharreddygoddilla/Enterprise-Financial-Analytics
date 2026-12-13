"""Independent Decimal replay of the current GBP inventory model."""
import argparse,csv,json,os,hashlib
from collections import Counter,defaultdict
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

def require(ok,msg):
    if not ok: raise ValueError(msg)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def rows(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def rnd(v,n=2):return v.quantize(D(1).scaleb(-n),rounding=ROUND_HALF_UP)
def index(rs,key):
    out={key(r):r for r in rs};require(len(out)==len(rs),'Duplicate key');return out
def pos(r):return r['product_id'],r['warehouse_id']
def replay(moves,opening,opening_balances,receipts,sales,pi,si,ph,sh,products,warehouses):
    stock={};last={};tot=Counter();qty=Counter();counts=Counter();expected={}
    orig=index(opening,lambda r:r['inventory_movement_id']);ob=index(opening_balances,pos)
    sources={};seen=Counter()
    for kind,rs,items,heads,idcol,parent,stamp,field in [('PURCHASE_RECEIPT',receipts,pi,ph,'purchase_order_item_id','purchase_order_id','receipt_at','quantity_received'),('SALES_ISSUE',sales,si,sh,'sales_order_item_id','sales_order_id','fulfilment_at','quantity_fulfilled')]:
        for e in rs:
            l=items[e[idcol]];h=heads[e[parent]];q=D(e['quantity']);require(q>0 and l[parent]==e[parent] and l['product_id']==e['product_id'] and (h if kind=='PURCHASE_RECEIPT' else l)['warehouse_id']==e['warehouse_id'] and e[stamp]>=h['order_date'],'Source linkage mismatch')
            k=(kind,e[idcol],e[stamp]);require(k not in sources,'Duplicate source event');sources[k]=e;seen[kind,e[idcol]]+=q
            if kind=='PURCHASE_RECEIPT':require(D(e['unit_cost_gbp'])==D(l['unit_cost']) and D(e['receipt_value_gbp'])==rnd(q*D(l['unit_cost'])),'Receipt source valuation mismatch')
        require(all(seen[kind,k]==D(l[field]) for k,l in items.items()),'Order line quantity mismatch')
    used=set();used_open=set();previous=None
    for r in sorted(moves,key=lambda r:int(r['inventory_movement_id'])):
        mid=r['inventory_movement_id'];k=pos(r);kind=r['movement_type'];stamp=r['movement_date'];change=D(r['quantity_change']);q,v=stock.get(k,(D(0),D(0)));counts[kind]+=1
        require(k[0] in products and k[1] in warehouses,'Unknown stock position')
        if kind=='OPENING_BALANCE':
            require(previous is None and k not in stock and mid in orig and all(r.get(a)==b for a,b in orig[mid].items()),'Opening movement mismatch');used_open.add(mid);value=D(r['total_cost_gbp']);require(change>0 and value>=0 and D(ob[k]['quantity_on_hand'])==change and D(ob[k]['inventory_value_gbp'])==value and D(ob[k]['average_unit_cost_gbp'])==rnd(value/change,4),'Opening balance mismatch');bucket='opening'
        else:
            require(kind in ('PURCHASE_RECEIPT','SALES_ISSUE'),'Unsupported movement type');receipt=kind=='PURCHASE_RECEIPT';lid=r['purchase_order_item_id' if receipt else 'sales_order_item_id'];order=(stamp,0 if receipt else 1,int(lid));require(previous is None or previous<=order,'Movement chronology mismatch');previous=order
            sk=(kind,lid,stamp);require(sk in sources and sk not in used,'Missing or duplicate movement source');used.add(sk);e=sources[sk];require(pos(e)==k and D(e['quantity'])==abs(change) and e['performed_by_employee_id']==r['performed_by_employee_id'],'Movement source mismatch')
            if receipt:
                require(change>0,'Invalid receipt sign');value=rnd(change*D(pi[lid]['unit_cost']));bucket='receipts';dr,cr='1300','2500'
            else:
                require(0<-change<=q,'Negative stock');value=-(v if -change==q else rnd(v*(-change)/q));bucket='cogs';dr,cr='5100','1300'
            require(D(r['quantity_before'])==q and D(r['average_cost_before_gbp'])==(rnd(v/q,4) if q else 0),'Before-state mismatch '+mid)
            require(D(r['unit_cost_gbp'])==rnd(abs(value/change),4),'Unit cost mismatch '+mid)
            if value:expected['INVENTORY:'+mid]=dict(inventory_movement_id=mid,posting_date=stamp[:10],branch_id=warehouses[k[1]]['branch_id'],warehouse_id=k[1],product_id=k[0],debit_account_code=dr,credit_account_code=cr,amount_gbp=abs(value))
        aq,av=q+change,v+value;require(aq>=0 and av>=0 and (aq!=0 or av==0),'Invalid stock state');require(D(r['total_cost_gbp'])==value and D(r['average_cost_after_gbp'])==(rnd(av/aq,4) if aq else 0),'Cost replay mismatch '+mid);stock[k]=(aq,av);last[k]=stamp;tot[bucket]+=abs(value);qty[bucket]+=abs(change)
    require(used==set(sources) and used_open==set(orig) and set(ob)=={pos(r) for r in opening},'Incomplete source coverage')
    return stock,last,tot,qty,counts,expected

def main(root,profile):
    reports=root/'reports';lock=reports/f'.generation_{profile}.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd);out=reports/f'phase09k5b_{profile}_inventory_costing_replay.json'
    try:
        out.unlink(missing_ok=True);base=root/'data/generated'/profile;mp=base/'canonical_dataset_manifest.json';mh=digest(mp);m=load(mp);fp={mp:mh,root/'data/data_dictionary/schema_contract.json':m['schema_sha256']};paths={};up={}
        require(m['profile']==profile and m['validation_pass'],'Invalid manifest')
        for t in m['tables']:
            p=root/t['path'];require(p.resolve().is_relative_to(base.resolve()),'Invalid path');paths[t['table']]=p;fp[p]=t['sha256']
        for folder,h in m['upstream_manifest_sha256'].items():
            p=base/folder/'manifest.json';fp[p]=h;up[folder]=load(p);require(up[folder]['profile']==profile and up[folder]['validation_pass'],'Invalid upstream manifest')
        for name in ('inventory_movements','inventory_balances'):fp[base/'opening_balances'/(name+'.csv')]=up['opening_balances']['sha256'][name]
        for folder,name in [('procurement','receipt_events'),('sales','fulfilment_events'),('inventory','inventory_accounting_events')]:fp[base/folder/(name+'.csv')]=up[folder][name+'_sha256']
        for name in ('phase09j5_{}_integrated_validation.json','phase09k5a_{}_accounting_event_traceability.json'):
            p=reports/name.format(profile);fp[p]=digest(p);v=load(p);require(v['validation_pass'] and v['profile']==profile and v['manifest_sha256']==mh,'Stale validation evidence')
        require(all(digest(p)==h for p,h in fp.items()),'Input checksum mismatch')
        def tab(n):return rows(paths[n])
        def idx(n,k):return index(tab(n),lambda r:r[k])
        moves=tab('inventory_movements');index(moves,lambda r:r['inventory_movement_id']);receipts=rows(base/'procurement/receipt_events.csv');sales=rows(base/'sales/fulfilment_events.csv');require(len(receipts)==up['procurement']['receipt_events'] and len(sales)==up['sales']['fulfilment_events'],'Source count mismatch')
        stock,last,tot,qty,counts,expected=replay(moves,rows(base/'opening_balances/inventory_movements.csv'),rows(base/'opening_balances/inventory_balances.csv'),receipts,sales,idx('purchase_order_items','purchase_order_item_id'),idx('sales_order_items','sales_order_item_id'),idx('purchase_orders','purchase_order_id'),idx('sales_orders','sales_order_id'),idx('products','product_id'),idx('warehouses','warehouse_id'))
        balances=index(tab('inventory_balances'),pos);require(set(balances)==set(stock),'Closing position mismatch')
        for k,(q,v) in stock.items():
            b=balances[k];require(D(b['quantity_on_hand'])==q and D(b['inventory_value_gbp'])==v and D(b['average_unit_cost_gbp'])==(rnd(v/q,4) if q else 0) and b['last_movement_at']==last[k],'Closing snapshot mismatch '+str(k))
        events=index(rows(base/'inventory/inventory_accounting_events.csv'),lambda r:r['posting_event_key']);require(set(events)==set(expected),'Inventory event coverage mismatch')
        for k,e in expected.items():require(all((D(events[k][a]) if a=='amount_gbp' else events[k][a])==b for a,b in e.items()),'Inventory event mismatch '+k)
        codes={r['account_id']:r['account_code'] for r in tab('accounts')};gl=Counter()
        for l in tab('journal_entry_lines'):gl[codes[l['account_id']]]+=D(l['debit_amount_gbp'])-D(l['credit_amount_gbp'])
        closing=sum(v for q,v in stock.values());units=sum(q for q,v in stock.values());require(closing==tot['opening']+tot['receipts']-tot['cogs']==gl['1300'] and tot['cogs']==gl['5100'] and units==qty['opening']+qty['receipts']-qty['cogs'],'Inventory GL or bridge mismatch')
        require(all(digest(p)==h for p,h in fp.items()),'Inputs changed')
        result=dict(validation_pass=True,profile=profile,manifest_sha256=mh,movements_checked=len(moves),movement_counts=dict(counts),closing_positions=len(stock),inventory_events_checked=len(events),opening_units=str(qty['opening']),received_units=str(qty['receipts']),issued_units=str(qty['cogs']),closing_units=str(units),opening_gbp=str(tot['opening']),receipts_gbp=str(tot['receipts']),cogs_gbp=str(tot['cogs']),closing_gbp=str(closing),quantity_difference='0',valuation_difference_gbp='0.00',database_loaded=False,semantic_mapping_complete=False,scope='Independent current GBP inventory replay from opening records, receipt and fulfilment events and order snapshots; aggregate GL comparison plus prior event-to-GL evidence; not database trigger replay')
        tmp=out.with_suffix('.tmp');tmp.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');tmp.replace(out);print(json.dumps(result,indent=2))
    finally:lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');main(Path(__file__).resolve().parents[2],p.parse_args().profile)
