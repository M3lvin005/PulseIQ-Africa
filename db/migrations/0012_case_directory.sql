BEGIN;
ALTER TABLE pulseiq.memberships ADD COLUMN case_label text NOT NULL DEFAULT 'Team member'
    CHECK (case_label = btrim(case_label) AND length(case_label) BETWEEN 1 AND 120
           AND case_label !~ '[[:cntrl:]]');
CREATE FUNCTION pulseiq.protect_case_member_label() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_user = 'pulseiq_app' THEN
        IF TG_OP='INSERT' AND NEW.case_label <> 'Team member' THEN
            RAISE EXCEPTION 'case labels are operator managed' USING ERRCODE='42501';
        ELSIF TG_OP='UPDATE' AND NEW.case_label IS DISTINCT FROM OLD.case_label THEN
            RAISE EXCEPTION 'case labels are operator managed' USING ERRCODE='42501';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.protect_case_member_label() FROM PUBLIC;
CREATE TRIGGER memberships_case_label BEFORE INSERT OR UPDATE ON pulseiq.memberships
    FOR EACH ROW EXECUTE FUNCTION pulseiq.protect_case_member_label();
ALTER TABLE pulseiq.memberships ENABLE ALWAYS TRIGGER memberships_case_label;
CREATE INDEX saved_cases_recent_idx ON pulseiq.saved_cases(organization_id,workspace_id,created_at DESC,case_id DESC);
COMMIT;
