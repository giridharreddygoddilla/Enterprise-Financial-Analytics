"""Validate the live schema export; no database writes or external packages."""
import csv
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
P = ROOT / 'data/data_dictionary/schema_contract.json'
raw = json.loads(P.read_text(encoding='utf-8-sig'))
assert raw['schema'] == 'core' and raw['database'] == 'finance_analytics', 'Wrong database/schema'
tables = raw['tables']
names = [t['table_name'] for t in tables]
assert len(names) == len(set(names)) == raw['table_count'] == 53, 'Expected 53 unique tables'
with (P.parent / 'source_to_target_mapping.csv').open(encoding='utf-8-sig', newline='') as f:
    reader = csv.DictReader(f)
    rows = list(reader)
    candidates = [k for k in reader.fieldnames if {r[k].removeprefix('core.') for r in rows} == set(names)]
assert len(rows) == 53 and candidates, 'Mapping table names do not match live schema'
fields = []
constraints = []
for t in tables:
    cols = t['columns']
    assert len({c['name'] for c in cols}) == len(cols), t['table_name']
    for c in cols:
        assert c['insertable'] == (not c['generated']), c
        fields.append({'table_name':t['table_name'], **c, 'required_input':not c['nullable'] and not c['identity'] and not c['generated'] and c['default_expression'] is None})
    constraints.extend(t['constraints'])
assert sum(c['type']=='p' for c in constraints)==53, 'PK count mismatch'
assert sum(c['type']=='f' for c in constraints)==308, 'FK count mismatch'
assert all(c['validated'] for c in constraints if c['type'] in ('f','c')), 'Unvalidated constraint'
assert sum(bool(c['generated']) for c in fields)==54, 'Generated column count mismatch'
assert sum(bool(c['identity']) for c in fields)==52, 'Identity count mismatch'
out=P.parent/'schema_field_inventory.csv'
with out.open('w',encoding='utf-8',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(fields[0])); w.writeheader(); w.writerows(fields)
report={'validation_pass':True,'tables':len(names),'columns':len(fields),'foreign_keys':308,'generated_columns':54,'identity_columns':52,'required_input_columns':sum(c['required_input'] for c in fields),'field_inventory':str(out.relative_to(ROOT)),'semantic_mapping_complete':False}
(ROOT/'reports').mkdir(exist_ok=True)
(ROOT/'reports/phase09a_schema_validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,indent=2))
