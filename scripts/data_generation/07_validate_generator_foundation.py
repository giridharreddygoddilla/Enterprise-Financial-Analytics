import json, tempfile
from pathlib import Path
from datetime import date
from generators.common import rng, IDs, rounded, reference, fiscal_period, provenance
from generators.configuration import load_config
from generators.schema_contract import Schema
from generators.fx import FX

def run(root, fixture=False):
    root=Path(root); checks=[]
    def check(name,condition):
        if not condition: raise ValueError(name)
        checks.append(name); print('PASS:',name)
    def rejects(fn):
        try: fn()
        except (ValueError,TypeError,KeyError): return True
        return False
    s=Schema(root/'data/data_dictionary/schema_contract.json'); check('Schema contract',len(s.tables)==53)
    for p,total in [('development',39198),('learning',1574262),('advanced',31210644)]:
        c=load_config(root,p,s.tables); check(p+' configuration',sum(c['targets'].values())==total)
    check('Deterministic randomness',rng(42,'sales').random()==rng(42,'sales').random()!=rng(42,'loans').random())
    ids=IDs(); check('Independent IDs',[ids.next('a'),ids.next('b'),ids.next('a')]==[1,1,2]); check('Reference',reference('SO',1)=='SO-000000001')
    check('Decimal rounding',str(rounded('1.005'))=='1.01' and str(rounded('-1.005'))=='-1.01'); check('Reject float',rejects(lambda:rounded(1.005)))
    check('Fiscal periods',fiscal_period(date(2021,1,1))==1 and fiscal_period(date(2025,12,31))==60)
    check('Provenance',rejects(lambda:provenance('PUBLIC_SOURCE','test')) and provenance('SYNTHETIC','test')['data_origin']=='SYNTHETIC')
    fx=FX(root/'data/processed/fx_calendar_lookup.csv'); check('FX calendar',len(fx.rates)==9130); check('GBP identity rate',fx.lookup(date(2021,1,1),'GBP')[1]==1)
    check('Historical FX lookup',all(fx.lookup(date(2021,1,1),c)[1]>0 for c in ('USD','EUR','CAD','AUD','CHF')))
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/'currencies.csv'; fields=['currency_code','currency_name','currency_symbol']; row=dict(currency_code='GBP',currency_name='Pound sterling',currency_symbol='£')
        check('Streaming CSV',s.write_csv('currencies',path,fields,iter([row]))==1 and 'GBP' in path.read_text(encoding='utf-8'))
        check('Missing required field rejected',rejects(lambda:s.columns('currencies',['currency_code'])))
        t,c=next((t['table_name'],c['name']) for t in s.tables.values() for c in t['columns'] if c['generated']); check('Generated field rejected',rejects(lambda:s.columns(t,[c])))
        before=path.read_bytes(); check('Atomic failure preserves file',rejects(lambda:s.write_csv('currencies',path,fields,[dict(row,currency_name=None)])) and path.read_bytes()==before)
    report=dict(validation_pass=True,passed_count=len(checks),passed_checks=checks,business_rows_generated=0,semantic_mapping_complete=False,fixture_test=fixture)
    (root/'reports').mkdir(exist_ok=True); (root/'reports/phase09c_foundation_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
if __name__=='__main__': run(Path(__file__).resolve().parents[2])
