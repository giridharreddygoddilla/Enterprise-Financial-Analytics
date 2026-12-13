"""Prepare GBP cross rates from the ECB historical CSV ZIP; no external packages."""
import csv, io, json, hashlib, zipfile
from pathlib import Path
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
URL = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip'
START, END = date(2021,1,1), date(2025,12,31)
CURRENCIES = ('USD','EUR','CAD','AUD','CHF')
Q = Decimal('0.00000001')

def prepare(raw):
    observations = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if n.lower().endswith('.csv')]
        if len(names) != 1: raise ValueError('Expected one ECB CSV')
        with z.open(names[0]) as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding='utf-8-sig'))
            for row in reader:
                row = {k.strip(): v.strip() for k,v in row.items() if k is not None and v is not None}
                d = date.fromisoformat(row['Date'])
                if not START-timedelta(days=14) <= d <= END: continue
                if d in observations: raise ValueError(f'Duplicate date: {d}')
                rates = {c: Decimal(row[c]) for c in ('GBP','USD','CAD','AUD','CHF')}
                if any(not v.is_finite() or v <= 0 for v in rates.values()): raise ValueError(f'Invalid rates: {d}')
                rates['EUR'] = Decimal(1)
                observations[d] = {c: rates['GBP']/rates[c] for c in CURRENCIES}
    days = sorted(observations)
    rows, monthly = [], defaultdict(list)
    def add(c,d,kind,value):
        rows.append(dict(base_currency_code=c,quote_currency_code='GBP',effective_date=d.isoformat(),rate_type=kind,exchange_rate=str(value.quantize(Q,rounding=ROUND_HALF_UP)),rate_source='ECB reference rates; derived GBP cross rate'))
    for d in days:
        if d < START: continue
        for c,v in observations[d].items():
            add(c,d,'SPOT',v)
            monthly[(d.year,d.month,c)].append((d,v))
    for (y,m,c), values in sorted(monthly.items()):
        end = (date(y+1,1,1) if m==12 else date(y,m+1,1))-timedelta(days=1)
        add(c,end,'MONTHLY_AVERAGE',sum(v for _,v in values)/len(values))
        add(c,end,'MONTH_END',values[-1][1])
    if len(monthly)!=300: raise ValueError('Incomplete monthly coverage')
    # Verify as-of lookup for every calendar date; do not fabricate published observations.
    calendar=[]; i=-1; d=START
    while d<=END:
        while i+1<len(days) and days[i+1]<=d: i+=1
        if i<0 or (d-days[i]).days>7: raise ValueError(f'Missing or stale observation: {d}')
        for c,v in observations[days[i]].items():
            calendar.append(dict(transaction_date=d.isoformat(),observation_date=days[i].isoformat(),currency_code=c,exchange_rate_to_gbp=str(v.quantize(Q,rounding=ROUND_HALF_UP))))
        d+=timedelta(days=1)
    # Include pre-period observations used by the opening calendar dates.
    for d in sorted({date.fromisoformat(r['observation_date']) for r in calendar if r['observation_date']<START.isoformat()}):
        for c,v in observations[d].items(): add(c,d,'SPOT',v)
    keys={(r['base_currency_code'],r['quote_currency_code'],r['effective_date'],r['rate_type']) for r in rows}
    if len(keys)!=len(rows) or len(calendar)!=9130: raise ValueError('Coverage or uniqueness failure')
    return rows,calendar

def main():
    rawpath=ROOT/'data/raw/ecb_eurofxref_hist.zip'
    rawpath.parent.mkdir(parents=True,exist_ok=True)
    if not rawpath.exists():
        with urlopen(URL,timeout=90) as response: raw=response.read(20_000_001)
        if len(raw)>20_000_000: raise ValueError('Unexpected download size')
        if not zipfile.is_zipfile(io.BytesIO(raw)): raise ValueError('Download is not a ZIP')
        rawpath.write_bytes(raw)
    raw=rawpath.read_bytes(); rows,calendar=prepare(raw)
    for name,records in [('exchange_rates.csv',rows),('fx_calendar_lookup.csv',calendar)]:
        p=ROOT/'data/processed'/name; p.parent.mkdir(parents=True,exist_ok=True)
        with p.open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=list(records[0])); w.writeheader(); w.writerows(records)
    counts=defaultdict(int)
    for r in rows: counts[r['rate_type']]+=1
    report=dict(source=URL,attribution='Source: ECB statistics; GBP cross rates and monthly aggregates calculated by project',sha256=hashlib.sha256(raw).hexdigest(),rate_counts=dict(counts),total_rates=len(rows),calendar_rows=len(calendar),calendar_start=str(START),calendar_end=str(END),validation_pass=True)
    p=ROOT/'reports/exchange_rate_validation.json'; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
if __name__=='__main__': main()
