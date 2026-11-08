BEGIN;

CREATE TABLE pulseiq.dataset_activations (
    activation_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    dataset_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    validation_run_id uuid NOT NULL,
    dataset_version_id uuid NOT NULL,
    mapping_version_id uuid NOT NULL,
    artifact_sha256 bytea NOT NULL CHECK (octet_length(artifact_sha256)=32),
    schema_fingerprint bytea NOT NULL CHECK (octet_length(schema_fingerprint)=32),
    validation_policy_version text NOT NULL,
    definition_version text NOT NULL,
    activation_policy_version text NOT NULL,
    capabilities text[] NOT NULL CHECK (cardinality(capabilities) BETWEEN 1 AND 5 AND array_position(capabilities,NULL) IS NULL),
    warning_ordinals smallint[] NOT NULL,
    acknowledged_ordinals smallint[] NOT NULL,
    actor_id uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    activated_at timestamptz NOT NULL,
    reason text NOT NULL CHECK (length(reason) BETWEEN 10 AND 1000 AND reason=btrim(reason) AND reason !~ '[[:cntrl:]]'),
    request_id uuid NOT NULL,
    command_sha256 bytea NOT NULL CHECK (octet_length(command_sha256)=32),
    audit_event_id uuid NOT NULL UNIQUE REFERENCES pulseiq.audit_events(event_id),
    UNIQUE (organization_id,workspace_id,dataset_id,revision),
    UNIQUE (organization_id,workspace_id,request_id),
    UNIQUE (organization_id,workspace_id,dataset_id,revision,activation_id),
    FOREIGN KEY (organization_id,workspace_id,dataset_id)
        REFERENCES pulseiq.datasets(organization_id,workspace_id,dataset_id),
    FOREIGN KEY (organization_id,workspace_id,validation_run_id)
        REFERENCES pulseiq.validation_runs(organization_id,workspace_id,validation_run_id)
);

CREATE TABLE pulseiq.dataset_active_pointers (
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    dataset_id uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    activation_id uuid NOT NULL,
    PRIMARY KEY (organization_id,workspace_id,dataset_id),
    FOREIGN KEY (organization_id,workspace_id,dataset_id,revision,activation_id)
        REFERENCES pulseiq.dataset_activations(organization_id,workspace_id,dataset_id,revision,activation_id)
);

