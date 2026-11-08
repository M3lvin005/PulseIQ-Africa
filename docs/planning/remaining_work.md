# Remaining delivery work — 2026-11-05

The product goal remains active. Temporary use is the default; retained/shared use is optional. Existing tests establish component behavior, not production or pilot completion.

## Available now

- Anonymous session-memory workspace, bounded CSV and values-only Excel worksheet intake, validation, privacy-filtered downloads and clear/reset.
- Portfolio metrics, interactive filtering/comparisons and chart drill-down, risk evidence, guarded model exploration, temporary investigations and action-linked outcome observations, HTML/PDF reports.
- Clean visual foundations and approved PulseIQ identity. New modules still need their own visual and interaction acceptance.
- Tested components for sign-in, tenant permissions, durable uploads/jobs/mapping/validation, quality review, warning acknowledgements and saved investigations.
- PostgreSQL activation history and conflict-safe current selections, protected preview/activation/current-source APIs, activation review controls and permitted workspace navigation tested against the database. These are composed components; the retained host and complete user journey are still unfinished.
- Optional retained-host lifecycle and route composition, exact-version analytical byte reads, and append-only saved outcome persistence now have local implementations and focused verification. The host is not deployed; complete saved intake, interactive analysis/report history and operational acceptance remain open. See the [saved-host runbook](saved_host_runbook.md).

## Delivery order and completion criteria

| Priority | Remaining work | What counts as done |
| --- | --- | --- |
| 1 | Complete the saved-workspace journey | Explicit save/connect choice; working host/provider configuration; signed-in entry; upload, validation review and activation controls; recovery from stale revisions and uncertain responses; return to saved work. Temporary use remains independent. |
| 2 | Bind saved analysis and reports to active data | Charts, investigation evidence, outcomes and exports resolve the selected immutable version and disclose lineage, warning state and evaluation time. Invalid/inactive sources cannot silently feed analysis. |
| 3 | Finish saved team workflows | Search/history, current assignments and due work, permitted actions, durable outcome observations and saved report history work across sessions. Concurrent changes and access revocation have clear recovery. |
| 4 | Add recurring connections | Read-only Sheets and a pilot-selected operational/database/API source feed the same validation pipeline. Scheduling, refresh history, stale/failed syncs, duplicate protection, reconciliation, credential revocation and approved alerts work end to end. Further connectors follow the shared contract. |
| 5 | Expand business coverage and visual intelligence | Accepted schemas/metrics for sales, finance, operations and other selected modules; appropriate advanced charts, linked filters, comparison/drill-down, exact tables and export support. Forecasts/scenarios require validated questions and uncertainty checks. |
| 6 | Complete controlled-release acceptance | Named pilot owner and agreed data/outcome contracts; hosting, privacy/retention/deletion policies; session/upload expiry; backup/restore and rollback drills; telemetry/support; live accessibility and representative analyst acceptance. |

## Decisions that remain open

Pilot owners still need to accept representative business workflows, country/jurisdiction, source semantics, outcome definitions, operating targets, provider/hosting arrangements and retention/backup policy. These decisions block dependent release claims, not ongoing implementation of shared foundations.

The final acceptance remains a representative analyst refreshing a portfolio, investigating an issue, assigning/resolving an action, comparing outcomes and producing a reproducible report with tenant isolation and tested recovery. Demo features, a passing suite or isolated APIs alone do not satisfy it.
