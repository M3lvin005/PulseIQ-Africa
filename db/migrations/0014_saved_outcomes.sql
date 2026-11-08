BEGIN;

CREATE TABLE pulseiq.saved_outcomes (
    observation_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    case_id uuid NOT NULL,
    action_revision smallint NOT NULL CHECK (action_revision BETWEEN 2 AND 2000),
    actor_id uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    captured_at timestamptz NOT NULL,
    observed_on date NOT NULL,
    minimum_follow_up_days smallint NOT NULL CHECK (minimum_follow_up_days BETWEEN 0 AND 3650),
    baseline_run_id uuid NOT NULL,
    follow_up_run_id uuid NOT NULL,
    request_id uuid NOT NULL,
    command_sha256 bytea NOT NULL CHECK (octet_length(command_sha256)=32),
    audit_event_id uuid NOT NULL UNIQUE REFERENCES pulseiq.audit_events(event_id),
    payload_json text NOT NULL CHECK (octet_length(payload_json)<=16384 AND jsonb_typeof(payload_json::jsonb)='object'),
    CHECK (length(payload_json::jsonb->>'definition') BETWEEN 10 AND 1000
        AND length(payload_json::jsonb->>'reason') BETWEEN 10 AND 1000
        AND (payload_json::jsonb->>'definition') !~ '[[:cntrl:]]'
        AND (payload_json::jsonb->>'reason') !~ '[[:cntrl:]]'),
    UNIQUE (organization_id,workspace_id,request_id),
    FOREIGN KEY (organization_id,workspace_id,case_id)
        REFERENCES pulseiq.saved_cases(organization_id,workspace_id,case_id),
    FOREIGN KEY (case_id,action_revision) REFERENCES pulseiq.case_events(case_id,revision),
    FOREIGN KEY (organization_id,workspace_id,baseline_run_id)
        REFERENCES pulseiq.validation_runs(organization_id,workspace_id,validation_run_id),
    FOREIGN KEY (organization_id,workspace_id,follow_up_run_id)
        REFERENCES pulseiq.validation_runs(organization_id,workspace_id,validation_run_id)
);

CREATE INDEX saved_outcomes_case_idx ON pulseiq.saved_outcomes(organization_id,workspace_id,case_id,captured_at);

