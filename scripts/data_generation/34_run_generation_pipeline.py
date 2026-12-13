"""Run the existing Phase 9 generators without overwriting prior datasets."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

STAGES = [('08_generate_reference_data.py', 'phase09d1_{profile}_reference_validation.json'), ('09_generate_organisational_data.py', 'phase09d2_{profile}_organisation_validation.json'), ('10_generate_commercial_data.py', 'phase09d3_{profile}_commercial_validation.json'), ('11_generate_accounting_foundation.py', 'phase09e1_{profile}_accounting_validation.json'), ('12_generate_opening_balances.py', 'phase09e2_{profile}_opening_validation.json'), ('13_generate_procurement.py', 'phase09e3_{profile}_procurement_validation.json'), ('14_generate_sales.py', 'phase09e4_{profile}_sales_validation.json'), ('15_generate_inventory.py', 'phase09e5_{profile}_inventory_validation.json'), ('16_generate_customer_invoices.py', 'phase09f1_{profile}_customer_invoices_validation.json'), ('17_generate_customer_payments.py', 'phase09f2_{profile}_customer_payments_validation.json'), ('18_generate_supplier_invoices.py', 'phase09f3_{profile}_supplier_invoices_validation.json'), ('19_generate_supplier_payments.py', 'phase09f4_{profile}_supplier_payments_validation.json'), ('20_generate_credit_notes_refunds.py', 'phase09f5_{profile}_credit_notes_refunds_validation.json'), ('21_generate_expenses.py', 'phase09g1_{profile}_expenses_validation.json'), ('22_generate_bank_transactions.py', 'phase09g2_{profile}_bank_transactions_validation.json'), ('23_generate_bank_transfers.py', 'phase09g3_{profile}_bank_transfers_validation.json'), ('24_generate_bank_reconciliations.py', 'phase09g4_{profile}_bank_reconciliations_validation.json'), ('25_generate_fixed_assets.py', 'phase09h1_{profile}_fixed_assets_validation.json'), ('26_generate_loans.py', 'phase09h2_{profile}_loans_validation.json'), ('27_generate_general_ledger.py', 'phase09i1_{profile}_general_ledger_validation.json'), ('28_generate_budgets.py', 'phase09i2_{profile}_budgets_validation.json'), ('29_integrate_bank_transactions.py', 'phase09j1_{profile}_integrated_bank_transactions_validation.json'), ('30_integrate_bank_reconciliations.py', 'phase09j2_{profile}_integrated_bank_reconciliations_validation.json'), ('31_reconcile_financial_subledgers.py', 'phase09j3_{profile}_financial_subledger_validation.json'), ('32_build_dataset_manifest.py', 'phase09j4_{profile}_canonical_manifest_validation.json'), ('33_validate_integrated_financial_dataset.py', 'phase09j5_{profile}_integrated_validation.json')]


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2), encoding='utf-8')
    os.replace(temp, path)


def run(root, profile, archive_existing=False, plan=False):
    scripts = root / 'scripts/data_generation'
    reports = root / 'reports'
    base = root / 'data/generated' / profile
    inputs = [root / 'config' / (profile + '.json'),
              root / 'data/data_dictionary/schema_contract.json',
              *[root / 'data/processed' / n for n in ('retail_classified.csv', 'exchange_rates.csv', 'fx_calendar_lookup.csv')]]
    for p in inputs + [scripts / name for name, _ in STAGES]:
        if not p.is_file() or not p.stat().st_size:
            raise ValueError(f'Missing or empty prerequisite: {p}')
    from generators.configuration import load_config
    from generators.schema_contract import Schema
    load_config(root, profile, Schema(inputs[1]).tables)
    if plan:
        print(json.dumps({'profile': profile, 'plan_only': True, 'stages': [n for n, _ in STAGES], 'existing_dataset': base.exists()}, indent=2))
        return
    reports.mkdir(parents=True, exist_ok=True)
    lock = reports / f'.generation_{profile}.lock'
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(fd)
    try:
        old_reports = [reports / template.format(profile=profile) for _, template in STAGES]
        existing = [p for p in [base, *old_reports] if p.exists()]
        if existing and not archive_existing:
            raise FileExistsError('Existing outputs found. Use --archive-existing to preserve them before regeneration.')
        run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
        run_dir = reports / 'pipeline_runs' / profile / run_id
        run_dir.mkdir(parents=True)
        archive = root / 'data/generated_archive' / profile / run_id
        report_path = run_dir / 'pipeline_report.json'
        report = {'profile': profile, 'run_id': run_id, 'validation_pass': False, 'status': 'RUNNING', 'stages': [], 'archive_moves': [], 'database_loaded': False, 'semantic_mapping_complete': False}
        save(report_path, report)
        start = time.perf_counter()
        try:
            report['input_sha256'] = {str(p.relative_to(root)): digest(p) for p in inputs}
            report['script_sha256'] = {n: digest(scripts / n) for n, _ in STAGES}
            if existing:
                archive.mkdir(parents=True)
                for p in existing:
                    dest = archive / p.relative_to(root)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    p.rename(dest)
                    report['archive_moves'].append({'from': str(p), 'to': str(dest)})
                    save(report_path, report)
            for name, template in STAGES:
                expected = reports / template.format(profile=profile)
                log = run_dir / (name + '.log')
                item = {'script': name, 'status': 'RUNNING', 'log': str(log.relative_to(root))}
                report['stages'].append(item)
                save(report_path, report)
                print(f'Running {name}', flush=True)
                t = time.perf_counter()
                try:
                    if expected.exists():
                        raise RuntimeError(f'Stale report: {expected}')
                    with log.open('wb') as stream:
                        result = subprocess.run([sys.executable, str(scripts / name), '--profile', profile], cwd=root, stdout=stream, stderr=subprocess.STDOUT)
                    item['returncode'] = result.returncode
                    if result.returncode:
                        raise RuntimeError(f'{name} exited {result.returncode}; inspect {log}')
                    result_report = json.loads(expected.read_text(encoding='utf-8-sig'))
                    if result_report.get('validation_pass') is not True or result_report.get('profile') != profile:
                        raise RuntimeError(f'Invalid stage report: {expected}')
                    item.update(status='PASS', report_sha256=digest(expected))
                except BaseException:
                    item['status'] = 'FAIL'
                    raise
                finally:
                    item['seconds'] = round(time.perf_counter()-t, 3)
                    save(report_path, report)
            for p in inputs:
                if digest(p) != report['input_sha256'][str(p.relative_to(root))]:
                    raise RuntimeError(f'Input changed during run: {p}')
            for name, _ in STAGES:
                if digest(scripts / name) != report['script_sha256'][name]:
                    raise RuntimeError(f'Script changed during run: {name}')
            final = json.loads(old_reports[-1].read_text(encoding='utf-8'))
            if final['manifest_sha256'] != digest(base / 'canonical_dataset_manifest.json'):
                raise RuntimeError('Final manifest checksum mismatch')
            report.update(validation_pass=True, status='PASS', table_count=final['table_count'], total_rows=final['total_rows'], manifest_sha256=final['manifest_sha256'], financial_statements_gbp=final['financial_statements_gbp'])
        except BaseException as exc:
            report.update(status='FAIL', error=str(exc))
            raise
        finally:
            report['seconds'] = round(time.perf_counter()-start, 3)
            report['stages_passed'] = sum(s['status']=='PASS' for s in report['stages'])
            save(report_path, report)
            print(json.dumps({k:v for k,v in report.items() if k not in ('stages','input_sha256','script_sha256','archive_moves')}, indent=2))
            print(f'Report: {report_path}')
    finally:
        lock.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=['development','learning','advanced'], default='development')
    parser.add_argument('--archive-existing', action='store_true')
    parser.add_argument('--plan', action='store_true')
    args = parser.parse_args()
    run(Path(__file__).resolve().parents[2], args.profile, args.archive_existing, args.plan)
