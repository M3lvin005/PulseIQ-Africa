# Optional saved host

The anonymous Streamlit workspace remains independent. It never loads these
credentials, and signing in does not upload or migrate temporary data.

The separate retained host composes sign-in, workspace discovery, saved cases,
quality review and dataset activation. This is a local implementation milestone;
it does not complete the saved upload, analysis, report or recurring-source journey.

## Configuration and startup

Use the existing production security settings plus:

| Setting | Requirement |
| --- | --- |
| `PULSEIQ_DATABASE_URL` | Verified-TLS PostgreSQL URL with the direct `pulseiq_app` login |
| `PULSEIQ_AUTH_DATABASE_URL` | Same database, separate direct `pulseiq_auth` login |
| `PULSEIQ_LOGIN_BINDING_KEY_B64` | Independent random secret of at least 32 bytes |
| `PULSEIQ_CURSOR_SIGNING_KEY_B64` | Another independent random secret of at least 32 bytes |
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
