-- Phase 7 Part 7A. Run once after Part 6.
BEGIN;
CREATE FUNCTION core.fn_touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := clock_timestamp(); RETURN NEW; END $$;
DO $$ DECLARE r record; BEGIN
 FOR r IN SELECT table_name FROM information_schema.columns WHERE table_schema='core' AND column_name='updated_at' LOOP
 EXECUTE format('CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON core.%I FOR EACH ROW EXECUTE FUNCTION core.fn_touch_updated_at()',r.table_name);
 END LOOP;
END $$;
CREATE FUNCTION core.fn_guard_journal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p core.fiscal_periods%ROWTYPE; n bigint; balance numeric;
BEGIN
 IF TG_OP <> 'INSERT' THEN
  IF OLD.journal_status='POSTED' THEN RAISE EXCEPTION USING ERRCODE='P7101', MESSAGE='Posted journal is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.journal_status='POSTED' THEN
  IF TG_OP='INSERT' THEN RAISE EXCEPTION USING ERRCODE='P7102', MESSAGE='Create journal before posting'; END IF;
  IF OLD.journal_status <> 'APPROVED' THEN RAISE EXCEPTION USING ERRCODE='P7102', MESSAGE='Journal must be approved before posting'; END IF;
  SELECT * INTO p FROM core.fiscal_periods WHERE fiscal_period_id=NEW.fiscal_period_id FOR SHARE;
  IF NOT FOUND OR p.period_status <> 'OPEN' OR NEW.posting_date NOT BETWEEN p.start_date AND p.end_date OR NEW.posting_date < NEW.entry_date THEN
   RAISE EXCEPTION USING ERRCODE='P7103', MESSAGE='Invalid or closed posting period'; END IF;
  SELECT count(*),coalesce(sum(net_amount_gbp),0) INTO n,balance FROM core.journal_entry_lines WHERE journal_entry_id=NEW.journal_entry_id;
  IF n<2 OR balance<>0 THEN RAISE EXCEPTION USING ERRCODE='P7104', MESSAGE='Journal must have at least two balanced lines'; END IF;
  IF EXISTS (SELECT 1 FROM core.journal_entry_lines l LEFT JOIN core.accounts a ON a.account_id=l.account_id WHERE l.journal_entry_id=NEW.journal_entry_id AND (a.account_id IS NULL OR NOT a.is_active OR NOT a.is_postable)) THEN
   RAISE EXCEPTION USING ERRCODE='P7105', MESSAGE='Journal requires active postable accounts'; END IF;
 END IF;
 RETURN NEW;
END $$;
-- AFTER ensures local CHECK constraints retain precedence.
CREATE TRIGGER trg_guard_journal AFTER INSERT OR UPDATE OR DELETE ON core.journal_entries FOR EACH ROW EXECUTE FUNCTION core.fn_guard_journal();
CREATE FUNCTION core.fn_guard_journal_line() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE j record; old_id bigint; new_id bigint;
BEGIN
 IF TG_OP<>'INSERT' THEN old_id:=OLD.journal_entry_id; END IF;
 IF TG_OP<>'DELETE' THEN new_id:=NEW.journal_entry_id; END IF;
 FOR j IN SELECT journal_entry_id,journal_status FROM core.journal_entries WHERE journal_entry_id IN (old_id,new_id) ORDER BY journal_entry_id FOR UPDATE LOOP
  IF j.journal_status IN ('POSTED','APPROVED','VOID') THEN RAISE EXCEPTION USING ERRCODE='P7106', MESSAGE='Journal lines cannot change in this status'; END IF;
 END LOOP;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
END $$;
CREATE TRIGGER trg_guard_journal_line BEFORE INSERT OR UPDATE OR DELETE ON core.journal_entry_lines FOR EACH ROW EXECUTE FUNCTION core.fn_guard_journal_line();
CREATE PROCEDURE core.sp_post_journal(p_journal_id bigint,p_posting_date date) LANGUAGE plpgsql AS $$
BEGIN
 UPDATE core.journal_entries SET journal_status='POSTED',posting_date=p_posting_date,posted_at=clock_timestamp() WHERE journal_entry_id=p_journal_id AND journal_status='APPROVED';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P7102', MESSAGE='Approved journal not found'; END IF;
END $$;
COMMIT;
