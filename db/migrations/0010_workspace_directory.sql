BEGIN;

ALTER TABLE pulseiq.organizations ADD COLUMN display_name text NOT NULL DEFAULT 'Unnamed organization'
    CHECK (length(btrim(display_name)) BETWEEN 1 AND 120);
ALTER TABLE pulseiq.workspaces ADD COLUMN display_name text NOT NULL DEFAULT 'Unnamed workspace'
    CHECK (length(btrim(display_name)) BETWEEN 1 AND 120);

-- Actor-only discovery. Existing exact-tenant policies remain authoritative for
-- tenant administration and portfolio access; no portfolio policy is broadened.
CREATE POLICY memberships_own_active_directory ON pulseiq.memberships
    FOR SELECT TO pulseiq_app USING (
        actor_id = NULLIF(current_setting('pulseiq.actor_id', true), '')::uuid AND status = 'active'
    );
CREATE POLICY organizations_own_directory ON pulseiq.organizations
    FOR SELECT TO pulseiq_app USING (
        EXISTS (SELECT 1 FROM pulseiq.memberships AS membership
                WHERE membership.organization_id = organizations.organization_id
                  AND membership.actor_id = NULLIF(current_setting('pulseiq.actor_id', true), '')::uuid
                  AND membership.status = 'active')
    );
CREATE POLICY workspaces_own_directory ON pulseiq.workspaces
    FOR SELECT TO pulseiq_app USING (
        EXISTS (SELECT 1 FROM pulseiq.memberships AS membership
                WHERE membership.organization_id = workspaces.organization_id
                  AND membership.workspace_id = workspaces.workspace_id
                  AND membership.actor_id = NULLIF(current_setting('pulseiq.actor_id', true), '')::uuid
                  AND membership.status = 'active')
    );
CREATE INDEX memberships_actor_directory_idx ON pulseiq.memberships (actor_id, membership_id)
    WHERE status = 'active';
CREATE INDEX validation_runs_workspace_directory_idx
    ON pulseiq.validation_runs (organization_id, workspace_id, completed_at DESC, validation_run_id DESC);

COMMIT;
