-- =========================================================
-- CREATE DATABASE SCHEMAS
-- =========================================================

CREATE SCHEMA IF NOT EXISTS staging;

CREATE SCHEMA IF NOT EXISTS core;

CREATE SCHEMA IF NOT EXISTS analytics;


-- SCHEMA DOCUMENTATION

COMMENT ON SCHEMA staging IS
'Raw source data, imported datasets and intermediate
data transformation tables.';

COMMENT ON SCHEMA core IS
'Validated operational and financial relational tables.';

COMMENT ON SCHEMA analytics IS
'Analytical views, materialized views, reporting facts
and dimensions.';