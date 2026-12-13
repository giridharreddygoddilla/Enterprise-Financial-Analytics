import argparse,json,hashlib,tempfile,os
from pathlib import Path
from decimal import Decimal
from generators.configuration import load_config
from generators.schema_contract import Schema
from generators.chart_of_accounts import build_accounts,balanced_lines

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def main(root,profile):
    schema=Schema(root/'data/data_dictionary/schema_contract.json'); config=load_config(root,profile,schema.tables)
    base=root/'data/generated'/profile; out=base/'accounting_foundation'
    if out.exists(): raise FileExistsError(out)
    dependencies={}
    for folder,names in [('reference','currencies exchange_rates tax_rates fiscal_periods payment_methods'),('organisation','branches departments employees warehouses'),('commercial','customers suppliers product_categories products')]:
        p=base/folder/'manifest.json'; m=json.loads(p.read_text(encoding='utf-8'))
        if not m['validation_pass'] or m['profile']!=profile or set(m['sha256'])!=set(names.split()): raise ValueError('Invalid manifest '+folder)
        for n,h in m['sha256'].items():
            if digest(p.parent/f'{n}.csv')!=h: raise ValueError('Checksum mismatch '+n)
        dependencies[folder]=digest(p)
        for key,dep in [('reference_manifest_sha256','reference'),('organisation_manifest_sha256','organisation')]:
            if dep in dependencies and dep!=folder and m.get(key)!=dependencies[dep]: raise ValueError('Dependency chain mismatch')
    rows=build_accounts(config)
    if rows!=build_accounts(config): raise ValueError('Non deterministic')
    ids={r['account_id']:r for r in rows}
    for r in rows:
        p=r['parent_account_id']
        if p is not None and (p>=r['account_id'] or ids[p]['account_type']!=r['account_type'] or ids[p]['is_postable']): raise ValueError('Invalid hierarchy')
    balanced_lines([('1100-0001',Decimal('100'))],[('3100',Decimal('100'))],rows)
    for d,c in [([('1100',Decimal('100'))],[('3100',Decimal('100'))]),([('1100-0001',Decimal('99'))],[('3100',Decimal('100'))])]:
        try: balanced_lines(d,c,rows)
        except ValueError: pass
        else: raise ValueError('Invalid journal accepted')
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage=Path(tmp)/'accounting_foundation'; stage.mkdir(); p=stage/'accounts.csv'
        count=schema.write_csv('accounts',p,list(rows[0]),rows)
        if count!=config['targets']['accounts']: raise ValueError('Target mismatch')
        report=dict(validation_pass=True,profile=profile,tables=1,rows={'accounts':count},total_rows=count,postable_accounts=sum(r['is_postable'] for r in rows),reserved_accounts=sum(not r['is_active'] for r in rows),sha256={'accounts':digest(p)},upstream_manifest_sha256=dependencies,posting_primitive_tests=3,database_loaded=False,semantic_mapping_complete=False)
        (stage/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); os.rename(stage,out)
    (root/'reports'/f'phase09e1_{profile}_accounting_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--profile',choices=['development','learning','advanced'],default='development'); main(Path(__file__).resolve().parents[2],p.parse_args().profile)
