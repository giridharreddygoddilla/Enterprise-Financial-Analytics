from pathlib import Path
import argparse, hashlib, json
from collections import Counter
from openpyxl import load_workbook

p=argparse.ArgumentParser()
p.add_argument('--root',type=Path,default=Path.cwd())
a=p.parse_args()
src=a.root/'data/raw/online_retail_II.xlsx'
out=a.root/'reports/retail_source_profile.json'
if not src.is_file(): raise SystemExit(f'Missing workbook: {src}')
with src.open('rb') as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
w=load_workbook(src,read_only=True,data_only=True)
report={'source':str(src),'sha256':digest,'sheets':[]}
alias={'invoice':'invoice','invoiceno':'invoice','stockcode':'stockcode','description':'description','quantity':'quantity','invoicedate':'date','price':'price','unitprice':'price','customerid':'customer','country':'country'}
for s in w:
 rows=s.iter_rows(values_only=True); header=next(rows)
 cols={alias[k]:i for i,v in enumerate(header) if (k:=''.join(str(v).lower().split())) in alias}
 required=set(alias.values())
 if required-set(cols): raise SystemExit(f'{s.title}: missing {required-set(cols)}')
 counts=Counter(); missing=Counter(); dates=[]; products=set(); customers=set(); invoices=set()
 for row in rows:
  if all(v is None for v in row): continue
  counts['rows']+=1
  d={k:row[i] for k,i in cols.items()}
  for k,v in d.items():
   if v is None or (isinstance(v,str) and not v.strip()): missing[k]+=1
  for k,st in [('stockcode',products),('customer',customers),('invoice',invoices)]:
   if d[k] is not None: st.add(str(d[k]))
  if d['date'] is not None: dates.append(str(d['date']))
  if str(d['invoice']).upper().startswith('C'): counts['cancellation_rows']+=1
  for k in ('quantity','price'):
   try:
    v=float(d[k]); counts[k+'_nonpositive']+=int(v<=0)
   except (TypeError,ValueError): counts[k+'_invalid']+=1
 report['sheets'].append({'name':s.title,'header':list(header),'counts':dict(counts),'missing':dict(missing),'distinct_products':len(products),'distinct_customers':len(customers),'distinct_invoices':len(invoices),'min_date':min(dates,default=None),'max_date':max(dates,default=None)})
w.close(); report['total_rows']=sum(s['counts']['rows'] for s in report['sheets']); report['published_row_count']=1067371; report['row_count_matches']=report['total_rows']==1067371
out.parent.mkdir(parents=True,exist_ok=True); out.write_text(json.dumps(report,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2)); print(f'Saved: {out}')
