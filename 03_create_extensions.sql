-- =========================================================
-- POSTGRESQL EXTENSIONS
-- =========================================================

CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE EXTENSION IF NOT EXISTS pg_trgm;


-- VERIFY INSTALLED EXTENSIONS

SELECT
    extname AS extension_name,
    extversion AS extension_version

FROM pg_extension

ORDER BY extname;