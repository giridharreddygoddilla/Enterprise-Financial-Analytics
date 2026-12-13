"""Source-informed catalogue and fictional commercial counterparties."""
import csv
from collections import Counter
from decimal import Decimal
from .common import rng, rounded, provenance

GROUPS = ('Home and living','Kitchen and dining','Gifts and stationery','Decorations','Garden and outdoor','Accessories','Crafts','Storage','Seasonal','Other merchandise')
KEYWORDS = (('CUSHION','RUG','BLANKET'),('MUG','CUP','PLATE','BOWL','TEA'),('CARD','NOTEBOOK','PENCIL'),('HEART','CANDLE','LANTERN'),('GARDEN','PLANT'),('BAG','PURSE','NECKLACE'),('CRAFT','RIBBON'),('BOX','BASKET','TIN'),('CHRISTMAS','EASTER'))

def catalogue(path, classes):
    # One representative positive-price observation per stock code; bounded memory.
    items={}; counts=Counter(); customers=Counter()
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        required={'StockCode','resolved_description','Price','Customer ID','classification','source_record_id'}
        if not required<=set(reader.fieldnames or []): raise ValueError('Unexpected retail CSV header')
        for row in reader:
            if row['classification'] not in classes: continue
            code=row['StockCode'].strip(); name=row['resolved_description'].strip(); price=Decimal(row['Price'])
            if row['Customer ID'].strip(): customers[row['Customer ID'].strip()]+=1
            if not code or not name or not price.is_finite() or not Decimal('0.01')<=price<=Decimal('10000'): continue
            counts[code]+=1
            if code not in items: items[code]=(name,price,row['source_record_id'])
    if not items or not customers: raise ValueError('No eligible catalogue or customer patterns')
    return [items[k] for k in sorted(items,key=lambda k:(-counts[k],k))], sorted(customers.values())

def build_commercial(config, branches, items, activity, tax_id):
    t=config['targets']; batch=config['profile']+'-commercial-v1'; seed=config['seed']; n=t['product_categories']
    if n<10 or not branches or not t['suppliers']: raise ValueError('Insufficient master targets')
    categories=[]
    for i in range(1,n+1):
        parent=None if i<=10 else (i-11)%10+1
        name=GROUPS[i-1] if parent is None else f'{GROUPS[parent-1]} / Assortment {(i-11)//10+1}'
        categories.append(dict(category_id=i,category_code=f'CAT-{i:04}',category_name=name,parent_category_id=parent,default_tax_rate_id=tax_id,is_active=True))
    r=rng(seed,'suppliers'); suppliers=[]
    for i in range(1,t['suppliers']+1):
        suppliers.append(dict(supplier_id=i,supplier_code=f'SUP-{i:06}',supplier_name=f'Fictional Supply Company {i:06}',supplier_type=r.choice(['MANUFACTURER','DISTRIBUTOR','WHOLESALER']),email=f'supplier{i}@example.invalid',country_code='GB',onboarding_date='2020-07-01',payment_terms_days=r.choice([30,60]),preferred_currency_code=r.choice(['GBP','GBP','GBP','EUR','USD']),default_lead_time_days=r.randint(3,21),supplier_risk_rating=r.choice(['LOW','MEDIUM','HIGH']),supplier_status='ACTIVE',**provenance('SYNTHETIC',batch)))
    def customers():
        r=rng(seed,'customers')
        for i in range(1,t['customers']+1):
            br=branches[(i-1)%len(branches)]; wholesale=r.random()<config['assumptions']['wholesale_order_share']; freq=r.choice(activity); segment='HIGH_ACTIVITY' if freq>=100 else 'MEDIUM_ACTIVITY' if freq>=20 else 'LOW_ACTIVITY'
            yield dict(customer_id=i,customer_code=f'CUS-{i:09}',customer_type='WHOLESALE' if wholesale else 'RETAIL',customer_name=f'Fictional Customer {i:09}',company_name=f'Fictional Trading Company {i:09}' if wholesale else None,email=f'customer{i}@example.invalid',city=br['city'],region=br['region'],country_code='GB',registration_date='2020-08-01',home_branch_id=int(br['branch_id']),account_manager_id=int(br['manager_id']),customer_segment=segment,credit_limit=rounded(r.randint(1000,20000) if wholesale else 0),credit_limit_currency_code='GBP',payment_terms_days=r.choice([30,60]) if wholesale else 0,preferred_currency_code=r.choice(['GBP','GBP','GBP','EUR','USD']) if wholesale else 'GBP',credit_risk_rating=r.choice(['LOW','MEDIUM','HIGH']) if wholesale else 'UNRATED',customer_status='ACTIVE',**provenance('SYNTHETIC',batch))
    def products():
        r=rng(seed,'products')
        for i in range(1,t['products']+1):
            name,price,source=items[(i-1)%len(items)]; variant=i>len(items); group=next((j+1 for j,words in enumerate(KEYWORDS) if any(w in name.upper() for w in words)),10)
            choices=[c['category_id'] for c in categories if c['parent_category_id']==group] or [group]
            price=rounded(price,4); cost=rounded(price*Decimal(r.randint(40,65))/100,4); wholesale=rounded(price*Decimal('0.80'),4)
            yield dict(product_id=i,sku=f'SKU-{i:09}',product_name=(name[:175]+f' / Variant {i}' if variant else name[:200]),category_id=r.choice(choices),product_description=name,unit_of_measure='UNIT',standard_unit_cost=cost,retail_unit_price=price,wholesale_unit_price=wholesale,price_currency_code='GBP',default_tax_rate_id=tax_id,default_reorder_level=r.randint(10,50),default_reorder_quantity=r.randint(60,200),default_supplier_id=r.randint(1,len(suppliers)),launch_date='2020-09-01',product_status='ACTIVE',**provenance('SYNTHETIC_EXPANSION',batch,'UCI_ONLINE_RETAIL_II',source))
    return {'product_categories':lambda:iter(categories),'suppliers':lambda:iter(suppliers),'customers':customers,'products':products}
