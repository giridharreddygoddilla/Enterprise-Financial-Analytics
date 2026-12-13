-- Part 7F: hierarchy integrity and consolidated journal audit
BEGIN;
CREATE OR REPLACE FUNCTION core.fn_check_hierarchy_cycles()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE has_cycle boolean;
BEGIN
    -- Serialize hierarchy writers. READ COMMITTED is required for fresh snapshots.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Hierarchy writes require READ COMMITTED' USING ERRCODE='P7602';
    END IF;
    PERFORM pg_advisory_xact_lock(76001, TG_RELID::integer);
    EXECUTE format('WITH RECURSIVE walk AS (
        SELECT %1$I AS node, %2$I AS parent, ARRAY[%1$I] AS path, false AS cycle
        FROM %3$I.%4$I WHERE %2$I IS NOT NULL
        UNION ALL
        SELECT t.%1$I, t.%2$I, w.path || t.%1$I, t.%1$I = ANY(w.path)
        FROM walk w JOIN %3$I.%4$I t ON t.%1$I=w.parent WHERE NOT w.cycle
    ) SELECT EXISTS (SELECT 1 FROM walk WHERE cycle)', TG_ARGV[0], TG_ARGV[1], TG_TABLE_SCHEMA, TG_TABLE_NAME) INTO has_cycle;
    IF has_cycle THEN RAISE EXCEPTION 'Circular hierarchy in %', TG_TABLE_NAME USING ERRCODE='P7601'; END IF;
    RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.departments;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF department_id, parent_department_id ON core.departments FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('department_id', 'parent_department_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.employees;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF employee_id, manager_id ON core.employees FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('employee_id', 'manager_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.product_categories;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF category_id, parent_category_id ON core.product_categories FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('category_id', 'parent_category_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.expense_categories;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF expense_category_id, parent_category_id ON core.expense_categories FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('expense_category_id', 'parent_category_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.accounts;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF account_id, parent_account_id ON core.accounts FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('account_id', 'parent_account_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.budget_versions;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF budget_version_id, parent_budget_version_id ON core.budget_versions FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('budget_version_id', 'parent_budget_version_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.fixed_asset_categories;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF asset_category_id, parent_category_id ON core.fixed_asset_categories FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('asset_category_id', 'parent_category_id');
DROP TRIGGER IF EXISTS trg_hierarchy_cycle ON core.fixed_assets;
CREATE TRIGGER trg_hierarchy_cycle AFTER INSERT OR UPDATE OF asset_id, parent_asset_id ON core.fixed_assets FOR EACH STATEMENT EXECUTE FUNCTION core.fn_check_hierarchy_cycles('asset_id', 'parent_asset_id');
CREATE OR REPLACE VIEW analytics.vw_posted_journal_integrity AS
SELECT j.journal_entry_id, j.journal_reference, count(l.journal_entry_line_id) AS line_count,
       coalesce(sum(l.debit_amount_gbp),0) AS debit_gbp,
       coalesce(sum(l.credit_amount_gbp),0) AS credit_gbp,
       CASE WHEN count(l.journal_entry_line_id)>=2 AND coalesce(sum(l.net_amount_gbp),0)=0
            AND j.posting_date BETWEEN p.start_date AND p.end_date THEN 'PASS' ELSE 'FAIL' END AS validation_status
FROM core.journal_entries j LEFT JOIN core.journal_entry_lines l USING(journal_entry_id)
LEFT JOIN core.fiscal_periods p USING(fiscal_period_id)
WHERE j.journal_status='POSTED'
GROUP BY j.journal_entry_id,j.journal_reference,j.posting_date,p.start_date,p.end_date;
COMMIT;
