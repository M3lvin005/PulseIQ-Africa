-- Operator-configured sources; provider secrets and source rows are never stored here.
BEGIN;
CREATE TABLE pulseiq.recurring_sources (
    connection_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES pulseiq.actors(actor_id),
    dataset_id uuid NOT NULL,
    label text NOT NULL CHECK(length(label) BETWEEN 1 AND 100),
    kind text NOT NULL CHECK(kind IN ('sheets','postgres','https_json')),
    definition_hash bytea NOT NULL CHECK(octet_length(definition_hash)=32),
    interval_minutes integer NOT NULL CHECK(interval_minutes BETWEEN 15 AND 43200),
    enabled boolean NOT NULL DEFAULT true,
    next_refresh_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease_token uuid,
    lease_until timestamptz,
    failures integer NOT NULL DEFAULT 0 CHECK(failures BETWEEN 0 AND 5),
    last_checksum bytea CHECK(last_checksum IS NULL OR octet_length(last_checksum)=32),
    last_columns jsonb NOT NULL DEFAULT '[]'::jsonb,
    row_hashes jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_success_at timestamptz,
    last_error text,
    UNIQUE(organization_id,workspace_id,connection_id),
    FOREIGN KEY(organization_id,workspace_id) REFERENCES pulseiq.workspaces(organization_id,workspace_id),
    CHECK((lease_token IS NULL)=(lease_until IS NULL)),
    CHECK(jsonb_typeof(last_columns)='array' AND jsonb_typeof(row_hashes)='object')
);
CREATE TABLE pulseiq.recurring_runs (
    run_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL CHECK(status IN ('import_queued','unchanged','failed','recovery_requested','paused','resumed')),
    dataset_version_id uuid REFERENCES pulseiq.dataset_versions(dataset_version_id),
    summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(summary)='object'),
    error_code text,
    FOREIGN KEY(organization_id,workspace_id,connection_id)
       REFERENCES pulseiq.recurring_sources(organization_id,workspace_id,connection_id)
);
CREATE INDEX recurring_runs_history ON pulseiq.recurring_runs(organization_id,workspace_id,occurred_at DESC);
CREATE INDEX recurring_runs_connection ON pulseiq.recurring_runs(connection_id,occurred_at DESC);
ALTER TABLE pulseiq.recurring_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.recurring_sources FORCE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.recurring_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.recurring_runs FORCE ROW LEVEL SECURITY;
CREATE POLICY recurring_sources_read ON pulseiq.recurring_sources FOR SELECT TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS(SELECT 1 FROM pulseiq.memberships m WHERE m.actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND m.organization_id=recurring_sources.organization_id AND m.workspace_id=recurring_sources.workspace_id
        AND m.status='active')
);
CREATE POLICY recurring_sources_write ON pulseiq.recurring_sources FOR ALL TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS(SELECT 1 FROM pulseiq.memberships m WHERE m.actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND m.organization_id=recurring_sources.organization_id AND m.workspace_id=recurring_sources.workspace_id
        AND m.status='active' AND m.role='data_steward')
) WITH CHECK (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
    AND EXISTS(SELECT 1 FROM pulseiq.memberships m WHERE m.actor_id=recurring_sources.actor_id
        AND m.organization_id=recurring_sources.organization_id AND m.workspace_id=recurring_sources.workspace_id
        AND m.status='active' AND m.role='data_steward')
);
CREATE POLICY recurring_runs_read ON pulseiq.recurring_runs FOR SELECT TO pulseiq_app USING (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS(SELECT 1 FROM pulseiq.memberships m WHERE m.actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND m.organization_id=recurring_runs.organization_id AND m.workspace_id=recurring_runs.workspace_id
        AND m.status='active')
);
CREATE POLICY recurring_runs_insert ON pulseiq.recurring_runs FOR INSERT TO pulseiq_app WITH CHECK (
    organization_id=NULLIF(current_setting('pulseiq.organization_id',true),'')::uuid
    AND workspace_id=NULLIF(current_setting('pulseiq.workspace_id',true),'')::uuid
    AND EXISTS(SELECT 1 FROM pulseiq.memberships m WHERE m.actor_id=NULLIF(current_setting('pulseiq.actor_id',true),'')::uuid
        AND m.organization_id=recurring_runs.organization_id AND m.workspace_id=recurring_runs.workspace_id
        AND m.status='active' AND m.role='data_steward')
);
GRANT SELECT,INSERT,UPDATE ON pulseiq.recurring_sources TO pulseiq_app;
GRANT SELECT,INSERT ON pulseiq.recurring_runs TO pulseiq_app;
CREATE TRIGGER recurring_runs_immutable BEFORE UPDATE OR DELETE ON pulseiq.recurring_runs
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_quality_override_mutation();
ALTER TABLE pulseiq.recurring_runs ENABLE ALWAYS TRIGGER recurring_runs_immutable;
COMMIT;
