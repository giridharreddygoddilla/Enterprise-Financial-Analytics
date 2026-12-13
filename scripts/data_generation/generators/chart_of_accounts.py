from decimal import Decimal

# code, name, type, normal balance override
BASE = '''1100|Cash and bank|ASSET
1200|Trade receivables|ASSET
1250|Allowance for doubtful debts|ASSET|CREDIT
1300|Inventory|ASSET
1400|Recoverable VAT|ASSET
1500|Prepayments|ASSET
1510|Supplier advances|ASSET
1600|Property plant and equipment|ASSET
1610|Capital work in progress|ASSET
1700|Accumulated depreciation|ASSET|CREDIT
1710|Accumulated impairment|ASSET|CREDIT
1800|Cash in transit|ASSET
2100|Trade payables|LIABILITY
2200|VAT payable|LIABILITY
2300|Accruals|LIABILITY
2400|Customer advances|LIABILITY
2500|Goods received not invoiced|LIABILITY
2600|Short term debt|LIABILITY
2700|Long term debt|LIABILITY
2800|Interest payable|LIABILITY
2900|Corporation tax payable|LIABILITY
3100|Share capital|EQUITY
3200|Retained earnings|EQUITY
3300|Reserves|EQUITY
4100|Retail sales|REVENUE
4200|Wholesale sales|REVENUE
4300|Service revenue|REVENUE
4400|Sales returns|REVENUE|DEBIT
4500|Shipping revenue|REVENUE
5100|Cost of goods sold|EXPENSE
5200|Inventory write offs|EXPENSE
5300|Purchase price variance|EXPENSE
6100|Personnel expense|EXPENSE
6200|Rent|EXPENSE
6300|Marketing|EXPENSE
6400|Technology|EXPENSE
6500|Logistics|EXPENSE
6600|Administration|EXPENSE
6700|Bad debt expense|EXPENSE
6800|Depreciation|EXPENSE
6900|Impairment expense|EXPENSE
7100|Interest income|REVENUE
7200|Interest expense|EXPENSE
7300|FX gain|REVENUE
7400|FX loss|EXPENSE
7500|Asset disposal gain|REVENUE
7600|Asset disposal loss|EXPENSE
7700|Bank fees|EXPENSE
8100|Corporation tax expense|EXPENSE'''
CONTROL={'1200','1300','1400','1600','1700','1710','2100','2200','2400','2500','2600','2700','2800','1510'}

def build_accounts(config):
    rows=[]; ids={}
    def add(code,name,typ,parent=None,normal=None,post=True,control=False):
        if code in ids: raise ValueError('Duplicate account code')
        ids[code]=len(rows)+1
        rows.append(dict(account_id=ids[code],account_code=code,account_name=name,account_type=typ,account_category=typ,parent_account_id=ids[parent] if parent else None,normal_balance=normal or ('DEBIT' if typ in ('ASSET','EXPENSE') else 'CREDIT'),financial_statement='BALANCE_SHEET' if typ in ('ASSET','LIABILITY','EQUITY') else 'PROFIT_AND_LOSS',reporting_group=name if not parent else next(r['account_name'] for r in rows if r['account_code']==parent),is_control_account=control,is_postable=post,is_active=True,display_order=len(rows)+1))
    roots={'ASSET':'1000','LIABILITY':'2000','EQUITY':'3000','REVENUE':'4000','EXPENSE':'5000'}
    for typ,code in roots.items(): add(code,typ.title(),typ,post=False)
    for line in BASE.splitlines():
        code,name,typ,*normal=line.split('|'); add(code,name,typ,roots[typ],normal[0] if normal else None,post=code!='1100',control=code in CONTROL)
    for i in range(1,config['targets']['bank_accounts']+1): add(f'1100-{i:04}',f'Bank account {i:04}','ASSET','1100',control=True)
    # Reserve inactive non-posting slots to retain configured chart size without inventing activity.
    remaining=config['targets']['accounts']-len(rows)
    if remaining<0: raise ValueError('Account target below required chart size')
    for i in range(1,remaining+1):
        add(f'9000-{i:04}',f'Reserved account slot {i:04}','EXPENSE','5000',post=False); rows[-1]['is_active']=False
    return rows

def balanced_lines(debits,credits,accounts):
    """GBP-only posting primitive; callers supply event-specific amounts and dimensions."""
    lookup={r['account_code']:r for r in accounts}; result=[]
    for side,items in [('debit',debits),('credit',credits)]:
        for code,amount in items:
            a=lookup[code]
            if not a['is_active'] or not a['is_postable']: raise ValueError('Non-postable account '+code)
            if not isinstance(amount,Decimal) or not amount.is_finite() or amount<=0 or amount!=amount.quantize(Decimal('.01')) or amount>=Decimal('1e16'): raise ValueError('Invalid GBP amount')
            result.append(dict(account_id=a['account_id'],line_number=len(result)+1,currency_code='GBP',exchange_rate_to_gbp=Decimal(1),debit_amount=amount if side=='debit' else Decimal(0),credit_amount=amount if side=='credit' else Decimal(0),debit_amount_gbp=amount if side=='debit' else Decimal(0),credit_amount_gbp=amount if side=='credit' else Decimal(0)))
    if not debits or not credits or sum(r['debit_amount_gbp'] for r in result)!=sum(r['credit_amount_gbp'] for r in result): raise ValueError('Unbalanced journal')
    return result
