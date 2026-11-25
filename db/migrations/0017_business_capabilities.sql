-- Extend validation, activation, and saved report constraints for retained business modules.

ALTER TABLE pulseiq.validation_capability_results
    DROP CONSTRAINT IF EXISTS validation_capability_results_capability_check;

ALTER TABLE pulseiq.validation_capability_results
    ADD CONSTRAINT validation_capability_results_capability_check CHECK (
        capability IN (
            'quality_review', 'transaction_analytics', 'customer_analytics',
            'repayment_analytics', 'risk_rule_evaluation', 'model_exploration',
            'sales_analytics', 'inventory_analytics', 'operations_analytics', 'finance_analytics'
        )
    );

ALTER TABLE pulseiq.validation_issue_capabilities
    DROP CONSTRAINT IF EXISTS validation_issue_capabilities_capability_check;

ALTER TABLE pulseiq.validation_issue_capabilities
    ADD CONSTRAINT validation_issue_capabilities_capability_check CHECK (
        capability IN (
            'quality_review', 'transaction_analytics', 'customer_analytics',
            'repayment_analytics', 'risk_rule_evaluation', 'model_exploration',
            'sales_analytics', 'inventory_analytics', 'operations_analytics', 'finance_analytics'
        )
    );

CREATE OR REPLACE FUNCTION pulseiq.assert_activation_lineage() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    source pulseiq.validation_runs%ROWTYPE;
    expected_warnings smallint[];
    expected_acks smallint[];
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pulseiq.memberships m
         WHERE m.organization_id = NEW.organization_id AND m.workspace_id = NEW.workspace_id
           AND m.actor_id = NEW.actor_id AND m.status = 'active' AND m.role = 'data_steward'
    ) THEN
        RAISE EXCEPTION 'activation actor denied' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO STRICT source FROM pulseiq.validation_runs WHERE validation_run_id = NEW.validation_run_id
        AND organization_id = NEW.organization_id AND workspace_id = NEW.workspace_id;
    IF NOT EXISTS (
        SELECT 1 FROM pulseiq.dataset_versions WHERE dataset_version_id = source.dataset_version_id
           AND dataset_id = NEW.dataset_id AND organization_id = NEW.organization_id
           AND workspace_id = NEW.workspace_id AND status IN ('ready', 'active') FOR SHARE
    )
       OR source.verdict <> 'passed' OR source.completed_at > NEW.activated_at
       OR NEW.activated_at > clock_timestamp()
       OR source.dataset_version_id <> NEW.dataset_version_id OR source.mapping_version_id <> NEW.mapping_version_id
       OR source.artifact_sha256 <> NEW.artifact_sha256 OR source.schema_fingerprint <> NEW.schema_fingerprint
       OR source.validation_policy_version <> NEW.validation_policy_version OR source.definition_version <> NEW.definition_version
       OR NEW.validation_policy_version <> 'dataset-validation/1.0.0'
       OR NEW.activation_policy_version <> 'dataset-activation/1.0.0' THEN
        RAISE EXCEPTION 'activation source lineage denied' USING ERRCODE = '23514';
    END IF;
    IF NEW.capabilities IS DISTINCT FROM ARRAY(SELECT DISTINCT value FROM unnest(NEW.capabilities) value ORDER BY value)
       OR NOT NEW.capabilities <@ ARRAY[
           'transaction_analytics', 'customer_analytics', 'repayment_analytics',
           'risk_rule_evaluation', 'model_exploration',
           'sales_analytics', 'inventory_analytics', 'operations_analytics', 'finance_analytics'
       ]::text[]
       OR EXISTS (SELECT 1 FROM unnest(NEW.capabilities || ARRAY['quality_review']) selected
           WHERE NOT EXISTS (SELECT 1 FROM pulseiq.validation_capability_results
               WHERE validation_run_id = NEW.validation_run_id AND capability = selected AND status = 'ready'))
       OR EXISTS (SELECT 1 FROM pulseiq.validation_issues issue WHERE validation_run_id = NEW.validation_run_id AND severity = 'block'
           AND (NOT EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                     WHERE affected.validation_run_id = issue.validation_run_id AND affected.issue_ordinal = issue.issue_ordinal)
                OR EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                     WHERE affected.validation_run_id = issue.validation_run_id AND affected.issue_ordinal = issue.issue_ordinal
                       AND affected.capability = ANY(NEW.capabilities || ARRAY['quality_review'])))) THEN
        RAISE EXCEPTION 'activation capability denied' USING ERRCODE = '23514';
    END IF;
    SELECT COALESCE(array_agg(issue.issue_ordinal ORDER BY issue.issue_ordinal), '{}'::smallint[])
        INTO expected_warnings FROM pulseiq.validation_issues issue WHERE validation_run_id = NEW.validation_run_id AND severity = 'warn'
        AND (NOT EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                 WHERE affected.validation_run_id = issue.validation_run_id AND affected.issue_ordinal = issue.issue_ordinal)
             OR EXISTS (SELECT 1 FROM pulseiq.validation_issue_capabilities affected
                 WHERE affected.validation_run_id = issue.validation_run_id AND affected.issue_ordinal = issue.issue_ordinal
                   AND affected.capability = ANY(NEW.capabilities || ARRAY['quality_review'])));
    SELECT COALESCE(array_agg(override.issue_ordinal ORDER BY override.issue_ordinal), '{}'::smallint[])
        INTO expected_acks FROM pulseiq.quality_warning_overrides override
        JOIN pulseiq.validation_issues issue
          ON issue.validation_run_id = override.validation_run_id AND issue.issue_ordinal = override.issue_ordinal
        WHERE override.validation_run_id = NEW.validation_run_id AND override.organization_id = NEW.organization_id
          AND override.workspace_id = NEW.workspace_id AND override.dataset_version_id = NEW.dataset_version_id
          AND override.issue_ordinal = ANY(expected_warnings)
          AND override.rule_id = issue.rule_id AND override.rule_version = NEW.definition_version
          AND override.overridden_at >= source.completed_at
          AND override.overridden_at <= NEW.activated_at AND override.expires_at > NEW.activated_at
          AND (override.revoked_at IS NULL OR override.revoked_at > NEW.activated_at);
    IF NEW.warning_issue_ordinals IS DISTINCT FROM expected_warnings
       OR NEW.acknowledged_warning_ordinals IS DISTINCT FROM expected_acks THEN
        RAISE EXCEPTION 'activation warning evidence denied' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pulseiq.audit_events a
         WHERE a.audit_event_id = NEW.audit_event_id AND a.organization_id = NEW.organization_id
           AND a.workspace_id = NEW.workspace_id AND a.actor_id = NEW.actor_id
           AND a.action = 'dataset.activated' AND a.target_type = 'dataset_activation'
           AND a.target_id = NEW.activation_id::text AND a.request_id = NEW.request_id
           AND a.occurred_at = NEW.activated_at
    ) THEN
        RAISE EXCEPTION 'activation audit event required' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION pulseiq.assert_saved_report_integrity() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    source pulseiq.dataset_activations%ROWTYPE;
    snapshot jsonb;
    lineage jsonb;
