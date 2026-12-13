"""Reference records for the fictional UK retail enterprise."""
import csv
from datetime import date, timedelta
from decimal import Decimal
from collections import Counter
from pathlib import Path


def build_reference(root, config):
    start=date.fromisoformat(config['start_date']); end=date.fromisoformat(config['end_date'])
    currencies=[dict(currency_code=c,currency_name=n,currency_symbol=s,decimal_places=2,is_active=True) for c,n,s in [('GBP','Pound sterling','£'),('USD','US dollar','$'),('EUR','Euro','€'),('CAD','Canadian dollar','C$'),('AUD','Australian dollar','A$'),('CHF','Swiss franc','CHF')]]
    rates=[]; keys=set(); spot={}
    with (Path(root)/'data/processed/exchange_rates.csv').open(encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            c=r['base_currency_code']; d=date.fromisoformat(r['effective_date']); kind=r['rate_type']; v=Decimal(r['exchange_rate']); key=(c,d,kind)
            if c not in set(config['currencies'])-{'GBP'} or r['quote_currency_code']!='GBP' or kind not in {'SPOT','MONTHLY_AVERAGE','MONTH_END'} or not v.is_finite() or v<=0 or v>=Decimal('10000000000') or v.as_tuple().exponent < -8 or not start-timedelta(days=7)<=d<=end or key in keys: raise ValueError(f'Invalid FX row {key}')
            keys.add(key); rates.append(dict(base_currency_code=c,quote_currency_code='GBP',effective_date=d,rate_type=kind,exchange_rate=v,rate_source=r['rate_source']))
    rates.sort(key=lambda r:(r['effective_date'],r['base_currency_code'],r['rate_type']))
    for i,r in enumerate(rates,1):
        r['exchange_rate_id']=i
        if r['rate_type']=='SPOT': spot[r['base_currency_code'],r['effective_date']]=r['exchange_rate']
    seen=set()
    with (Path(root)/'data/processed/fx_calendar_lookup.csv').open(encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            d=date.fromisoformat(r['transaction_date']); obs=date.fromisoformat(r['observation_date']); c=r['currency_code']; key=(d,c)
            if key in seen or not start<=d<=end or not 0<=(d-obs).days<=7 or (c,obs) not in spot or spot[c,obs]!=Decimal(r['exchange_rate_to_gbp']) or any((c,obs+timedelta(days=i)) in spot for i in range(1,(d-obs).days+1)): raise ValueError(f'Invalid FX calendar {key}')
            seen.add(key)
    if len(seen)!=((end-start).days+1)*5: raise ValueError('Incomplete FX calendar')
    tax=[dict(tax_rate_id=i,tax_code=code,tax_name=name,tax_type='VAT',jurisdiction_code='GB',tax_rate=Decimal(value),tax_treatment=treatment,effective_from=start,effective_to=None,is_active=True) for i,(code,name,value,treatment) in enumerate([('VAT_STANDARD','UK standard VAT','20','STANDARD'),('VAT_REDUCED','UK reduced VAT','5','REDUCED'),('VAT_ZERO','UK zero-rated VAT','0','ZERO_RATED'),('VAT_EXEMPT','UK VAT exempt','0','EXEMPT')],1)]
    periods=[]; d=start
    while d<=end:
        nxt=date(d.year+int(d.month==12),d.month%12+1,1)
        periods.append(dict(fiscal_period_id=len(periods)+1,fiscal_year=d.year,period_number=d.month,period_name=d.strftime('%Y-%m'),start_date=d,end_date=nxt-timedelta(days=1),period_status='OPEN',closed_at=None,closed_by_employee_id=None)); d=nxt
    methods=[dict(payment_method_id=i,method_code=code,method_name=name,method_category=code,is_electronic=electronic,requires_bank_account=bank,is_active=True) for i,(code,name,electronic,bank) in enumerate([('CASH','Cash',False,False),('CARD','Card',True,True),('BANK_TRANSFER','Bank transfer',True,True),('DIRECT_DEBIT','Direct debit',True,True)],1)]
    tables=dict(currencies=currencies,exchange_rates=rates,tax_rates=tax,fiscal_periods=periods,payment_methods=methods)
    for t,rows in tables.items():
        if len(rows)!=config['targets'][t]: raise ValueError(f'{t}: target mismatch {len(rows)}')
    return tables
