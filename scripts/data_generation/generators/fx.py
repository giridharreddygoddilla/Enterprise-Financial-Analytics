import csv
from datetime import date
from .common import decimal

class FX:
    def __init__(self,path):
        self.rates={}
        with open(path,encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                day=date.fromisoformat(r['transaction_date']); obs=date.fromisoformat(r['observation_date']); currency=r['currency_code']; rate=decimal(r['exchange_rate_to_gbp']); key=(day,currency)
                if key in self.rates or not 0<rate or not 0<=(day-obs).days<=7 or currency not in {'USD','EUR','CAD','AUD','CHF'}: raise ValueError('Invalid FX calendar')
                self.rates[key]=(obs,rate)
        if len(self.rates)!=9130: raise ValueError('FX calendar size mismatch')
    def lookup(self,day,currency):
        if not date(2021,1,1)<=day<=date(2025,12,31): raise ValueError('FX date outside range')
        return (None,decimal(1)) if currency=='GBP' else self.rates[day,currency]