CREATE FUNCTION pulseiq.check_dataset_activation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    source pulseiq.validation_runs%ROWTYPE;
    previous_revision bigint;
    expected_warnings smallint[];
    expected_acknowledged smallint[];
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.organization_id::text||':'||NEW.workspace_id::text||':'||NEW.dataset_id::text,119));
    IF NEW.actor_id IS DISTINCT FROM NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
       OR NOT EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=NEW.actor_id
          AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id
          AND status='active' AND role='data_steward' FOR SHARE) THEN
        RAISE EXCEPTION 'activation actor denied' USING ERRCODE='42501';
    END IF;
    SELECT revision INTO previous_revision FROM pulseiq.dataset_active_pointers
        WHERE organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id AND dataset_id=NEW.dataset_id;
    IF NEW.revision<>COALESCE(previous_revision,0)+1 THEN
        RAISE EXCEPTION 'activation revision conflict' USING ERRCODE='40001';
    END IF;
    SELECT * INTO STRICT source FROM pulseiq.validation_runs WHERE validation_run_id=NEW.validation_run_id
        AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id;
    IF NOT EXISTS (SELECT 1 FROM pulseiq.dataset_versions WHERE dataset_version_id=source.dataset_version_id
        AND dataset_id=NEW.dataset_id AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id
        AND status IN ('ready','active') FOR SHARE)
       OR source.verdict<>'passed' OR source.completed_at>NEW.activated_at
       OR NEW.activated_at>clock_timestamp()
       OR source.dataset_version_id<>NEW.dataset_version_id OR source.mapping_version_id<>NEW.mapping_version_id
       OR source.artifact_sha256<>NEW.artifact_sha256 OR source.schema_fingerprint<>NEW.schema_fingerprint
       OR source.validation_policy_version<>NEW.validation_policy_version OR source.definition_version<>NEW.definition_version
       OR NEW.validation_policy_version<>'dataset-validation/1.0.0'
       OR NEW.activation_policy_version<>'dataset-activation/1.0.0' THEN
        RAISE EXCEPTION 'activation source lineage denied' USING ERRCODE='23514';
    END IF;
    IF NEW.capabilities IS DISTINCT FROM ARRAY(SELECT DISTINCT value FROM unnest(NEW.capabilities) value ORDER BY value)
       OR NOT NEW.capabilities <@ ARRAY['transaction_analytics','customer_analytics','repayment_analytics','risk_rule_evaluation','model_exploration']::text[]
       OR EXISTS (SELECT 1 FROM unnest(NEW.capabilities||ARRAY['quality_review']) selected
           WHERE NOT EXISTS (SELECT 1 FROM pulseiq.validation_capability_results
               WHERE validation_run_id=NEW.validation_run_id AND capability=selected AND status='ready'))
       OR EXISTS (SELECT 1 FROM pulseiq.validation_issues issue WHERE validation_run_id=NEW.validation_run_id AND severity='block'
           AND (NOT EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                     WHERE affected.validation_run_id=issue.validation_run_id AND affected.issue_ordinal=issue.issue_ordinal)
                OR EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                     WHERE affected.validation_run_id=issue.validation_run_id AND affected.issue_ordinal=issue.issue_ordinal
                       AND affected.capability=ANY(NEW.capabilities||ARRAY['quality_review'])))) THEN
        RAISE EXCEPTION 'activation capability denied' USING ERRCODE='23514';
    END IF;
    SELECT COALESCE(array_agg(issue.issue_ordinal ORDER BY issue.issue_ordinal),'{}'::smallint[])
        INTO expected_warnings FROM pulseiq.validation_issues issue WHERE validation_run_id=NEW.validation_run_id AND severity='warn'
        AND (NOT EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                 WHERE affected.validation_run_id=issue.validation_run_id AND affected.issue_ordinal=issue.issue_ordinal)
             OR EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                 WHERE affected.validation_run_id=issue.validation_run_id AND affected.issue_ordinal=issue.issue_ordinal
                   AND affected.capability=ANY(NEW.capabilities||ARRAY['quality_review'])));
    SELECT COALESCE(array_agg(issue.issue_ordinal ORDER BY issue.issue_ordinal),'{}'::smallint[])
        INTO expected_acknowledged FROM pulseiq.validation_issues issue
        WHERE issue.validation_run_id=NEW.validation_run_id AND issue.issue_ordinal=ANY(expected_warnings)
          AND issue.override_allowed AND EXISTS (SELECT 1 FROM pulseiq.validation_issue_overrides acknowledgement
              WHERE acknowledgement.validation_run_id=issue.validation_run_id AND acknowledgement.issue_ordinal=issue.issue_ordinal
                AND acknowledgement.organization_id=NEW.organization_id AND acknowledgement.workspace_id=NEW.workspace_id
                AND issue.rule_version=source.definition_version
                AND acknowledgement.overridden_at>=source.completed_at AND acknowledgement.overridden_at<=NEW.activated_at
                AND acknowledgement.expires_at>NEW.activated_at);
    IF NEW.warning_ordinals IS DISTINCT FROM expected_warnings OR NEW.acknowledged_ordinals IS DISTINCT FROM expected_acknowledged
       OR NOT EXISTS (SELECT 1 FROM pulseiq.audit_events WHERE event_id=NEW.audit_event_id
           AND organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id AND actor_id=NEW.actor_id
           AND request_id=NEW.request_id AND target_type='dataset_activation' AND target_id=NEW.activation_id
           AND action='dataset.activated' AND occurred_at=NEW.activated_at AND reason=NEW.reason) THEN
        RAISE EXCEPTION 'activation warning or audit mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.check_dataset_activation() FROM PUBLIC;
CREATE TRIGGER dataset_activations_check BEFORE INSERT ON pulseiq.dataset_activations
    FOR EACH ROW EXECUTE FUNCTION pulseiq.check_dataset_activation();
ALTER TABLE pulseiq.dataset_activations ENABLE ALWAYS TRIGGER dataset_activations_check;

