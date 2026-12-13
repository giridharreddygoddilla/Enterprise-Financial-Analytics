"""Classify UCI retail rows without deleting ambiguous transactions."""
import csv, json, hashlib, sqlite3, tempfile
from pathlib import Path
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[2]
HEADER = ['Invoice','StockCode','Description','Quantity','InvoiceDate','Price','Customer ID','Country']
SPECIAL = {'POST','DOT','M','D','C2','BANK CHARGES','AMAZONFEE','CRUK','S','B','PADS','ADJUST','ADJUST2','TEST001','TEST002'}

def norm(v):
    return '' if v is None else str(v).strip()

def number(v):
    try:
        n = Decimal(str(v)); return n if n.is_finite() else None
    except (InvalidOperation, ValueError): return None

def main():
    src = ROOT/'data/raw/online_retail_II.xlsx'
    out = ROOT/'data/processed'; out.mkdir(parents=True, exist_ok=True)
    reports = ROOT/'reports'; reports.mkdir(exist_ok=True)
    with src.open('rb') as f: digest = hashlib.file_digest(f,'sha256').hexdigest()
    profile = json.loads((reports/'retail_source_profile.json').read_text(encoding='utf-8'))
    if digest != profile['sha256']: raise ValueError('Workbook differs from profiled source')
    wb = load_workbook(src, read_only=True, data_only=True)
    counts = Counter(); flags = Counter(); sheets = Counter()
    with tempfile.TemporaryDirectory() as tmp:
        db = sqlite3.connect(Path(tmp)/'profile.sqlite')
        db.executescript('CREATE TABLE seen (k TEXT PRIMARY KEY, sheet TEXT, n INTEGER); CREATE TABLE descriptions (code TEXT, description TEXT, PRIMARY KEY(code,description)); CREATE TABLE ids (kind TEXT, value TEXT, PRIMARY KEY(kind,value));')
        for ws in wb.worksheets:
            rows = ws.values
            if list(next(rows)) != HEADER: raise ValueError(f'Unexpected header: {ws.title}')
            for r in rows:
                code, desc = norm(r[1]).upper(), norm(r[2])
                q,p = number(r[3]),number(r[5])
                if code and desc and code not in SPECIAL and q is not None and p is not None and q>0 and p>0 and not norm(r[0]).upper().startswith('C'):
                    db.execute('INSERT OR IGNORE INTO descriptions VALUES (?,?)',(code,desc))
        db.commit()
        descriptions = dict(db.execute('SELECT code,MIN(description) FROM descriptions GROUP BY code HAVING COUNT(*)=1'))
        fields = ['source_record_id','source_sheet','source_row']+HEADER+['resolved_description','classification','quality_flags','duplicate_candidate','cross_sheet_candidate']
        target = out/'retail_classified.csv'; pending = target.with_suffix('.tmp')
        with pending.open('w',encoding='utf-8',newline='') as f:
            writer=csv.writer(f); writer.writerow(fields)
            for si,ws in enumerate(wb.worksheets,1):
                rows=ws.values; next(rows)
                for rn,r in enumerate(rows,2):
                    inv,code,desc,qty,dt,price,cust,country=r
                    inv,code,desc,cust,country=map(norm,(inv,code,desc,cust,country)); code=code.upper()
                    q,p=number(qty),number(price); fs=[]
                    key=json.dumps([norm(v) for v in r],ensure_ascii=False,separators=(',',':'))
                    old=db.execute('SELECT sheet,n FROM seen WHERE k=?',(key,)).fetchone()
                    dup=bool(old); cross=bool(old and old[0]!=ws.title)
                    db.execute('INSERT INTO seen VALUES (?,?,1) ON CONFLICT(k) DO UPDATE SET n=n+1',(key,ws.title))
                    for kind,value in [('product',code),('customer',cust),('invoice',inv)]:
                        if value: db.execute('INSERT OR IGNORE INTO ids VALUES (?,?)',(kind,value))
                    if dup: fs.append('EXACT_REPEAT_CANDIDATE')
                    if cross: fs.append('CROSS_SHEET_CANDIDATE')
                    if not cust: fs.append('MISSING_CUSTOMER')
                    if not desc: fs.append('MISSING_DESCRIPTION')
                    resolved=desc or descriptions.get(code,'')
                    if not desc and resolved: fs.append('DESCRIPTION_RECOVERED')
                    if q is None or q<=0: fs.append('NONPOSITIVE_OR_INVALID_QUANTITY')
                    if p is None or p<=0: fs.append('NONPOSITIVE_OR_INVALID_PRICE')
                    cancel=inv.upper().startswith('C')
                    if cancel: fs.append('CANCELLATION')
                    if not inv or not code or not isinstance(dt,datetime) or q is None or p is None: cls='INVALID_REQUIRED_FIELD'
                    elif code in SPECIAL: cls='NON_PRODUCT_REVIEW'
                    elif cancel or q<0: cls='RETURN_OR_ADJUSTMENT_REVIEW'
                    elif q==0 or p<=0: cls='NONPOSITIVE_VALUE_REVIEW'
                    elif not resolved or not country: cls='INCOMPLETE_PRODUCT_REVIEW'
                    elif dup: cls='DUPLICATE_REVIEW'
                    elif not cust: cls='ANONYMOUS_SALE_PATTERN'
                    else: cls='IDENTIFIED_SALE_PATTERN'
                    counts[cls]+=1; flags.update(fs); sheets[ws.title]+=1
                    writer.writerow([f'UCI502:{si}:{rn}',ws.title,rn,*r,resolved,cls,'|'.join(fs),int(dup),int(cross)])
                db.commit()
                print(f'Classified {ws.title}: {sheets[ws.title]:,} rows',flush=True)
        distinct=dict(db.execute('SELECT kind,COUNT(*) FROM ids GROUP BY kind'))
        db.close()
    wb.close()
    total=sum(counts.values())
    if total != profile['total_rows']: raise ValueError('Row conservation failed')
    pending.replace(target)
    report={'source_sha256':digest,'total_rows':total,'row_conservation_pass':True,'classification_counts':dict(counts),'quality_flag_counts':dict(flags),'sheet_counts':dict(sheets),'global_distinct_nonblank_raw_identifiers':distinct,'unambiguous_description_codes':len(descriptions),'output':str(target.relative_to(ROOT)),'policy':'All rows retained; exact repeats and non-product codes are review candidates, not confirmed errors. Only later approved patterns will feed generation.'}
    (reports/'retail_cleaning_report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))

if __name__=='__main__': main()
