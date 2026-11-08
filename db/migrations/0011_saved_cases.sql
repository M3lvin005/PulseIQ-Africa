BEGIN;

CREATE TABLE pulseiq.saved_cases (
    case_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    validation_run_id uuid NOT NULL,
    issue_ordinal smallint NOT NULL CHECK (issue_ordinal BETWEEN 1 AND 1000),
    created_by uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    created_at timestamptz NOT NULL,
    evidence_json text NOT NULL CHECK (
        octet_length(evidence_json) <= 65536 AND jsonb_typeof(evidence_json::jsonb) = 'object'
    ),
    evidence_sha256 bytea NOT NULL CHECK (
        octet_length(evidence_sha256) = 32
        AND evidence_sha256 = public.digest(convert_to(evidence_json, 'UTF8'), 'sha256')
    ),
    UNIQUE (organization_id, workspace_id, case_id),
    FOREIGN KEY (organization_id, workspace_id, validation_run_id)
        REFERENCES pulseiq.validation_runs(organization_id, workspace_id, validation_run_id),
    FOREIGN KEY (validation_run_id, issue_ordinal)
        REFERENCES pulseiq.validation_issues(validation_run_id, issue_ordinal)
);

CREATE TABLE pulseiq.case_events (
    case_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    revision smallint NOT NULL CHECK (revision BETWEEN 1 AND 2000),
    action text NOT NULL CHECK (action IN ('created','note','assign','start','resolve','reopen')),
    actor_id uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    occurred_at timestamptz NOT NULL,
    reason text NOT NULL CHECK (length(reason) BETWEEN 10 AND 1000 AND reason = btrim(reason)
                                AND reason !~ '[[:cntrl:]]'),
    owner_actor_id uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    due_date date,
    status text NOT NULL CHECK (status IN ('open','in_progress','resolved')),
    disposition text CHECK (disposition IN ('follow_up_completed','data_correction_requested','no_action_required')),
    request_id uuid NOT NULL,
    command_sha256 bytea NOT NULL CHECK (octet_length(command_sha256) = 32),
    audit_event_id uuid NOT NULL UNIQUE REFERENCES pulseiq.audit_events(event_id),
    PRIMARY KEY (case_id, revision),
    UNIQUE (organization_id, workspace_id, request_id),
    FOREIGN KEY (organization_id, workspace_id, case_id)
        REFERENCES pulseiq.saved_cases(organization_id, workspace_id, case_id),
    CHECK ((status = 'resolved') = (disposition IS NOT NULL))
);

CREATE INDEX saved_cases_workspace_idx ON pulseiq.saved_cases(organization_id, workspace_id, case_id);

CREATE FUNCTION pulseiq.check_case_event() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
    parent pulseiq.saved_cases%ROWTYPE;
    previous pulseiq.case_events%ROWTYPE;
    role_name text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.case_id::text, 117));
    SELECT * INTO STRICT parent FROM pulseiq.saved_cases WHERE case_id = NEW.case_id;
    SELECT * INTO previous FROM pulseiq.case_events WHERE case_id = NEW.case_id ORDER BY revision DESC LIMIT 1;
    SELECT role INTO role_name FROM pulseiq.memberships
        WHERE actor_id = NEW.actor_id AND organization_id = NEW.organization_id
          AND workspace_id = NEW.workspace_id AND status = 'active' FOR SHARE;
    IF role_name IS NULL OR NEW.actor_id IS DISTINCT FROM NULLIF(current_setting('pulseiq.actor_id', true),'')::uuid
       OR NEW.occurred_at < parent.created_at THEN
        RAISE EXCEPTION 'case actor or time denied' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id = NEW.owner_actor_id
        AND organization_id = NEW.organization_id AND workspace_id = NEW.workspace_id
        AND status = 'active' AND role IN ('data_steward','analyst','risk_reviewer')) THEN
        RAISE EXCEPTION 'case owner ineligible' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pulseiq.audit_events WHERE event_id = NEW.audit_event_id
        AND organization_id = NEW.organization_id AND workspace_id = NEW.workspace_id AND actor_id = NEW.actor_id
        AND request_id = NEW.request_id AND target_type = 'saved_case' AND target_id = NEW.case_id
        AND action = 'case.' || NEW.action AND occurred_at = NEW.occurred_at) THEN
        RAISE EXCEPTION 'case audit mismatch' USING ERRCODE = '42501';
    END IF;
    IF previous.case_id IS NULL THEN
        IF NEW.action <> 'created' OR NEW.revision <> 1 OR NEW.status <> 'open' OR NEW.actor_id <> parent.created_by
           OR NEW.occurred_at <> parent.created_at OR role_name NOT IN ('data_steward','analyst','risk_reviewer')
           OR (NEW.owner_actor_id <> NEW.actor_id AND role_name <> 'risk_reviewer') THEN
            RAISE EXCEPTION 'invalid case creation' USING ERRCODE = '42501';
        END IF;
    ELSE
        IF NEW.revision <> previous.revision + 1 OR NEW.occurred_at < previous.occurred_at
           OR NEW.action = 'created' OR ((previous.status = 'resolved') <> (NEW.action = 'reopen')) THEN
            RAISE EXCEPTION 'invalid case revision or transition' USING ERRCODE = '40001';
        END IF;
        IF NEW.action = 'resolve' THEN
            IF role_name NOT IN ('risk_reviewer','approver') OR previous.status <> 'in_progress'
               OR NEW.status <> 'resolved' OR NEW.actor_id IN (parent.created_by, previous.owner_actor_id)
               OR EXISTS (SELECT 1 FROM pulseiq.case_events WHERE case_id = NEW.case_id
                          AND actor_id = NEW.actor_id AND action IN ('note','start','reopen')) THEN
                RAISE EXCEPTION 'independent case resolution required' USING ERRCODE = '42501';
            END IF;
        ELSIF NEW.action = 'assign' THEN
            IF role_name <> 'risk_reviewer' OR NEW.status <> previous.status THEN
                RAISE EXCEPTION 'case assignment denied' USING ERRCODE = '42501';
            END IF;
        ELSE
            IF role_name NOT IN ('data_steward','analyst','risk_reviewer') THEN
                RAISE EXCEPTION 'case action denied' USING ERRCODE = '42501';
            END IF;
            IF NEW.action = 'start' AND (previous.status <> 'open' OR previous.owner_actor_id <> NEW.actor_id
                                       OR NEW.status <> 'in_progress') THEN
                RAISE EXCEPTION 'case owner start required' USING ERRCODE = '42501';
            ELSIF NEW.action = 'reopen' AND (NEW.status <> 'open' OR NEW.owner_actor_id <> NEW.actor_id
                                          OR NEW.due_date IS NOT NULL) THEN
                RAISE EXCEPTION 'invalid case reopen' USING ERRCODE = '42501';
            ELSIF NEW.action = 'note' AND NEW.status <> previous.status THEN
                RAISE EXCEPTION 'case note changes status' USING ERRCODE = '42501';
            END IF;
        END IF;
        IF NEW.action NOT IN ('assign','reopen') AND
           (NEW.owner_actor_id <> previous.owner_actor_id OR NEW.due_date IS DISTINCT FROM previous.due_date) THEN
            RAISE EXCEPTION 'case action changes assignment' USING ERRCODE = '42501';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.check_case_event() FROM PUBLIC;
