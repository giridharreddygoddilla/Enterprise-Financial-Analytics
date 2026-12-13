import argparse,csv,hashlib,json,os,tempfile
from decimal import Decimal
from pathlib import Path
from generators.configuration import load_config
from generators.schema_contract import Schema
from generators.commercial_master_data import catalogue,build_commercial

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def verify(folder,profile,names):
    m=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    if not m['validation_pass'] or m['profile']!=profile or set(m['sha256'])!=set(names): raise ValueError('Invalid upstream manifest')
    for n in names:
        if digest(folder/f'{n}.csv')!=m['sha256'][n]: raise ValueError('Upstream checksum mismatch: '+n)
    return m
def read(p):
    with p.open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json'); config=load_config(root,profile,schema.tables)
    base=root/'data/generated'/profile; ref=base/'reference'; org=base/'organisation'; out=base/'commercial'
    if out.exists(): raise FileExistsError(f'{out} already exists; archive before regenerating')
    verify(ref,profile,['currencies','exchange_rates','tax_rates','fiscal_periods','payment_methods']); m=verify(org,profile,['branches','departments','employees','warehouses'])
    if m['reference_manifest_sha256']!=digest(ref/'manifest.json'): raise ValueError('Reference dependency mismatch')
    branches=read(org/'branches.csv'); employees={r['employee_id']:r for r in read(org/'employees.csv')}
    if any(b['manager_id'] not in employees or employees[b['manager_id']]['branch_id']!=b['branch_id'] for b in branches): raise ValueError('Invalid branch manager')
    tax=[r for r in read(ref/'tax_rates.csv') if r['tax_code']=='VAT_STANDARD' and Decimal(r['tax_rate'])==20]
    if len(tax)!=1: raise ValueError('Standard VAT missing')
    source=root/'data/processed/retail_classified.csv'; source_hash=digest(source); items,activity=catalogue(source,config['assumptions']['source_sale_classes'])
    if digest(source)!=source_hash: raise ValueError('Source changed during scan')
    tables=build_commercial(config,branches,items,activity,int(tax[0]['tax_rate_id'])); counts={}; hashes={}
    from itertools import chain
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'commercial'; stage.mkdir()
        for name,factory in tables.items():
            rows=iter(factory()); first=next(rows); p=stage/f'{name}.csv'; counts[name]=schema.write_csv(name,p,list(first),chain([first],rows)); hashes[name]=digest(p)
            if counts[name]!=config['targets'][name]: raise ValueError('Target mismatch '+name)
            # Independent replay, byte-for-byte comparison without holding all rows.
            replay=Path(tmp)/'replay.csv'; schema.write_csv(name,replay,list(first),factory())
            if digest(replay)!=hashes[name]: raise ValueError('Non-deterministic output '+name)
        report=dict(validation_pass=True,profile=profile,tables=4,rows=counts,total_rows=sum(counts.values()),sha256=hashes,reference_manifest_sha256=digest(ref/'manifest.json'),organisation_manifest_sha256=digest(org/'manifest.json'),retail_source_sha256=source_hash,eligible_catalogue_codes=len(items),synthetic_product_variants=max(0,config['targets']['products']-len(items)),customer_activity_patterns=len(activity),deterministic=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); os.rename(stage,out)
    p=root/'reports'/f'phase09d3_{profile}_commercial_validation.json'; p.parent.mkdir(exist_ok=True); p.write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development','learning','advanced'],default='development'); main(Path(__file__).resolve().parents[2],p.parse_args().profile)
