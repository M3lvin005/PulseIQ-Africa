BEGIN;

-- pulseiq_auth is provisioned separately from the tenant application/worker roles.
CREATE TABLE pulseiq.oidc_identity_bindings (
    issuer text NOT NULL CHECK (length(issuer) BETWEEN 1 AND 2048),
    subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 255),
    actor_id uuid NOT NULL REFERENCES pulseiq.actors (actor_id),
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (issuer, subject)
);

CREATE TABLE pulseiq.oidc_login_transactions (
    transaction_id uuid PRIMARY KEY,
    state_digest bytea NOT NULL UNIQUE CHECK (octet_length(state_digest) = 32),
    nonce text,
    code_verifier text,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    status text NOT NULL CHECK (status IN ('pending', 'consumed', 'failed')),
    revision integer NOT NULL CHECK (revision > 0),
    completed_at timestamptz,
    failure_code text CHECK (length(failure_code) BETWEEN 1 AND 120),
    CHECK (expires_at > created_at),
    CHECK (
        (status = 'pending' AND nonce ~ '^[A-Za-z0-9_-]+$' AND length(nonce) BETWEEN 32 AND 256
         AND code_verifier ~ '^[A-Za-z0-9._~-]{43,128}$'
         AND nonce IS NOT NULL AND code_verifier IS NOT NULL
         AND completed_at IS NULL AND failure_code IS NULL)
        OR (status IN ('consumed', 'failed') AND nonce IS NULL AND code_verifier IS NULL
            AND completed_at IS NOT NULL AND completed_at BETWEEN created_at AND expires_at
            AND ((status = 'consumed' AND failure_code IS NULL)
                 OR (status = 'failed' AND failure_code IS NOT NULL)))
    )
);

CREATE TABLE pulseiq.authentication_events (
    event_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    action text NOT NULL CHECK (action = 'oidc.login'),
    outcome text NOT NULL CHECK (outcome IN ('succeeded', 'failed')),
    reason_code text NOT NULL CHECK (length(reason_code) BETWEEN 1 AND 120),
    request_id text NOT NULL CHECK (length(request_id) BETWEEN 1 AND 256),
    transaction_id uuid NOT NULL UNIQUE REFERENCES pulseiq.oidc_login_transactions (transaction_id),
    actor_id uuid REFERENCES pulseiq.actors (actor_id),
    session_id uuid UNIQUE REFERENCES pulseiq.sessions (session_id),
    CHECK ((outcome = 'succeeded' AND actor_id IS NOT NULL AND session_id IS NOT NULL)
        OR (outcome = 'failed' AND actor_id IS NULL AND session_id IS NULL))
);

CREATE FUNCTION pulseiq.guard_oidc_transaction() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status <> 'pending'
       OR NEW.status NOT IN ('consumed', 'failed') OR NEW.revision <> OLD.revision + 1
       OR NEW.transaction_id <> OLD.transaction_id OR NEW.state_digest <> OLD.state_digest
       OR NEW.created_at <> OLD.created_at OR NEW.expires_at <> OLD.expires_at THEN
        RAISE EXCEPTION 'Invalid login transaction transition' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION pulseiq.guard_oidc_transaction() FROM PUBLIC;
CREATE TRIGGER oidc_login_transaction_guard BEFORE UPDATE OR DELETE ON pulseiq.oidc_login_transactions
    FOR EACH ROW EXECUTE FUNCTION pulseiq.guard_oidc_transaction();
ALTER TABLE pulseiq.oidc_login_transactions ENABLE ALWAYS TRIGGER oidc_login_transaction_guard;
CREATE TRIGGER authentication_events_append_only BEFORE UPDATE OR DELETE ON pulseiq.authentication_events
    FOR EACH ROW EXECUTE FUNCTION pulseiq.reject_audit_mutation();
ALTER TABLE pulseiq.authentication_events ENABLE ALWAYS TRIGGER authentication_events_append_only;

ALTER TABLE pulseiq.oidc_identity_bindings ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.oidc_identity_bindings FORCE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.oidc_login_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.oidc_login_transactions FORCE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.authentication_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE pulseiq.authentication_events FORCE ROW LEVEL SECURITY;

CREATE POLICY oidc_binding_auth_read ON pulseiq.oidc_identity_bindings FOR SELECT TO pulseiq_auth USING (true);
CREATE POLICY oidc_transaction_auth_read ON pulseiq.oidc_login_transactions FOR SELECT TO pulseiq_auth USING (true);
CREATE POLICY oidc_transaction_auth_insert ON pulseiq.oidc_login_transactions FOR INSERT TO pulseiq_auth
    WITH CHECK (status = 'pending' AND revision = 1);
CREATE POLICY oidc_transaction_auth_finish ON pulseiq.oidc_login_transactions FOR UPDATE TO pulseiq_auth
    USING (status = 'pending') WITH CHECK (status IN ('consumed', 'failed'));
CREATE POLICY authentication_event_auth_insert ON pulseiq.authentication_events FOR INSERT TO pulseiq_auth WITH CHECK (true);
CREATE POLICY session_auth_insert ON pulseiq.sessions FOR INSERT TO pulseiq_auth
    WITH CHECK (status = 'active' AND revision = 1 AND revoked_at IS NULL);
CREATE POLICY session_auth_read ON pulseiq.sessions FOR SELECT TO pulseiq_auth USING (true);

REVOKE ALL ON pulseiq.oidc_identity_bindings, pulseiq.oidc_login_transactions, pulseiq.authentication_events FROM PUBLIC;
GRANT USAGE ON SCHEMA pulseiq TO pulseiq_auth;
GRANT SELECT ON pulseiq.oidc_identity_bindings TO pulseiq_auth;
GRANT SELECT, INSERT ON pulseiq.oidc_login_transactions TO pulseiq_auth;
GRANT UPDATE (status, revision, completed_at, failure_code, nonce, code_verifier)
    ON pulseiq.oidc_login_transactions TO pulseiq_auth;
GRANT INSERT ON pulseiq.authentication_events TO pulseiq_auth;
GRANT SELECT, INSERT ON pulseiq.sessions TO pulseiq_auth;

COMMIT;
