# Optional saved host

The anonymous Streamlit workspace remains independent. It never loads these
credentials, and signing in does not upload or migrate temporary data.

The separate retained host composes sign-in, workspace discovery, explicit saved
CSV intake, mapping and job status, validation review, activation, interactive
analysis, immutable report history, saved cases and sign-out. Real services must
be configured before this journey can run outside the isolated tests. Recurring
sources and release acceptance remain separate work.

## Configuration and startup

Use the existing production security settings plus:

| Setting | Requirement |
| --- | --- |
| `PULSEIQ_DATABASE_URL` | Verified-TLS PostgreSQL URL with the direct `pulseiq_app` login |
| `PULSEIQ_AUTH_DATABASE_URL` | Same database, separate direct `pulseiq_auth` login |
| `PULSEIQ_LOGIN_BINDING_KEY_B64` | Independent random secret of at least 32 bytes |
| `PULSEIQ_CURSOR_SIGNING_KEY_B64` | Another independent random secret of at least 32 bytes |
| `PULSEIQ_FILENAME_BINDING_KEY_B64` | Independent random secret of at least 32 bytes for filename HMACs |
| `PULSEIQ_OIDC_MFA_AMR_VALUES` | Explicit comma-separated verified MFA markers accepted from the chosen provider |
| `PULSEIQ_OIDC_CLIENT_AUTH_METHOD` | `none` or `client_secret_post` |
| `PULSEIQ_OIDC_CLIENT_SECRET` | Required only for `client_secret_post`; obtain from the provider |
| `PULSEIQ_NORMALIZED_BUCKET` | Explicit DNS-compatible normalized-artifact bucket, using letters, digits and hyphens |
| `PULSEIQ_AWS_REGION` | Explicit region for the object-storage client |
| `PULSEIQ_EXPECTED_BUCKET_OWNER` | Twelve-digit AWS account ID checked on object reads |

No example credentials or default secrets are provided. Configure secrets through
the chosen host's secret store. Never place credentials in browser forms or source
control. Structural acceptance-reference checks do not establish human approval.

Run `python -m pulseiq.saved_cli check-config` to validate configuration without
opening connections. Run `python -m pulseiq.saved_cli serve --port 8502` to start
the separate host, after infrastructure has been provisioned and migrations
reviewed/applied by an operator. The `pulseiq-saved` installed command is equivalent.

The host binds only to loopback. A separately configured HTTPS reverse proxy must
preserve the configured Host header and suppress callback query strings in its
logs. The launch command disables application access logs, forwarded-header trust
and the server banner. No deployment or reverse-proxy configuration is performed
by starting it. Secure cookies require the configured HTTPS origin.

Startup checks the actual direct database identities, dangerous privileges and
memberships, ownership, and forced row security on critical tables. It never
creates roles, applies migrations or uses `SET ROLE`. Dedicated bounded pools and
the shared Redis limiter must become ready; partial startup closes resources and
fails with a secret-safe error. No memory limiter or demo session is substituted.
The object client has bounded connections, timeouts and retries and closes on
shutdown. Give the retained web host read-only access to the required normalized
prefixes; upload, normalization and scanning workers use separate permissions.
Credentials come from the configured host identity, never from a browser input.
Saved intake additionally needs constrained upload signing and HEAD access on the
quarantine prefix. Restrict its object writes to that prefix; it must not write
normalized artifacts. The worker uses its own identity and permissions. Current
adapters support AES256 object encryption, not KMS-only bucket policies.

## Complete the live connection

No saved-service environment settings were present during the local implementation.
An operator must supply and verify these before claiming live completion:

1. Provision the PostgreSQL database and separate app, auth, worker and migration
   identities. Review and apply migrations through `0015_saved_reports.sql`.
   Application startup never applies migrations or provisions users.
2. Configure the chosen OIDC provider, exact HTTPS callback, verified MFA markers,
   operator-approved issuer/subject bindings, workspace memberships and independent
   secrets. No demo account or login bypass exists.
3. Configure shared TLS Redis and the quarantine, clean-original and normalized
   buckets with correct owner, region, encryption and permissions. The browser
   upload is restricted to the exact regional quarantine origin. Its S3 CORS
   policy must allow POST from the exact saved-app origin; it sends no app cookies.
   This host currently supports the commercial AWS endpoint partition.
4. Run the isolated scan/normalization/validation worker with its own credentials
   and a real local ClamAV daemon; see [worker operation](saved_worker_runbook.md).
   A queued upload is never displayed as scanned or validated merely because the
   web host started.
5. Terminate HTTPS at the configured origin and preserve Host. Suppress callback
   query strings in proxy logs. Set `PULSEIQ_SAVED_APP_ORIGIN` on the temporary
   Streamlit host only when this connection is available. That setting adds a
   link to `/saved`; it does not initialize storage or transfer session data.
6. Verify the complete steward intake/validation/activation and analyst
   analysis/report journey, sign-out/re-sign-in, access revocation and failure
   recovery with representative approved data. Record actual retention terms,
   accessibility and operating acceptance before a pilot release.

## User journey and supported boundaries

From **Saved workspaces**, sign in and choose a permitted workspace. A data steward
can choose **Save or resume an upload**, review the CSV and explicitly confirm
saving. The file goes to quarantine; refresh shows actual background progress.
After a clean scan and normalization, confirm column semantics and request
validation. Open the completed validation evidence, then choose eligible
analytical capabilities and activate the exact version.

An authorized analyst opens **Open active analysis** and selects transactions,
customers or outcomes. Charts and exact tables share the selected source and
disclose its lineage, warnings and evaluation time. Monetary totals require
confirmed amount, period and complete currency semantics. Missing calendar
months remain gaps. HTML and JSON downloads recheck the expected activation;
a changed version produces a conflict instead of silently switching sources.

Choose **Save report** to explicitly retain the exact aggregate snapshot and
standalone HTML. **Saved report history** supports permitted report readers
without granting dataset access; historical downloads return stored bytes even
after a newer source becomes active. Report history stores no source rows.
**Sign out of this session** uses a confirmation form and audited server-side
revocation. Signing out does not delete retained records.

Temporary CSV/Excel analysis remains independent. Saved intake currently accepts
CSV only. Retained PDF artifacts, retention/deletion controls and additional
connectors are not delivered by this milestone.

## Verification boundary

Focused tests cover configuration denial, secret-safe failures, launch options,
startup/cleanup, route composition and request rejection before/after readiness.
Disposable PostgreSQL tests verify persistence and role behavior separately.

Before a live pilot, verify real provider MFA/subject provisioning, HTTPS/proxy
behavior, role grants, Redis failures, object-storage/scanning/worker integration,
recovery, retention/deletion and actual browser/accessibility journeys. Neither a
configuration check nor a passing component suite satisfies these gates.

The lifecycle follows the official [Starlette lifespan documentation](https://starlette.dev/lifespan/)
and [Psycopg pool lifecycle](https://www.psycopg.org/psycopg3/docs/advanced/pool.html).
Launch logging and proxy choices follow [Uvicorn settings](https://uvicorn.dev/settings/).