BEGIN
    snapshot := NEW.snapshot_json::jsonb;
    lineage := snapshot->'lineage';
    IF encode(sha256(convert_to(NEW.snapshot_json, 'UTF8')), 'hex') IS DISTINCT FROM encode(NEW.snapshot_sha256, 'hex')
       OR encode(sha256(convert_to(NEW.document_html, 'UTF8')), 'hex') IS DISTINCT FROM encode(NEW.document_sha256, 'hex') THEN
        RAISE EXCEPTION 'report digest mismatch' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pulseiq.memberships m
         WHERE m.organization_id = NEW.organization_id AND m.workspace_id = NEW.workspace_id
           AND m.actor_id = NEW.actor_id AND m.status = 'active' AND m.role = 'analyst'
    ) THEN
        RAISE EXCEPTION 'report actor denied' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO STRICT source FROM pulseiq.dataset_activations WHERE activation_id = NEW.activation_id
      AND organization_id = NEW.organization_id AND workspace_id = NEW.workspace_id AND dataset_id = NEW.dataset_id;
    IF NOT EXISTS (
        SELECT 1 FROM pulseiq.dataset_active_pointers WHERE organization_id = NEW.organization_id
           AND workspace_id = NEW.workspace_id AND dataset_id = NEW.dataset_id
           AND activation_id = NEW.activation_id AND revision = NEW.activation_revision
    )
       OR NOT EXISTS (
           SELECT 1 FROM pulseiq.dataset_versions WHERE dataset_version_id = source.dataset_version_id
              AND status IN ('ready', 'active') FOR SHARE
       ) THEN
        RAISE EXCEPTION 'report source changed' USING ERRCODE = '40001';
    END IF;
    IF snapshot->>'analysis_version' IS DISTINCT FROM 'saved-portfolio-analysis/1'
       OR (snapshot->>'selected_capability' = ANY(source.capabilities)) IS NOT TRUE
       OR snapshot->>'selected_capability' NOT IN (
           'transaction_analytics', 'customer_analytics', 'repayment_analytics',
           'sales_analytics', 'inventory_analytics', 'operations_analytics', 'finance_analytics'
       )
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
       OR lineage->>'artifact_sha256' IS DISTINCT FROM encode(source.artifact_sha256, 'hex')
       OR lineage->>'schema_fingerprint' IS DISTINCT FROM encode(source.schema_fingerprint, 'hex') THEN
        RAISE EXCEPTION 'report snapshot lineage denied' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pulseiq.audit_events a
         WHERE a.audit_event_id = NEW.audit_event_id AND a.organization_id = NEW.organization_id
           AND a.workspace_id = NEW.workspace_id AND a.actor_id = NEW.actor_id
           AND a.action = 'report.saved' AND a.target_type = 'saved_report'
           AND a.target_id = NEW.report_id::text AND a.request_id = NEW.request_id
           AND a.occurred_at = NEW.created_at
    ) THEN
        RAISE EXCEPTION 'report audit event required' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