CREATE TRIGGER case_events_check BEFORE INSERT ON pulseiq.case_events
    FOR EACH ROW EXECUTE FUNCTION pulseiq.check_case_event();
ALTER TABLE pulseiq.case_events ENABLE ALWAYS TRIGGER case_events_check;

CREATE FUNCTION pulseiq.require_case_creation_event() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pulseiq.case_events WHERE case_id = NEW.case_id AND revision = 1
                   AND action = 'created' AND actor_id = NEW.created_by) THEN
        RAISE EXCEPTION 'saved case requires audited creation event' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.require_case_creation_event() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER saved_cases_require_creation AFTER INSERT ON pulseiq.saved_cases
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION pulseiq.require_case_creation_event();
ALTER TABLE pulseiq.saved_cases ENABLE ALWAYS TRIGGER saved_cases_require_creation;

-- Reuse the immutable-history rejection function; its exception text is generic
-- to quality history, but no table grants permit mutation here either.
CREATE TRIGGER saved_cases_immutable BEFORE UPDATE OR DELETE ON pulseiq.saved_cases
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
CREATE TRIGGER case_events_immutable BEFORE UPDATE OR DELETE ON pulseiq.case_events
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
ALTER TABLE pulseiq.saved_cases ENABLE ALWAYS TRIGGER saved_cases_immutable;
ALTER TABLE pulseiq.case_events ENABLE ALWAYS TRIGGER case_events_immutable;
ALTER TABLE pulseiq.saved_cases ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.saved_cases FORCE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.case_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.case_events FORCE ROW LEVEL SECURITY;

CREATE POLICY saved_cases_read ON pulseiq.saved_cases FOR SELECT TO pulseiq_app USING (
    organization_id = NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id = NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id = NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND organization_id = saved_cases.organization_id AND workspace_id = saved_cases.workspace_id AND status = 'active'
        AND role IN ('data_steward','analyst','risk_reviewer','approver','auditor'))
);
CREATE POLICY saved_cases_insert ON pulseiq.saved_cases FOR INSERT TO pulseiq_app WITH CHECK (
    organization_id = NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id = NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND created_by = NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id = saved_cases.created_by
        AND organization_id = saved_cases.organization_id AND workspace_id = saved_cases.workspace_id AND status = 'active'
        AND role IN ('data_steward','analyst','risk_reviewer'))
);
CREATE POLICY case_events_read ON pulseiq.case_events FOR SELECT TO pulseiq_app USING (
    organization_id = NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id = NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.saved_cases WHERE case_id = case_events.case_id)
);
CREATE POLICY case_events_insert ON pulseiq.case_events FOR INSERT TO pulseiq_app WITH CHECK (
    organization_id = NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id = NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND actor_id = NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.saved_cases WHERE case_id = case_events.case_id)
);
GRANT SELECT, INSERT ON pulseiq.saved_cases, pulseiq.case_events TO pulseiq_app;

COMMIT;
