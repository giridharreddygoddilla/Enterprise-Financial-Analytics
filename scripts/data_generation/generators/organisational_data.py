"""Deterministic fictional organisational master records."""
from .common import rng, rounded

CITIES = [('London','London'),('Manchester','North West'),('Birmingham','West Midlands'),('Leeds','Yorkshire'),('Bristol','South West'),('Glasgow','Scotland'),('Cardiff','Wales'),('Newcastle','North East')]
TYPES = ['OPERATIONS','SALES','WAREHOUSE','FINANCE','PROCUREMENT','HR','IT','LOGISTICS']

def build_organisation(config):
    t=config['targets']; r=rng(config['seed'],'organisation'); b,d,e,w=(t[k] for k in ('branches','departments','employees','warehouses'))
    if not 0<b<=w or not 3*b<=d<=e: raise ValueError('Insufficient organisational targets')
    branches=[]; departments=[]; employees=[]; warehouses=[]
    for i in range(1,b+1):
        city,region=CITIES[(i-1)%len(CITIES)]
        branches.append(dict(branch_id=i,branch_code=f'BR-{i:04}',branch_name=f'{city} Business Unit {i}',branch_type='MIXED',manager_id=None,address_line=f'Fictional Business Park Unit {i}',city=city,region=region,country_code='GB',opened_date='2020-01-01',branch_status='ACTIVE'))
    by_branch={i:[] for i in range(1,b+1)}
    for j in range(1,d+1):
        i=(j-1)%b+1; typ=TYPES[((j-1)//b)%len(TYPES)]; group=by_branch[i]
        row=dict(department_id=j,branch_id=i,department_code=f'DEP-{j:04}',department_name=typ.replace('_',' ').title(),department_type=typ,parent_department_id=group[0]['department_id'] if group else None,manager_id=j,cost_centre_code=f'CC-{j:04}',is_active=True)
        group.append(row); departments.append(row)
    for j in range(1,e+1):
        dep=departments[(j-1)%d]; i=dep['branch_id']; root=by_branch[i][0]['department_id']; lead=j<=d
        manager=(None if j==root else root) if lead else dep['manager_id']
        title='Branch Manager' if j==root else (dep['department_name']+' Manager' if lead else dep['department_name']+' Associate')
        employees.append(dict(employee_id=j,employee_code=f'EMP-{j:06}',first_name=f'Synthetic{j:06}',last_name='Employee',email=f'employee{j:06}@example.invalid',branch_id=i,department_id=dep['department_id'],manager_id=manager,job_title=title,employment_type='FULL_TIME',hire_date='2020-06-01',annual_salary=rounded(r.randrange(48000,80001) if lead else r.randrange(24000,42001)),salary_currency_code='GBP',employment_status='ACTIVE'))
    for row in branches: row['manager_id']=by_branch[row['branch_id']][0]['manager_id']
    for j in range(1,w+1):
        i=(j-1)%b+1; br=branches[i-1]; dep=next(x for x in by_branch[i] if x['department_type']=='WAREHOUSE')
        warehouses.append(dict(warehouse_id=j,warehouse_code=f'WH-{j:04}',warehouse_name=f'{br["city"]} Storage {j}',branch_id=i,warehouse_type='CENTRAL' if j==1 else 'REGIONAL',manager_id=dep['manager_id'],address_line=f'Fictional Logistics Park Unit {j}',city=br['city'],region=br['region'],country_code='GB',storage_area_sqm=rounded(r.randrange(250,5001)),opened_date='2020-07-01',warehouse_status='ACTIVE'))
    return dict(branches=branches,departments=departments,employees=employees,warehouses=warehouses)

def validate_organisation(tables,config):
    def require(ok,msg):
        if not ok: raise ValueError(msg)
    indexes={}
    for name,rows in tables.items():
        key={'branches':'branch_id','departments':'department_id','employees':'employee_id','warehouses':'warehouse_id'}[name]
        indexes[name]={r[key]:r for r in rows}; require(len(rows)==len(indexes[name])==config['targets'][name],name+' count or ID')
        require(set(indexes[name])==set(range(1,len(rows)+1)),name+' ID sequence')
    b,d,e,w=(indexes[k] for k in ('branches','departments','employees','warehouses'))
    for rows,field in [(b,'branch_code'),(d,'cost_centre_code'),(e,'employee_code'),(e,'email'),(w,'warehouse_code')]: require(len({x[field] for x in rows.values()})==len(rows),field+' uniqueness')
    require(len({(x['branch_id'],x['department_code']) for x in d.values()})==len(d),'department code uniqueness')
    for rows,parent in [(d,'parent_department_id'),(e,'manager_id')]:
        for key,row in rows.items():
            seen={key}; p=row[parent]
            while p is not None:
                require(p in rows and p not in seen,'Invalid hierarchy'); require(rows[p]['branch_id']==row['branch_id'],'Cross branch hierarchy'); seen.add(p); p=rows[p][parent]
    for key,row in b.items(): require(e[row['manager_id']]['branch_id']==key,'Branch manager')
    for key,row in d.items(): require(row['branch_id'] in b and e[row['manager_id']]['department_id']==key,'Department manager')
    for row in e.values(): require(d[row['department_id']]['branch_id']==row['branch_id'] and row['salary_currency_code'] in config['currencies'] and row['hire_date']>=b[row['branch_id']]['opened_date'] and row['annual_salary']>=0,'Employee relationship or dates')
    for row in w.values(): require(e[row['manager_id']]['branch_id']==row['branch_id'] and d[e[row['manager_id']]['department_id']]['department_type']=='WAREHOUSE' and row['storage_area_sqm']>0 and row['opened_date']>=b[row['branch_id']]['opened_date'],'Warehouse relationship')
    return True
