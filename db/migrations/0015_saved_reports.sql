BEGIN;

CREATE TABLE pulseiq.saved_reports (
    report_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    dataset_id uuid NOT NULL,
    activation_id uuid NOT NULL,
    activation_revision bigint NOT NULL CHECK (activation_revision>0),
    actor_id uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    created_at timestamptz NOT NULL,
    request_id uuid NOT NULL,
    command_sha256 bytea NOT NULL CHECK (octet_length(command_sha256)=32),
    audit_event_id uuid NOT NULL UNIQUE REFERENCES pulseiq.audit_events(event_id),
    snapshot_json text NOT NULL CHECK (octet_length(snapshot_json)<=262144 AND jsonb_typeof(snapshot_json::jsonb)='object'),
    snapshot_sha256 bytea NOT NULL CHECK (octet_length(snapshot_sha256)=32),
    document_html text NOT NULL CHECK (octet_length(document_html) BETWEEN 1 AND 524288),
    document_sha256 bytea NOT NULL CHECK (octet_length(document_sha256)=32),
    document_nonce text NOT NULL CHECK (document_nonce ~ '^[A-Za-z0-9_-]{22,128}$'),
    UNIQUE (organization_id,workspace_id,request_id),
    FOREIGN KEY (organization_id,workspace_id,dataset_id,activation_revision,activation_id)
        REFERENCES pulseiq.dataset_activations(organization_id,workspace_id,dataset_id,revision,activation_id)
);
CREATE INDEX saved_reports_history_idx ON pulseiq.saved_reports
    (organization_id,workspace_id,dataset_id,created_at DESC,report_id DESC);

CREATE FUNCTION pulseiq.check_saved_report() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    source pulseiq.dataset_activations%ROWTYPE;
    snapshot jsonb := NEW.snapshot_json::jsonb;
    lineage jsonb := snapshot->'lineage';
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(
        NEW.organization_id::text||':'||NEW.workspace_id::text||':'||NEW.dataset_id::text,119));
    IF NEW.actor_id IS DISTINCT FROM NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
       OR NOT EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=NEW.actor_id
         AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id
         AND status='active' AND role IN ('analyst','risk_reviewer') FOR SHARE) THEN
        RAISE EXCEPTION 'report actor denied' USING ERRCODE='42501';
    END IF;
    SELECT * INTO STRICT source FROM pulseiq.dataset_activations WHERE activation_id=NEW.activation_id
      AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id AND dataset_id=NEW.dataset_id;
    IF NOT EXISTS (SELECT 1 FROM pulseiq.dataset_active_pointers WHERE organization_id=NEW.organization_id
         AND workspace_id=NEW.workspace_id AND dataset_id=NEW.dataset_id AND activation_id=NEW.activation_id
         AND revision=NEW.activation_revision)
       OR NOT EXISTS (SELECT 1 FROM pulseiq.dataset_versions WHERE dataset_version_id=source.dataset_version_id
         AND status IN ('ready','active') FOR SHARE) THEN
        RAISE EXCEPTION 'report source changed' USING ERRCODE='40001';
    END IF;
    IF snapshot->>'analysis_version' IS DISTINCT FROM 'saved-portfolio-analysis/1'
       OR (snapshot->>'selected_capability'=ANY(source.capabilities)) IS NOT TRUE
       OR snapshot->>'selected_capability' NOT IN ('transaction_analytics','customer_analytics','repayment_analytics')
       OR snapshot->>'generated_at' IS NULL
       OR jsonb_typeof(snapshot->'metrics') IS DISTINCT FROM 'array'
       OR jsonb_typeof(snapshot->'warnings') IS DISTINCT FROM 'array'
       OR lineage->>'organization_id' IS DISTINCT FROM NEW.organization_id::text
       OR lineage->>'workspace_id' IS DISTINCT FROM NEW.workspace_id::text
       OR lineage->>'dataset_id' IS DISTINCT FROM NEW.dataset_id::text
       OR lineage->>'activation_id' IS DISTINCT FROM NEW.activation_id::text
       OR (lineage->>'activation_revision')::bigint IS DISTINCT FROM NEW.activation_revision
       OR lineage->>'validation_run_id' IS DISTINCT FROM source.validation_run_id::text
       OR lineage->>'dataset_version_id' IS DISTINCT FROM source.dataset_version_id::text
       OR lineage->>'mapping_version_id' IS DISTINCT FROM source.mapping_version_id::text
       OR lineage->>'artifact_sha256' IS DISTINCT FROM encode(source.artifact_sha256,'hex')
       OR lineage->>'schema_fingerprint' IS DISTINCT FROM encode(source.schema_fingerprint,'hex')
       OR lineage->>'validation_policy_version' IS DISTINCT FROM source.validation_policy_version
       OR lineage->>'quality_definition_version' IS DISTINCT FROM source.definition_version
       OR lineage->>'activation_policy_version' IS DISTINCT FROM source.activation_policy_version
       OR lineage->'activated_capabilities' IS DISTINCT FROM to_jsonb(source.capabilities)
       OR (lineage->>'activated_at')::timestamptz IS DISTINCT FROM source.activated_at
       OR (snapshot->>'generated_at')::timestamptz>NEW.created_at
       OR NEW.snapshot_sha256<>public.digest(convert_to(NEW.snapshot_json,'UTF8'),'sha256')
       OR NEW.document_sha256<>public.digest(convert_to(NEW.document_html,'UTF8'),'sha256') THEN
        RAISE EXCEPTION 'report snapshot lineage mismatch' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pulseiq.audit_events WHERE event_id=NEW.audit_event_id
       AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id AND actor_id=NEW.actor_id
       AND request_id=NEW.request_id AND target_type='saved_report' AND target_id=NEW.report_id
       AND action='report.saved' AND occurred_at=NEW.created_at
       AND after_hash='sha256:'||encode(public.digest(convert_to(
           encode(NEW.snapshot_sha256,'hex')||':'||encode(NEW.document_sha256,'hex'),'UTF8'),'sha256'),'hex')) THEN
        RAISE EXCEPTION 'report audit mismatch' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.check_saved_report() FROM PUBLIC;
CREATE TRIGGER saved_reports_check BEFORE INSERT ON pulseiq.saved_reports
    FOR EACH ROW EXECUTE FUNCTION pulseiq.check_saved_report();
ALTER TABLE pulseiq.saved_reports ENABLE ALWAYS TRIGGER saved_reports_check;
CREATE TRIGGER saved_reports_immutable BEFORE UPDATE OR DELETE ON pulseiq.saved_reports
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
ALTER TABLE pulseiq.saved_reports ENABLE ALWAYS TRIGGER saved_reports_immutable;
ALTER TABLE pulseiq.saved_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.saved_reports FORCE ROW LEVEL SECURITY;
CREATE POLICY saved_reports_read ON pulseiq.saved_reports FOR SELECT TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
       AND organization_id=saved_reports.organization_id AND workspace_id=saved_reports.workspace_id
       AND status='active' AND role IN ('analyst','risk_reviewer','approver','auditor','read_only'))
);
CREATE POLICY saved_reports_insert ON pulseiq.saved_reports FOR INSERT TO pulseiq_app WITH CHECK (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=saved_reports.actor_id
       AND organization_id=saved_reports.organization_id AND workspace_id=saved_reports.workspace_id
       AND status='active' AND role IN ('analyst','risk_reviewer'))
);
GRANT SELECT,INSERT ON pulseiq.saved_reports TO pulseiq_app;
COMMIT;
