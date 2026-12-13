"""Compare an archived generation with the current generation without modifying either."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inventory(base):
    require(base.is_dir(), f'Missing directory: {base}')
    return {p.relative_to(base).as_posix(): digest(p) for p in sorted(base.rglob('*')) if p.is_file()}


def verify(root, profile, report_dir):
    base = root / 'data/generated' / profile
    files = inventory(base)
    mp = base / 'canonical_dataset_manifest.json'
    m = read(mp)
    require(m['validation_pass'] is True and m['profile'] == profile, 'Invalid canonical manifest')
    require(len(m['tables']) == m['table_count'] == 53, 'Table coverage mismatch')
    require(len({t['table'] for t in m['tables']}) == 53, 'Duplicate table')
    total = 0
    for t in m['tables'] + m['superseded_files']:
        p = root / t['path']
        rel = p.resolve().relative_to(base.resolve()).as_posix()
        require(files.get(rel) == t['sha256'], f'Checksum mismatch: {p}')
        with p.open(encoding='utf-8', newline='') as f:
            reader = csv.reader(f, strict=True)
            header = next(reader)
            require(header == t.get('columns', header), f'Header mismatch: {p}')
            count = 0
            for row in reader:
                require(len(row) == len(header), f'Row width mismatch: {p}')
                count += 1
        require(count == t['rows'], f'Row count mismatch: {p}')
        if 'columns' in t:
            total += count
    require(total == m['total_rows'], 'Total row count mismatch')
    require(len(m['upstream_manifest_sha256']) == 23, 'Upstream manifest count mismatch')
    for folder, h in m['upstream_manifest_sha256'].items():
        require(files.get(folder + '/manifest.json') == h, f'Upstream manifest mismatch: {folder}')
    final = read(report_dir / f'phase09j5_{profile}_integrated_validation.json')
    require(final['validation_pass'] is True and final['profile'] == profile, 'Invalid final validation')
    require(final['manifest_sha256'] == digest(mp), 'Final manifest fingerprint mismatch')
    require(final['total_rows'] == total and final['table_count'] == 53, 'Final report count mismatch')
    require(len(final['financial_statements_gbp']) == 17, 'Financial control count mismatch')
    require(digest(report_dir / f'phase09j3_{profile}_financial_subledger_validation.json') == m['financial_validation_sha256'], 'Subledger report fingerprint mismatch')
    return files, m, final


def compare(root, profile, run_id):
    require(re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{8}', run_id), 'Invalid run ID')
    archive = root / 'data/generated_archive' / profile / run_id
    run = read(root / 'reports/pipeline_runs' / profile / run_id / 'pipeline_report.json')
    require(run['status'] == 'PASS' and run['validation_pass'] is True and run['profile'] == profile and run['run_id'] == run_id and run['stages_passed'] == 26, 'Pipeline run not successful')
    old, om, of = verify(archive, profile, archive / 'reports')
    new, nm, nf = verify(root, profile, root / 'reports')
    require(run['manifest_sha256'] == nf['manifest_sha256'], 'Current dataset differs from selected run')
    require(digest(root / 'data/data_dictionary/schema_contract.json') == nm['schema_sha256'], 'Current schema fingerprint mismatch')
    missing = sorted(old.keys() - new.keys())
    additional = sorted(new.keys() - old.keys())
    changed = sorted(k for k in old.keys() & new.keys() if old[k] != new[k])
    reports = []
    # Import the actual runner's stage report names, not execution logs.
    import importlib
    stages = importlib.import_module('34_run_generation_pipeline').STAGES
    for _, template in stages:
        name = template.format(profile=profile)
        a, b = archive / 'reports' / name, root / 'reports' / name
        if not a.is_file() or not b.is_file() or digest(a) != digest(b):
            reports.append(name)
    financial = of['financial_statements_gbp'] == nf['financial_statements_gbp'] == run['financial_statements_gbp']
    passed = not (missing or additional or changed or reports) and financial and om == nm
    return dict(validation_pass=passed, profile=profile, run_id=run_id, table_count=nm['table_count'], total_rows=nm['total_rows'], baseline_files=len(old), current_files=len(new), identical_files=sum(old[k]==new[k] for k in old.keys() & new.keys()), canonical_csvs=len(nm['tables']), upstream_manifests=len(nm['upstream_manifest_sha256']), superseded_csvs=len(nm['superseded_files']), stage_reports_compared=len(stages), financial_controls_identical=financial, missing_files=missing, additional_files=additional, changed_files=changed, changed_or_missing_stage_reports=reports, manifest_sha256=nf['manifest_sha256'], database_loaded=False, semantic_mapping_complete=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=['development','learning','advanced'], default='development')
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    try:
        require(not (root / 'reports' / f'.generation_{args.profile}.lock').exists(), 'Generation in progress or stale lock')
        result = compare(root, args.profile, args.run_id)
    except Exception as exc:
        result = dict(validation_pass=False, profile=args.profile, run_id=args.run_id, error=str(exc))
    out = root / 'reports' / f'phase09k2_{args.profile}_reproducibility_validation.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=out.parent, delete=False) as f:
        json.dump(result, f, indent=2)
        tmp = Path(f.name)
    os.replace(tmp, out)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['validation_pass'] else 1)


if __name__ == '__main__':
    main()
