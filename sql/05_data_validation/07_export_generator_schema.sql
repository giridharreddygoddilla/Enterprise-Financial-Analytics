-- Run in pgAdmin against finance_analytics. Read-only; returns one JSON cell.
WITH tables AS (
 SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname='core' AND c.relkind IN ('r','p')
), contract AS (
 SELECT t.relname AS table_name,
 (SELECT jsonb_agg(jsonb_build_object('name',a.attname,'position',a.attnum,'type',format_type(a.atttypid,a.atttypmod),'nullable',NOT a.attnotnull,'identity',a.attidentity,'generated',a.attgenerated,'default_expression',pg_get_expr(d.adbin,d.adrelid),'insertable',a.attgenerated='') ORDER BY a.attnum)
 FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum WHERE a.attrelid=t.oid AND a.attnum>0 AND NOT a.attisdropped) AS columns,
 (SELECT coalesce(jsonb_agg(jsonb_build_object('name',k.conname,'type',k.contype,'definition',pg_get_constraintdef(k.oid),'validated',k.convalidated,'deferrable',k.condeferrable) ORDER BY k.conname),'[]'::jsonb) FROM pg_constraint k WHERE k.conrelid=t.oid) AS constraints,
 (SELECT coalesce(jsonb_agg(jsonb_build_object('name',g.tgname,'definition',pg_get_triggerdef(g.oid),'enabled',g.tgenabled) ORDER BY g.tgname),'[]'::jsonb) FROM pg_trigger g WHERE g.tgrelid=t.oid AND NOT g.tgisinternal) AS triggers
 FROM tables t
)
SELECT jsonb_build_object('database',current_database(),'schema','core','table_count',count(*),'tables',jsonb_agg(to_jsonb(contract) ORDER BY table_name))::text AS schema_contract FROM contract;
