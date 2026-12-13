import json
from pathlib import Path

def load_config(root, profile, tables):
    if profile not in {'development','learning','advanced'}: raise ValueError('Unknown profile')
    c=json.loads((Path(root)/'config'/f'{profile}.json').read_text(encoding='utf-8-sig'))
    if c['profile'] != profile or type(c['seed']) is not int: raise ValueError('Profile or seed mismatch')
    if (c['start_date'],c['end_date'],c['base_currency']) != ('2021-01-01','2025-12-31','GBP'): raise ValueError('Unsupported period or base currency')
    if len(c['currencies'])!=6 or set(c['currencies']) != {'GBP','USD','EUR','CAD','AUD','CHF'}: raise ValueError('Currency mismatch')
    if set(c['targets']) != set(tables) or any(type(v) is not int or v<0 for v in c['targets'].values()): raise ValueError('Invalid targets')
    a=c['assumptions']
    for k in ('wholesale_order_share','return_order_probability','late_credit_payment_probability','foreign_currency_order_probability'):
        if not 0<=a[k]<=1: raise ValueError(k)
    if len(a['monthly_seasonality_weights'])!=12 or any(v<=0 for v in a['monthly_seasonality_weights']): raise ValueError('Seasonality')
    if a['allow_negative_stock'] is not False or a['inventory_method']!='moving_weighted_average': raise ValueError('Inventory policy')
    return c