CREATE FUNCTION pulseiq.check_dataset_active_pointer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.organization_id::text||':'||NEW.workspace_id::text||':'||NEW.dataset_id::text,119));
    IF (TG_OP='INSERT' AND NEW.revision<>1)
       OR (TG_OP='UPDATE' AND (NEW.organization_id<>OLD.organization_id OR NEW.workspace_id<>OLD.workspace_id
           OR NEW.dataset_id<>OLD.dataset_id OR NEW.revision<>OLD.revision+1))
       OR NOT EXISTS (SELECT 1 FROM pulseiq.dataset_activations WHERE activation_id=NEW.activation_id
           AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid)
       OR NEW.revision<>(SELECT max(revision) FROM pulseiq.dataset_activations
           WHERE organization_id=NEW.organization_id AND workspace_id=NEW.workspace_id AND dataset_id=NEW.dataset_id) THEN
        RAISE EXCEPTION 'invalid active pointer transition' USING ERRCODE='40001';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.check_dataset_active_pointer() FROM PUBLIC;
CREATE TRIGGER dataset_active_pointer_check BEFORE INSERT OR UPDATE ON pulseiq.dataset_active_pointers
    FOR EACH ROW EXECUTE FUNCTION pulseiq.check_dataset_active_pointer();
ALTER TABLE pulseiq.dataset_active_pointers ENABLE ALWAYS TRIGGER dataset_active_pointer_check;

CREATE FUNCTION pulseiq.require_dataset_activation_pointer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pulseiq.dataset_active_pointers WHERE organization_id=NEW.organization_id
        AND workspace_id=NEW.workspace_id AND dataset_id=NEW.dataset_id AND revision>=NEW.revision) THEN
        RAISE EXCEPTION 'activation requires active pointer' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.require_dataset_activation_pointer() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER dataset_activation_requires_pointer AFTER INSERT ON pulseiq.dataset_activations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION pulseiq.require_dataset_activation_pointer();
ALTER TABLE pulseiq.dataset_activations ENABLE ALWAYS TRIGGER dataset_activation_requires_pointer;
CREATE TRIGGER dataset_activations_immutable BEFORE UPDATE OR DELETE ON pulseiq.dataset_activations
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
ALTER TABLE pulseiq.dataset_activations ENABLE ALWAYS TRIGGER dataset_activations_immutable;
CREATE TRIGGER dataset_active_pointers_no_delete BEFORE DELETE ON pulseiq.dataset_active_pointers
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
ALTER TABLE pulseiq.dataset_active_pointers ENABLE ALWAYS TRIGGER dataset_active_pointers_no_delete;

ALTER TABLE pulseiq.dataset_activations ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.dataset_activations FORCE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.dataset_active_pointers ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.dataset_active_pointers FORCE ROW LEVEL SECURITY;
CREATE POLICY activation_read ON pulseiq.dataset_activations FOR SELECT TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND organization_id=dataset_activations.organization_id AND workspace_id=dataset_activations.workspace_id
        AND status='active' AND role IN ('data_steward','analyst','risk_reviewer','approver'))
);
CREATE POLICY activation_insert ON pulseiq.dataset_activations FOR INSERT TO pulseiq_app WITH CHECK (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=dataset_activations.actor_id
        AND organization_id=dataset_activations.organization_id AND workspace_id=dataset_activations.workspace_id
        AND status='active' AND role='data_steward')
);
CREATE POLICY active_pointer_read ON pulseiq.dataset_active_pointers FOR SELECT TO pulseiq_app USING (
    EXISTS (SELECT 1 FROM pulseiq.dataset_activations WHERE activation_id=dataset_active_pointers.activation_id)
);
CREATE POLICY active_pointer_insert ON pulseiq.dataset_active_pointers FOR INSERT TO pulseiq_app WITH CHECK (
    EXISTS (SELECT 1 FROM pulseiq.dataset_activations WHERE activation_id=dataset_active_pointers.activation_id
        AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid)
);
CREATE POLICY active_pointer_update ON pulseiq.dataset_active_pointers FOR UPDATE TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS (SELECT 1 FROM pulseiq.memberships WHERE actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND organization_id=dataset_active_pointers.organization_id AND workspace_id=dataset_active_pointers.workspace_id
        AND status='active' AND role='data_steward')
) WITH CHECK (
    EXISTS (SELECT 1 FROM pulseiq.dataset_activations WHERE activation_id=dataset_active_pointers.activation_id
        AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid)
);
GRANT SELECT,INSERT ON pulseiq.dataset_activations TO pulseiq_app;
GRANT SELECT,INSERT,UPDATE ON pulseiq.dataset_active_pointers TO pulseiq_app;

COMMIT;