CREATE FUNCTION pulseiq.check_saved_outcome() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    parent pulseiq.saved_cases%ROWTYPE;
    anchor pulseiq.case_events%ROWTYPE;
    payload jsonb := NEW.payload_json::jsonb;
    evidence jsonb;
    source_name text;
    source_id uuid;
    source_run pulseiq.validation_runs%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.case_id::text,117));
    SELECT * INTO STRICT parent FROM pulseiq.saved_cases WHERE case_id=NEW.case_id;
    SELECT * INTO STRICT anchor FROM pulseiq.case_events WHERE case_id=NEW.case_id AND revision=NEW.action_revision;
    IF NEW.actor_id IS DISTINCT FROM NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
       OR NOT EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=NEW.actor_id
          AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id
          AND status='active' AND role IN ('analyst','risk_reviewer'))
       OR parent.validation_run_id<>NEW.baseline_run_id
       OR NOT EXISTS (SELECT 1 FROM pulseiq.case_events WHERE case_id=NEW.case_id
          AND actor_id=NEW.actor_id AND action IN ('note','start','reopen'))
       OR anchor.action NOT IN ('start','note','resolve')
       OR NEW.observed_on> (NEW.captured_at AT TIME ZONE 'UTC')::date
       OR NEW.observed_on-(anchor.occurred_at AT TIME ZONE 'UTC')::date<NEW.minimum_follow_up_days
       OR EXISTS (SELECT 1 FROM pulseiq.case_events WHERE case_id=NEW.case_id AND occurred_at>NEW.captured_at)
       OR EXISTS (SELECT 1 FROM pulseiq.saved_outcomes WHERE case_id=NEW.case_id AND captured_at>NEW.captured_at)
       OR (SELECT count(*) FROM pulseiq.saved_outcomes WHERE case_id=NEW.case_id)>=100 THEN
        RAISE EXCEPTION 'outcome authorization, anchor or window denied' USING ERRCODE='42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pulseiq.audit_events WHERE event_id=NEW.audit_event_id
        AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id AND actor_id=NEW.actor_id
        AND request_id=NEW.request_id AND target_type='saved_outcome' AND target_id=NEW.observation_id
        AND action='case.outcome_observed' AND occurred_at=NEW.captured_at) THEN
        RAISE EXCEPTION 'outcome audit mismatch' USING ERRCODE='42501';
    END IF;
    IF payload->>'observation_id' IS DISTINCT FROM NEW.observation_id::text
       OR payload->>'case_id' IS DISTINCT FROM NEW.case_id::text
       OR payload->>'actor_id' IS DISTINCT FROM NEW.actor_id::text
       OR (payload->>'action_revision')::smallint IS DISTINCT FROM NEW.action_revision
       OR (payload->>'captured_at')::timestamptz IS DISTINCT FROM NEW.captured_at
       OR (payload->>'observed_on')::date IS DISTINCT FROM NEW.observed_on
       OR (payload->>'minimum_follow_up_days')::smallint IS DISTINCT FROM NEW.minimum_follow_up_days
       OR payload->>'baseline_run_id' IS DISTINCT FROM NEW.baseline_run_id::text
       OR payload->>'follow_up_run_id' IS DISTINCT FROM NEW.follow_up_run_id::text
       OR payload->>'request_id' IS DISTINCT FROM NEW.request_id::text
       OR payload->>'command_sha256' IS DISTINCT FROM encode(NEW.command_sha256,'hex')
       OR payload->>'audit_event_id' IS DISTINCT FROM NEW.audit_event_id::text
       OR payload#>>'{scope,organization_id}' IS DISTINCT FROM NEW.organization_id::text
       OR payload#>>'{scope,workspace_id}' IS DISTINCT FROM NEW.workspace_id::text
       OR payload->>'evidence_sha256' IS DISTINCT FROM
          encode(public.digest(convert_to(payload->>'evidence_json','UTF8'),'sha256'),'hex') THEN
        RAISE EXCEPTION 'outcome payload mismatch' USING ERRCODE='23514';
    END IF;
    evidence := (payload->>'evidence_json')::jsonb;
    IF evidence->>'definition_version' IS DISTINCT FROM 'canonical-defaulted/1'
       OR evidence->>'comparability_confirmed' IS DISTINCT FROM 'true'
       OR evidence->>'causal_claim' IS DISTINCT FROM 'false'
       OR evidence->>'observation_date_source' IS DISTINCT FROM 'reviewer_attestation'
       OR COALESCE(evidence->>'transaction_key_sha256','') !~ '^[0-9a-f]{64}$'
       OR COALESCE(payload->>'baseline_value','') NOT IN ('0','1')
       OR COALESCE(payload->>'follow_up_value','') NOT IN ('0','1') THEN
        RAISE EXCEPTION 'outcome definition mismatch' USING ERRCODE='23514';
    END IF;
    FOREACH source_name IN ARRAY ARRAY['baseline','follow_up'] LOOP
        source_id := CASE WHEN source_name='baseline' THEN NEW.baseline_run_id ELSE NEW.follow_up_run_id END;
        SELECT * INTO STRICT source_run FROM pulseiq.validation_runs WHERE validation_run_id=source_id;
        IF evidence#>>ARRAY[source_name,'validation_run_id'] IS DISTINCT FROM source_id::text
           OR evidence#>>ARRAY[source_name,'dataset_version_id'] IS DISTINCT FROM source_run.dataset_version_id::text
           OR evidence#>>ARRAY[source_name,'mapping_version_id'] IS DISTINCT FROM source_run.mapping_version_id::text
           OR evidence#>>ARRAY[source_name,'artifact_sha256'] IS DISTINCT FROM encode(source_run.artifact_sha256,'hex')
           OR evidence#>>ARRAY[source_name,'defaulted'] IS DISTINCT FROM payload->>(source_name||'_value')
           OR source_run.verdict<>'passed' OR source_run.completed_at>NEW.captured_at
           OR NOT EXISTS (SELECT 1 FROM pulseiq.dataset_versions WHERE dataset_version_id=source_run.dataset_version_id
               AND status IN ('ready','active')) THEN
            RAISE EXCEPTION 'outcome source mismatch' USING ERRCODE='23514';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.check_saved_outcome() FROM PUBLIC;
CREATE TRIGGER saved_outcomes_check BEFORE INSERT ON pulseiq.saved_outcomes
    FOR EACH ROW EXECUTE FUNCTION pulseiq.check_saved_outcome();
ALTER TABLE pulseiq.saved_outcomes ENABLE ALWAYS TRIGGER saved_outcomes_check;
CREATE TRIGGER saved_outcomes_immutable BEFORE UPDATE OR DELETE ON pulseiq.saved_outcomes
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
ALTER TABLE pulseiq.saved_outcomes ENABLE ALWAYS TRIGGER saved_outcomes_immutable;
ALTER TABLE pulseiq.saved_outcomes ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.saved_outcomes FORCE ROW LEVEL SECURITY;
CREATE POLICY saved_outcomes_read ON pulseiq.saved_outcomes FOR SELECT TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.saved_cases WHERE case_id=saved_outcomes.case_id)
);
CREATE POLICY saved_outcomes_insert ON pulseiq.saved_outcomes FOR INSERT TO pulseiq_app WITH CHECK (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.saved_cases WHERE case_id=saved_outcomes.case_id)
);
GRANT SELECT,INSERT ON pulseiq.saved_outcomes TO pulseiq_app;
COMMIT;
