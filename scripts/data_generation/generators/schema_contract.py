import json, csv, os, tempfile
from pathlib import Path

class Schema:
    def __init__(self,path):
        s=json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if (s['database'],s['schema'])!=('finance_analytics','core'): raise ValueError('Wrong schema')
        self.tables={t['table_name']:t for t in s['tables']}
        if len(self.tables)!=53 or sum(len(t['columns']) for t in self.tables.values())!=1090: raise ValueError('Schema drift')
    def columns(self,table,fields):
        fields=list(fields); cols={c['name']:c for c in self.tables[table]['columns']}
        if len(set(fields))!=len(fields) or any(n not in cols or not cols[n]['insertable'] or cols[n]['generated'] for n in fields): raise ValueError('Unknown, duplicate or generated column')
        required={n for n,c in cols.items() if not c['nullable'] and not c['generated'] and not c['identity'] and c['default_expression'] is None}
        if not required<=set(fields): raise ValueError(f'Missing required fields: {required-set(fields)}')
        return cols
    def write_csv(self,table,path,fields,rows):
        """Atomic single-file export. COPY must use NULL '\\N' and explicit header columns."""
        fields=list(fields); cols=self.columns(table,fields); path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
        count=0; temp=None
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',newline='',dir=path.parent,delete=False) as f:
                temp=f.name; w=csv.writer(f); w.writerow(fields)
                for row in rows:
                    if set(row)!=set(fields): raise ValueError('Row/header mismatch')
                    values=[]
                    for n in fields:
                        v=row[n]
                        if v is None:
                            if not cols[n]['nullable']: raise ValueError(f'NULL in {n}')
                            v=r'\N'
                        elif isinstance(v,float) or str(v)==r'\N': raise ValueError('Float or reserved NULL marker')
                        values.append(v)
                    w.writerow(values); count+=1
            os.replace(temp,path); return count
        finally:
            if temp and os.path.exists(temp): os.unlink(temp)
