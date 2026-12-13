"""Build a conservative field-level planning inventory; never generate business rows."""
import csv, json, re, hashlib
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]

def build(root):
    d = root / 'data/data_dictionary'
    raw = (d / 'schema_contract.json').read_bytes()
    schema = json.loads(raw.decode('utf-8-sig'))
    assert schema['schema'] == 'core' and schema['database'] == 'finance_analytics'
    rows = []
    for t in schema['tables']:
        table = t['table_name']
        fk = [x for x in t['constraints'] if x['type']=='f']
        for c in t['columns']:
            n = c['name']; refs = [x['definition'] for x in fk if n in re.search(r'FOREIGN KEY \((.*?)\)', x['definition']).group(1).split(', ')]
            required = not c['nullable'] and not c['identity'] and not c['generated'] and c['default_expression'] is None
            if c['generated']:
                mode, rule, state = 'DATABASE_GENERATED', 'Omit from INSERT/COPY; verify computed result.', 'STRUCTURAL_RULE'
            elif c['identity']:
                mode, rule, state = 'DETERMINISTIC_ID', 'Allocate stable per-table IDs; reset sequence after explicit load.', 'PLANNED'
            elif refs:
                mode, rule, state = 'RELATIONSHIP', 'Resolve from parent/event context; satisfy every listed FK including composite keys.', 'PLANNED'
            elif n in ('created_at','updated_at'):
                mode, rule, state = 'AUDIT', 'Use explicit deterministic audit time or database default; document choice.', 'PLANNED'
            elif n in ('data_origin','source_dataset','source_record_id','generation_batch_id'):
                mode, rule, state = 'PROVENANCE', 'Track actual source lineage; synthetic expansion is not historical observation.', 'PLANNED'
            elif n == 'exchange_rate_to_gbp':
                mode, rule, state = 'FX_LOOKUP', 'GBP=1; otherwise resolve dated GBP-per-currency rate and matching FX ID.', 'PLANNED'
            elif n.endswith(('_amount','_gbp','_balance','_principal')) or n in ('amount','quantity','quantity_change','principal_change','cash_amount','tax_amount','unit_price','unit_cost'):
                mode, rule, state = 'BUSINESS_CALCULATION', 'Derive from event or master policy using Decimal; define exact formula and rounding before implementation.', 'REVIEW_REQUIRED'
            else:
                mode, rule, state = 'DOMAIN_POLICY', 'Define table-specific value, chronology, allowed domain and null/default policy before implementation.', 'REVIEW_REQUIRED'
            rows.append(dict(table_name=table,column_name=n,data_type=c['type'],nullable=c['nullable'],required_input=required,identity=c['identity'],generated=c['generated'],default_expression=c['default_expression'],mode=mode,rule=rule,review_status=state,foreign_keys=' | '.join(refs),trigger_names=' | '.join(x['name'] for x in t['triggers'])))
    counts = dict(tables=len(schema['tables']),columns=len(rows),foreign_keys=sum(x['type']=='f' for t in schema['tables'] for x in t['constraints']),generated_columns=sum(bool(r['generated']) for r in rows),identity_columns=sum(bool(r['identity']) for r in rows),required_input_columns=sum(r['required_input'] for r in rows))
    assert list(counts.values()) == [53,1090,308,54,52,341], counts
    assert len({(r['table_name'],r['column_name']) for r in rows}) == len(rows)
    with (d/'semantic_field_mapping.csv').open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    report=dict(validation_pass=True,**counts,schema_sha256=hashlib.sha256(raw).hexdigest(),semantic_mapping_complete=False,review_required=sum(r['review_status']=='REVIEW_REQUIRED' for r in rows),planned=sum(r['review_status']=='PLANNED' for r in rows),structural_rules=sum(r['review_status']=='STRUCTURAL_RULE' for r in rows))
    (root/'reports').mkdir(exist_ok=True)
    (root/'reports/phase09b_semantic_mapping.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
if __name__=='__main__':
    build(ROOT)
