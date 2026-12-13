"""Read-only FX readiness gate and historical rate coverage audit."""
import argparse,csv,json,hashlib,os,time
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal
from collections import Counter

def require(ok,msg):
    if not ok: raise ValueError(msg)
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def save(p,r):
    t=p.with_suffix('.tmp');t.write_text(json.dumps(r,indent=2),encoding='utf-8')
    for i in range(10):
        try: os.replace(t,p);return
        except PermissionError as e:
            if getattr(e,'winerror',None) not in (5,32,33) or i==9: raise
            time.sleep(min(.5*2**i,5))
def audit_rates(rows,dates):
    rates={}
    for x in rows:
        if x['rate_type']!='SPOT' or x['quote_currency_code']!='GBP': continue
        k=(x['base_currency_code'],date.fromisoformat(x['effective_date']))
        require(k not in rates and Decimal(x['exchange_rate']).is_finite() and Decimal(x['exchange_rate'])>0,'Invalid spot rate')
        rates[k]=x
    result={}
    for c in ('EUR','USD'):
        ages=[]
        for d in dates:
            for age in range(8):
                if (c,d-timedelta(days=age)) in rates: ages.append(age);break
            else: raise ValueError(f'Missing {c} spot rate for {d}')
        result[c]={'dates_covered':len(ages),'maximum_rate_age_days':max(ages)}
    return result

def main(root):
    reports=root/'reports';lock=reports/'.generation_development.lock';fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(fd)
    out=reports/'phase09l4a_development_fx_readiness.json';r={'validation_pass':False,'profile':'development','fx_integration_complete':False,'database_loaded':False,'calibration_applied':False}
    try:
        g=load(reports/'phase09l3b_development_capital_integration.json');w=(root/g['workspace']).resolve();require(w.parent==(root/'data/calibration/development').resolve() and w.name.startswith('capital_workspace_'),'Invalid workspace')
        require(g['validation_pass'] is True and g['capital_integration_complete'] is True and g==load(w/'reports/capital_integration_report.json'),'Invalid capital evidence')
        require(all(Decimal(v)>=10000 for v in g['minimum_bank_balances_gbp'].values()),'Reserve breach')
        m=w/'data/generated/development/canonical_dataset_manifest.json';require(digest(m)==g['manifest_sha256'],'Manifest mismatch');tables={t['table']:t for t in load(m)['tables']};require(len(tables)==53,'Unexpected table count')
        hashes={}
        for name,t in tables.items():
            p=(w/t['path']).resolve();require(p.is_relative_to(w) and digest(p)==t['sha256'],'Invalid table '+name);hashes[p]=t['sha256']
        def table(n): return read(w/tables[n]['path'])
        cfg=load(w/'config/development.json');start=date.fromisoformat(cfg['start_date']);end=date.fromisoformat(cfg['end_date']);dates=[start+timedelta(days=i) for i in range((end-start).days+1)]
        coverage=audit_rates(table('exchange_rates'),dates)
        counts={n:dict(Counter(x['currency_code'] for x in table(n))) for n in ('sales_orders','purchase_orders','customer_invoices','supplier_invoices','customer_payments','supplier_payments','bank_accounts','bank_transactions')}
        require(all(set(v)=={'GBP'} for v in counts.values()),'Expected GBP-only baseline')
        r.update(validation_pass=True,workspace=str(w.relative_to(root)),manifest_sha256=digest(m),tables_verified=len(tables),rate_coverage=coverage,currency_counts=counts,proposed_order_counts={n:round(sum(counts[n].values())*.12) for n in ('sales_orders','purchase_orders')},target_share_pct=12,active_inputs_unchanged=True,scope='Read-only baseline and historical spot-rate coverage audit; no FX transactions generated')
        require(all(digest(p)==h for p,h in hashes.items()) and digest(m)==g['manifest_sha256'],'Baseline changed during audit')
    except Exception as e:
        r.update(validation_pass=False,error=str(e));raise
    finally:
        try: save(out,r);print(json.dumps(r,indent=2))
        finally: lock.unlink()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--profile',choices=['development'],default='development');p.parse_args();main(Path(__file__).resolve().parents[2])
