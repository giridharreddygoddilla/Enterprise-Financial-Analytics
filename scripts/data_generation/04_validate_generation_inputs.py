"""Non-destructive input readiness gate. Run from the project repository."""
import csv, json, hashlib, sys
from pathlib import Path
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
ROOT = Path(__file__).resolve().parents[2]
CHECKS = []
def check(name, condition):
    if not condition: raise ValueError(name)
    CHECKS.append(name)
    print('PASS:', name, flush=True)
def load(p): return json.loads((ROOT/p).read_text(encoding='utf-8'))
def rows(p):
    with (ROOT/p).open(encoding='utf-8-sig', newline='') as f: yield from csv.DictReader(f)
def digest(p):
    with (ROOT/p).open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def main():
    manifest={r['source_id']:r for r in rows('data/source_manifest.csv')}
    profile=load('reports/retail_source_profile.json'); clean=load('reports/retail_cleaning_report.json'); fx=load('reports/exchange_rate_validation.json')
    check('Retail raw checksum',digest('data/raw/online_retail_II.xlsx')==manifest['UCI502']['sha256']==profile['sha256']==clean['source_sha256'])
    check('ECB raw checksum',digest('data/raw/ecb_eurofxref_hist.zip')==manifest['ECB_FX']['sha256']==fx['sha256'])
    counts=Counter(); sheets=Counter(); flags=Counter(); ids=set()
    for r in rows('data/processed/retail_classified.csv'):
        ident=r['source_record_id']; sheet=r['source_sheet']; rn=int(r['source_row'])
        if ident in ids or rn<2: raise ValueError('Duplicate or invalid source row ID: '+ident)
        ids.add(ident); counts[r['classification']]+=1; sheets[sheet]+=1; flags.update(filter(None,r['quality_flags'].split('|')))
        if r['classification'] in ('IDENTIFIED_SALE_PATTERN','ANONYMOUS_SALE_PATTERN'):
            if not (Decimal(r['Quantity'])>0 and Decimal(r['Price'])>0 and r['resolved_description'].strip() and r['StockCode'].strip() and r['Invoice'].strip() and r['duplicate_candidate']=='0'): raise ValueError('Invalid candidate sale: '+ident)
    check('Retail row conservation',len(ids)==1067371==profile['total_rows']==clean['total_rows'] and clean['row_conservation_pass'] is True)
    check('Retail classifications match report',dict(counts)==clean['classification_counts'])
    check('Retail worksheet counts match report',dict(sheets)==clean['sheet_counts'])
    check('Retail quality flags match report',dict(flags)==clean['quality_flag_counts'])
    del ids
    currencies={'USD','EUR','CAD','AUD','CHF'}; rates={}; types=Counter()
    for r in rows('data/processed/exchange_rates.csv'):
        k=(r['base_currency_code'],r['effective_date'],r['rate_type']); v=Decimal(r['exchange_rate'])
        if k in rates or k[0] not in currencies or r['quote_currency_code']!='GBP' or not v.is_finite() or v<=0: raise ValueError('Invalid FX rate: '+str(k))
        rates[k]=v; types[k[2]]+=1
    check('FX unique positive GBP rates',len(rates)==7010==fx['total_rates'] and dict(types)==fx['rate_counts'] and fx['validation_pass'] is True)
    start=date(2021,1,1); end=date(2025,12,31)
    expected={(str(start+timedelta(days=i)),c) for i in range((end-start).days+1) for c in currencies}; seen=set()
    for r in rows('data/processed/fx_calendar_lookup.csv'):
        k=(r['transaction_date'],r['currency_code']); obs=r['observation_date']; lag=(date.fromisoformat(k[0])-date.fromisoformat(obs)).days
        if k in seen or not 0<=lag<=7 or rates.get((k[1],obs,'SPOT'))!=Decimal(r['exchange_rate_to_gbp']): raise ValueError('Invalid FX lookup: '+str(k))
        seen.add(k)
    check('FX calendar coverage and SPOT references',seen==expected and len(seen)==9130==fx['calendar_rows'])
    import calendar
    monthly={(c,str(date(y,m,calendar.monthrange(y,m)[1])),t) for c in currencies for y in range(2021,2026) for m in range(1,13) for t in ('MONTHLY_AVERAGE','MONTH_END')}
    check('FX monthly coverage', {k for k in rates if k[2]!='SPOT'}==monthly)
    mapping=list(rows('data/data_dictionary/source_to_target_mapping.csv')); tables={r['target_table'] for r in mapping}
    check('53 unique mapped tables',len(mapping)==len(tables)==53 and all(r['transformation_rule'].strip() for r in mapping))
    fk=list(rows('data/data_dictionary/foreign_key_mapping.csv'))
    check('308 mapped foreign keys',len(fk)==len({r['constraint_name'] for r in fk})==308 and all(r['target_table'] in tables and r['referenced_table'] in tables and r['target_columns'] and r['referenced_columns'] for r in fk))
    volumes=list(rows('data/data_dictionary/table_volume_targets.csv'))
    check('53 unique volume targets',len(volumes)==53 and {r['target_table'] for r in volumes}==tables)
    totals={}
    for name in ('development','learning','advanced'):
        cfg=load('config/'+name+'.json'); targets=cfg['targets']
        check(name+' configuration coverage and volume agreement',cfg['profile']==name and set(targets)==tables and all(type(v) is int and v>=0 for v in targets.values()) and targets=={r['target_table']:int(r[name]) for r in volumes})
        check(name+' period, seed and currencies',cfg['start_date']==str(start) and cfg['end_date']==str(end) and cfg['base_currency']=='GBP' and set(cfg['currencies'])==currencies|{'GBP'} and type(cfg['seed']) is int and targets['exchange_rates']==7010 and targets['fiscal_periods']==60 and targets['currencies']==6)
        totals[name]=sum(targets.values())
    check('Generation rules and dependencies present',all((ROOT/p).is_file() and (ROOT/p).stat().st_size>0 for p in ('documentation/generation_rules.md','requirements.txt','scripts/data_generation/01_profile_retail_source.py','scripts/data_generation/02_clean_retail_source.py','scripts/data_generation/03_prepare_exchange_rates.py')))
    sql=list((ROOT/'sql').rglob('*.sql'))
    check('At least 31 SQL files present',len(sql)>=31)
    return {'volume_targets':totals,'retail_rows':sum(counts.values()),'fx_rates':len(rates),'fx_calendar_rows':len(seen),'mapped_tables':len(tables),'mapped_foreign_keys':len(fk),'sql_files':len(sql),'publication_ready':False,'outstanding':['ECB redistribution terms','Field-level schema mapping and generator implementation','Accounting policy and reconciliation tests','Database runtime and scale tests']}
if __name__=='__main__':
    report={'validation_pass':False}
    try:
        report.update(main()); report['validation_pass']=True
    except Exception as exc:
        report['error']=str(exc); print('FAIL:',exc,file=sys.stderr)
    report['passed_checks']=CHECKS; report['passed_count']=len(CHECKS)
    path=ROOT/'reports/phase08_final_validation.json'; path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
    sys.exit(0 if report['validation_pass'] else 1)
