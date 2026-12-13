"""Read-only profile portability audit; never runs generators or connects to SQL."""
import argparse, ast, hashlib, json, re, shutil
from pathlib import Path

def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--profile',choices=['learning'],default='learning'); a=p.parse_args(); root=a.root.resolve()
    reports=root/'reports'; scripts=root/'scripts/data_generation'
    cert=reports/'phase09l5t_development_certification.json'; c=json.loads(cert.read_text(encoding='utf-8-sig'))
    if not (c['validation_pass'] and c['development_rehearsal_certified'] and c['loaded_rows']==379015): raise ValueError('Development certification missing or invalid')
    configs={n:json.loads((root/'config'/f'{n}.json').read_text(encoding='utf-8-sig')) for n in ('development','learning','advanced')}
    schema=json.loads((root/'data/data_dictionary/schema_contract.json').read_text(encoding='utf-8-sig')); names={t['table_name'] for t in schema['tables']}
    for n,cfg in configs.items():
        if cfg['profile']!=n or set(cfg['targets'])!=names: raise ValueError('Configuration coverage mismatch: '+n)
    entries=[]; missing=[]
    for i in range(8,93):
        files=sorted(scripts.glob(f'{i:02d}_*.py'))
        if len(files)!=1: missing.append({'stage':i,'files':[x.name for x in files]}); continue
        f=files[0]; src=f.read_text(encoding='utf-8-sig'); tree=ast.parse(src,filename=str(f)); hits=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.Constant) and isinstance(node.value,str) and re.search(r'development|finance_analytics_rehearsal_dev',node.value,re.I):
                hits.append({'line':node.lineno,'literal':node.value[:180]})
        entries.append({'stage':i,'file':f.name,'sha256':digest(f),'development_literal_count':len(hits),'review_locations':sorted(hits,key=lambda x:x['line'])})
    inputs={}
    for n in ('retail_classified.csv','exchange_rates.csv','fx_calendar_lookup.csv'):
        f=root/'data/processed'/n; inputs[n]={'exists':f.is_file(),'bytes':f.stat().st_size if f.is_file() else 0}
    result={'validation_pass':not missing and all(v['bytes']>0 for v in inputs.values()),'profile':a.profile,'development_certificate_sha256':digest(cert),'profile_target_totals':{n:sum(v['targets'].values()) for n,v in configs.items()},'learning_targets':configs['learning']['targets'],'scripts_inspected':len(entries),'stages_needing_manual_portability_review':[e['stage'] for e in entries if e['development_literal_count']],'missing_or_ambiguous_stages':missing,'processed_inputs':inputs,'free_disk_bytes':shutil.disk_usage(root).free,'script_inventory':entries,'learning_generation_ready':False,'database_loaded':False,'scope':'Static AST inventory only; literals are review candidates, not proven defects. No generation, SQL or modification of existing datasets.'}
    out=reports/'phase09l6a_learning_pipeline_audit.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(out)
    print(json.dumps({k:v for k,v in result.items() if k not in ('script_inventory','learning_targets')},indent=2)); print('Report:',out)
    return 0 if result['validation_pass'] else 1

if __name__=='__main__':
    try: raise SystemExit(main())
    except (OSError,ValueError,KeyError,SyntaxError) as e: raise SystemExit('BLOCKED: '+str(e))
