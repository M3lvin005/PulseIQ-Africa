# Remaining delivery work — 2026-11-15

Temporary use is the default; retained/shared use is optional. Existing tests establish local behavior, not production or pilot completion. Current scope is the next phase: team workflows, recurring connections, business modules and release readiness.

## Available now

- Anonymous session-memory workspace, bounded CSV and values-only Excel worksheet intake, validation, privacy-filtered downloads and clear/reset.
- Portfolio metrics, interactive filtering/comparisons and chart drill-down, risk evidence, guarded model exploration, temporary investigations and action-linked outcome observations, HTML/PDF reports.
- Clean visual foundations and approved PulseIQ identity. New modules still need their own visual and interaction acceptance.
- Tested components for sign-in, tenant permissions, durable uploads/jobs/mapping/validation, quality review, warning acknowledgements and saved investigations.
- PostgreSQL activation history and conflict-safe current selections, protected preview/activation/current-source APIs, activation review controls and permitted workspace navigation tested against the database. These are composed components; the retained host and complete user journey are still unfinished.
- Optional retained-host lifecycle, saved CSV intake/mapping/job status, validation/activation navigation, exact-version interactive analysis/downloads, immutable saved report history and audited sign-out are implemented and locally tested. A separate scan/normalization/validation worker is runnable. The host is not deployed; real provider/storage/scanner setup and live browser/operational acceptance remain open. See the [saved-host runbook](saved_host_runbook.md).
- The user delegated the environment choice. An isolated persistent local pilot is now prepared with generated private credentials/TLS, real OTP identity, database/bootstrap, S3-compatible storage, scanner and supervised worker. Its configuration and database bootstrap pass verification. **Launch is still blocked by machine setup:** a working Linux container runtime, local hostnames and explicit CA trust. See the [pilot guide](../../deploy/pilot/README.md); no services have been declared live.
- [Team workflows](team_workflows.md) now include server-side search, assigned-to-me/status/due-work filters, filter-bound pagination, durable outcome cohort charts and matched-capture comparisons. Existing authorized assignments/actions/history are reused across sessions.
- [Recurring sources](recurring_sources.md) now have read-only Sheets, PostgreSQL and HTTPS JSON adapters, durable due times/leases, deterministic reconciliation, bounded retries, pause/resume/force-replay and authenticated in-app status/alerts. Exact fetched versions enter the existing quarantine/scan pipeline; activation stays explicit. Real source credentials, supervisor scheduling and provider acceptance are not configured.
- [Business modules](business_modules.md) now provide independent temporary CSV/Excel intake for sales, inventory, operations and finance, explicit definitions, advanced interactive charts, scoped filters/drill-down, comparisons and exact exports. They do not require portfolio fields. Retained generic business schema activation/report history remains a separate extension.
- [Release tooling](release_acceptance.md) now checks fresh scoped evidence and artifact hashes, produces read-only reference/hold-aware retention plans and encrypts/verifies/recovers bounded export bundles. It does not execute source deletion, capture live backups or claim service recovery/accessibility/real-user acceptance.

## Delivery order and completion criteria

| Priority | Remaining work | What counts as done |
| --- | --- | --- |
| 1 | Verify the saved-workspace journey on real services | Local implementation and isolated database journey pass. Configure and verify real OIDC, database/Redis, S3/CORS/IAM and scanner/supervisor; verify upload, review, activation, sign-out and return in a browser. Temporary use remains independent. |
| 2 | Accept saved charts and reports in the browser | Exact-version readers, interactive line/bar/change views, exact tables, HTML/PDF/JSON downloads and immutable report history are implemented and tested. Verify actual chart/keyboard behavior, accessible alternatives and reports with intended users. |
| 3 | Accept saved team workflows live | Implementation and client/database checks cover search/history, assignments/due work and exact-cohort outcome comparisons. Verify fresh-session use, concurrent changes and revocation with actual provider sessions and intended users. |
| 4 | Connect and accept recurring sources | Configure real read-only provider accounts and restricted egress, rotate Sheets credentials, run the refresh supervisor, then test scheduled updates, stale/failed alerts, downstream failure replay and reconciliation through scan/review/activation. Automatic Sheets refresh-token exchange and additional provider dialects remain extensions. |
| 5 | Accept and retain business modules | Temporary four-module workbench is implemented. Owners must accept source grain/units/definitions; add governed generic schemas/capabilities to retained intake, activation and immutable reports before claiming saved cross-module analysis. Verify charts/filters/exports with representative business data. |
| 6 | Complete controlled-release acceptance | Collect every real artifact in the release evidence register: approved retention/erasure and holds, consistent live backup/restore and rollback, actual assistive-technology/zoom checks, telemetry/support and representative analyst workflow. Retention planning and encrypted file recovery alone do not satisfy those checks. |

## Decisions that remain open

Pilot owners still need to accept representative business workflows, country/jurisdiction, source semantics, outcome definitions, operating targets, provider/hosting arrangements and retention/backup policy. These decisions block dependent release claims, not ongoing implementation of shared foundations.

The final acceptance remains a representative analyst refreshing a portfolio, investigating an issue, assigning/resolving an action, comparing outcomes and producing a reproducible report with tenant isolation and tested recovery. Demo features, a passing suite or isolated APIs alone do not satisfy it.
