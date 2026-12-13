import argparse, csv, hashlib, json, os, tempfile
from pathlib import Path
from generators.configuration import load_config
from generators.schema_contract import Schema
from generators.organisational_data import build_organisation, validate_organisation

def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()

def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json'); config=load_config(root,profile,schema.tables)
    base=root/'data/generated'/profile; ref=base/'reference'; manifest=json.loads((ref/'manifest.json').read_text(encoding='utf-8'))
    expected={'currencies','exchange_rates','tax_rates','fiscal_periods','payment_methods'}
    if not manifest['validation_pass'] or manifest['profile']!=profile or set(manifest['sha256'])!=expected: raise ValueError('Invalid reference manifest')
    for name in expected:
        if digest(ref/f'{name}.csv')!=manifest['sha256'][name]: raise ValueError('Reference checksum mismatch: '+name)
    with (ref/'currencies.csv').open(encoding='utf-8',newline='') as f:
        if {r['currency_code'] for r in csv.DictReader(f)}!=set(config['currencies']): raise ValueError('Currency mismatch')
    tables=build_organisation(config); validate_organisation(tables,config)
    if tables!=build_organisation(config): raise ValueError('Non-deterministic generation')
    out=base/'organisation'
    if out.exists(): raise FileExistsError(f'{out} already exists; archive before regenerating')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'organisation'; stage.mkdir(); counts={}; hashes={}
        for name,rows in tables.items():
            p=stage/f'{name}.csv'; counts[name]=schema.write_csv(name,p,list(rows[0]),rows); hashes[name]=digest(p)
        report=dict(validation_pass=True,profile=profile,tables=4,rows=counts,total_rows=sum(counts.values()),sha256=hashes,reference_manifest_sha256=digest(ref/'manifest.json'),hierarchies_validated=True,deterministic=True,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); os.rename(stage,out)
    p=root/'reports'/f'phase09d2_{profile}_organisation_validation.json'; p.parent.mkdir(exist_ok=True); p.write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development','learning','advanced'],default='development'); main(Path(__file__).resolve().parents[2],p.parse_args().profile)
