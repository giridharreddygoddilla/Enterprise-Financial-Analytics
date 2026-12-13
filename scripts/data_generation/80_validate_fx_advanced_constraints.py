"""Audit four deferred constraints without database writes."""
import argparse, csv, json, hashlib
from pathlib import Path
from collections import Counter, defaultdict
from decimal import Decimal
from datetime import date

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def num(r,k): return Decimal(r[k])
def yes(v): return v.lower() in ('true','t','1')
def audit(data):
    errors=Counter(); checks=Counter(); examples=[]
    def check(name,ok,key):
        checks[name]+=1
        if not ok:
            errors[name]+=1
            if len(examples)<100: examples.append(dict(control=name,key=str(key)))
    def intervals(table,name,group,start,end):
        groups=defaultdict(list)
        for r in data[table]:
            a=date.fromisoformat(r[start]); b=date.fromisoformat(r[end]) if r[end] else date.max
            groups[tuple(r[k] for k in group)].append((a,b))
        for key,rows in groups.items():
            last=None
            for a,b in sorted(rows):
                check(name,a<=b and (last is None or a>last),(key,a,b))
                last=b if last is None else max(last,b)
    intervals('fiscal_periods','excl_fiscal_periods_dates',(),'start_date','end_date')
    intervals('tax_rates','excl_tax_rates_effective_period',('tax_code','jurisdiction_code'),'effective_from','effective_to')
    seen=set()
    for r in data['budgets']:
        key=tuple(int(r[k]) if r[k] else None for k in ('budget_version_id','fiscal_period_id','account_id','branch_id','department_id'))
        check('uq_budgets_grain',key not in seen,key); seen.add(key)
    seen=set(); checks['uq_budget_versions_baseline']=0
    for r in data['budget_versions']:
        if yes(r['is_baseline']) and r['budget_status']=='APPROVED':
            key=int(r['fiscal_year']); check('uq_budget_versions_baseline',key not in seen,key); seen.add(key)
    return dict(validation_pass=not errors,checks=dict(checks),error_counts=dict(errors),error_examples=examples,table_rows={k:len(v) for k,v in data.items()})

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--profile',choices=['development'],default='development'); args=ap.parse_args(); root=Path(__file__).resolve().parents[2]; reports=root/'reports'; gate=load(reports/'phase09l5a_development_fx_canonical_dataset.json'); prior=load(reports/'phase09l5g_development_fx_operational_controls.json'); w=(root/gate['plan_path']).resolve(); mp=(root/gate['canonical_manifest_path']).resolve(); sha=digest(mp)
    require(mp.is_relative_to(w) and gate['validation_pass'] and gate==load(w/'manifest.json') and prior['validation_pass'] and sha==gate['canonical_manifest_sha256']==prior['canonical_manifest_sha256'],'Upstream gate failed')
    m=load(mp); sp=root/'data/data_dictionary/schema_contract.json'; require(digest(sp)==m['schema_sha256'],'Schema drift'); hashes={mp:sha,sp:digest(sp)}; data={}; needed=set('fiscal_periods tax_rates budgets budget_versions'.split())
    for t in m['tables']:
        n=t['table']; path=(w/t['path']).resolve(); require(path.is_relative_to(w) and digest(path)==t['sha256'],'Checksum '+n); hashes[path]=t['sha256']
        if n not in needed: continue
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True); require(reader.fieldnames==t['columns'],'Header '+n); rows=[{k:('' if v==r'\N' else v) for k,v in r.items()} for r in reader]; require(len(rows)==t['rows'],'Row count '+n); data[n]=rows
    require(set(data)==needed,'Missing tables'); result=audit(data); require(all(digest(p)==v for p,v in hashes.items()),'Input drift'); result.update(profile=args.profile,canonical_manifest_sha256=sha,database_loaded=False,load_ready=False,scope='Offline audit of two inclusive date exclusions, NULLS NOT DISTINCT budget grain and partial approved baseline uniqueness; no live index or trigger certification.')
    out=reports/'phase09l5h_development_fx_advanced_constraints.json'; temp=out.with_suffix('.tmp'); temp.write_text(json.dumps(result,indent=2),encoding='utf-8'); temp.replace(out); print(json.dumps(result,indent=2)); require(result['validation_pass'],'Advanced constraint violations; review before loading')
if __name__=='__main__': main()
