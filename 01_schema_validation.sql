-- =========================================================
-- STRUCTURAL VALIDATION
-- REFERENCE AND MASTER TABLES
-- =========================================================


-- =========================================================
-- TEST 01: VERIFY CURRENT DATABASE
-- =========================================================

SELECT
    CURRENT_DATABASE() AS database_name,
    CURRENT_USER AS connected_user,
    CURRENT_SETTING('TimeZone') AS database_timezone,
    VERSION() AS postgresql_version;


-- =========================================================
-- TEST 02: VERIFY SCHEMAS
-- =========================================================

SELECT
    schema_name

FROM information_schema.schemata

WHERE schema_name IN
(
    'staging',
    'core',
    'analytics'
)

ORDER BY schema_name;


-- =========================================================
-- TEST 03: DISPLAY ALL CORE TABLES
-- =========================================================

SELECT
    table_schema,
    table_name

FROM information_schema.tables

WHERE table_schema = 'core'

AND table_type = 'BASE TABLE'

ORDER BY table_name;


-- =========================================================
-- TEST 04: VERIFY TABLE COUNT
-- =========================================================

SELECT
    COUNT(*) AS total_tables,

    CASE
        WHEN COUNT(*) = 13 THEN 'PASS'
        ELSE 'FAIL'
    END AS validation_status

FROM information_schema.tables

WHERE table_schema = 'core'

AND table_type = 'BASE TABLE';


-- =========================================================
-- TEST 05: VERIFY COLUMN DEFINITIONS
-- =========================================================

SELECT
    table_name,
    ordinal_position,
    column_name,
    data_type,
    character_maximum_length,
    numeric_precision,
    numeric_scale,
    is_nullable,
    column_default,
    is_identity,
    identity_generation

FROM information_schema.columns

WHERE table_schema = 'core'

ORDER BY
    table_name,
    ordinal_position;


-- =========================================================
-- TEST 06: VERIFY PRIMARY KEYS
-- =========================================================

SELECT
    conrelid::REGCLASS AS table_name,

    conname AS constraint_name,

    PG_GET_CONSTRAINTDEF(oid) AS definition

FROM pg_constraint

WHERE connamespace = 'core'::REGNAMESPACE

AND contype = 'p'

ORDER BY table_name;


-- =========================================================
-- TEST 07: VERIFY ALL CONSTRAINTS
-- =========================================================

SELECT
    conrelid::REGCLASS AS table_name,

    conname AS constraint_name,

    CASE contype
        WHEN 'p' THEN 'PRIMARY KEY'
        WHEN 'u' THEN 'UNIQUE'
        WHEN 'c' THEN 'CHECK'
        WHEN 'f' THEN 'FOREIGN KEY'
        WHEN 'x' THEN 'EXCLUSION'
        ELSE contype::TEXT
    END AS constraint_type,

    PG_GET_CONSTRAINTDEF(oid) AS definition

FROM pg_constraint

WHERE connamespace = 'core'::REGNAMESPACE

ORDER BY
    table_name,
    constraint_type;


-- =========================================================
-- TEST 08: COUNT CONSTRAINTS BY TYPE
-- =========================================================

SELECT
    CASE contype
        WHEN 'p' THEN 'PRIMARY KEY'
        WHEN 'u' THEN 'UNIQUE'
        WHEN 'c' THEN 'CHECK'
        WHEN 'f' THEN 'FOREIGN KEY'
        WHEN 'x' THEN 'EXCLUSION'
        ELSE contype::TEXT
    END AS constraint_type,

    COUNT(*) AS total_constraints

FROM pg_constraint

WHERE connamespace = 'core'::REGNAMESPACE

GROUP BY contype

ORDER BY constraint_type;


-- =========================================================
-- TEST 09: IDENTIFY TABLES WITHOUT PRIMARY KEYS
-- =========================================================

SELECT
    t.table_name

FROM information_schema.tables AS t

WHERE t.table_schema = 'core'

AND t.table_type = 'BASE TABLE'

AND NOT EXISTS
(
    SELECT 1

    FROM information_schema.table_constraints AS tc

    WHERE tc.table_schema = t.table_schema

    AND tc.table_name = t.table_name

    AND tc.constraint_type = 'PRIMARY KEY'
);


-- =========================================================
-- TEST 10: VERIFY AUTOMATICALLY CREATED INDEXES
-- =========================================================

SELECT
    tablename,
    indexname,
    indexdef

FROM pg_indexes

WHERE schemaname = 'core'

ORDER BY
    tablename,
    indexname;