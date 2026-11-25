# PulseIQ product goal and delivery phases

Created: 2026-11-02. This is the delivery goal and proposed acceptance plan. Customer, jurisdiction, provider, budget, and release approvals remain decisions to record; this document does not approve them.

## Goal

Evolve PulseIQ from a CSV-based demonstration into a governed portfolio operations workspace where finance and risk teams connect recurring data, validate it, investigate findings, assign human actions, track outcomes, and produce defensible reports.

Scope expansion requested on 2026-11-02: serve diverse business functions and source systems, rather than specializing exclusively in lenders. Deliver through shared foundations and separately accepted business modules. See `business_modules_and_connectors.md`. The original portfolio journey remains a required capability within the broader workspace.

Core journey: connect → validate → activate → analyze → investigate → act → track outcomes → report.

Implementation checkpoint 2026-11-15: team search/assignment/due views and exact-source
outcome comparisons, recurring-source scheduler/adapters and a temporary four-module
business workbench are implemented. See [remaining delivery work](remaining_work.md)
for the live-service and retained-business boundaries, and
[release acceptance](release_acceptance.md) for the evidence that still earns done.

## Default experience — temporary first (accepted 2026-11-03)

Open directly into an anonymous, memory-backed workspace. No login or connected database is required for supported analysis, interactive charts, quality checks, and downloads. Saving is an explicit optional upgrade, not an entry requirement. Existing identity and tenant controls apply to retained/shared workspaces only.

Deliver in this order:

1. **Temporary workspace:** make session handling visible, offer dataset and report downloads, and provide a clear/reset action. Done when separate sessions cannot access each other's working state, reset removes dataset/model/widget references, and downloads work without an account. Processing uses server memory; disconnection is not an immediate or secure-erasure promise. Current prototype data-safety restrictions still apply.
2. **Broader temporary analysis:** extend supported business modules and bounded file formats with interactive charts, evidence drill-down, accessible tables, and exportable results. Done when each supported workflow completes without durable storage, with explicit input limits and truthful unsupported states.
3. **Optional retained workspaces:** add an explicit save/connect flow, authorized storage credentials, retention/deletion choices, and a review of exactly what will be saved. Done when a user can opt in, return to saved work, revoke a connection, and delete retained data under documented backup policies. No silent migration of temporary data; do not expose an unfinished connection as a working feature.
4. **Recurring and shared operations:** schedules, collaboration, durable action history and monitoring require optional retained storage. Done when permissions, recovery, refresh history and retention controls meet the phase acceptance criteria below.

The original governed-workspace phases below remain the durable track. Their sign-in, return-after-logout, and cross-session requirements must not block anonymous temporary use. A hosted release also needs verified session expiry, upload/download lifecycle, infrastructure logging, and host memory/swap/crash-dump policies before stronger non-retention claims.

Interactive visual analysis is essential throughout delivery: linked filters, chart-to-record drill-down, time comparisons, appropriate advanced charts, exact values and accessible alternatives. Each business module's definition of done includes its visual workflow; see `business_modules_and_connectors.md` for chart-specific acceptance.

## Existing completion baseline

Retain the implemented synthetic-data demo: responsive workspace, bounded CSV intake, quality assessment, governed metrics, evidence-backed rules, guarded model exploration, deterministic assistant, and HTML/PDF reporting. Identity, storage, jobs, mapping, validation, and warning-override foundations exist but require application integration and operational acceptance. See `current_baseline.md` for evidence and verification limits.

## Phase 0 — Agree the pilot and measurable scope

Deliver a bounded pilot brief, representative synthetic/de-identified source schemas, metric glossary, accepted data semantics, permission matrix, and release acceptance checklist. Product audience spans business functions; select representative pilot workflows for each module before committing domain-specific behavior or jurisdiction requirements. Lending is one module rather than the entire product identity.

Done when a named product owner accepts the audience, country, first workflow, data purpose, source systems, row grain, currencies/time semantics, outcome definitions, privacy boundaries, budget, operating targets, and pilot success thresholds. Every unresolved decision has an owner and blocks only its dependent work. No live customer data is needed for this phase.

## Phase 1 — Trusted, persistent data workspace

Deliver managed login, current-membership authorization, isolated workspaces, persistent dataset/version history, quarantine and background ingestion, mapping confirmation, effective-quality review and audited warning overrides, reusable mapping templates, activation, and typed analytical artifacts. Present honest loading, failure, permission, retry, and expiry states.

Done when an authorized analyst can sign in, submit representative data, inspect validation, confirm semantics, activate an eligible immutable version, return after logout, and reproduce its metrics/report lineage. Automated adversarial checks prove cross-workspace denial, session revocation, idempotent jobs, immutable evidence, override expiry, non-overrideable blocks, concurrent activation safety, and recovery from failed processing. No failed or inactive version can silently feed downstream analysis. Run the configured quality/security gates with required service-backed coverage.

## Phase 2 — Investigation and team action

Deliver case creation from a flag or finding, evidence snapshots, assignments, notes, allowed status transitions, due dates, reason-required dispositions, immutable action history, saved views, and report history. Prioritize the Overview around changes, open work, and overdue actions.

Done when a reviewer can open a finding, inspect its source/rule evidence, assign it, record an action, resolve or reopen it, and reconstruct who changed what and why. Permissions and separation of duties are enforced on the server. Concurrent edits, stale evidence, unauthorized transitions, and audit failure have tested behavior. Saved work survives a new session. Case resolution does not rewrite source data or constitute an automatic lending decision.

## Phase 3 — Recurring data and monitoring

Deliver bounded Excel intake, a read-only Google Sheets connection, and one operational connector selected from pilot demand. Reuse the same governed ingestion path. Add scheduled refresh, credential revocation, sync status, reconciliation, duplicate protection, and owner-configured alerts. A generic ingestion API or read-only database connector follows only if it is the selected pilot source.

Done when each supported source produces traceable versions without manual CSV conversion; scheduled refreshes are idempotent; partial/failed syncs preserve the last valid version and expose staleness; reconciliation explains missing or duplicate records. Revocation stops future access. Alerts identify the source, threshold, period, evidence, and responsible owner, deduplicate repeats, and respect approved recipients and permissions. Connector-specific privacy and operational acceptance is recorded.

## Phase 4 — Portfolio change and outcome intelligence

Deliver period comparisons, branch/product/region/cohort views where supported by confirmed semantics, concentration analysis, and outcomes linked to recorded interventions. Add forecasts and stress scenarios only for a validated pilot question, with explicit assumptions, uncertainty, and reference baselines. Extend the assistant with authorized evidence navigation and reviewable investigation drafts.

Done when an analyst can explain a period change, inspect contributing records and definitions, compare consistent cohorts, and evaluate matured outcomes without rewriting historical evidence or claiming causality from an observational comparison. Missing/incomparable evidence is explicit. Any forecast beats or transparently compares against an agreed baseline on held-out data and exposes limitations. Assistant outputs trace to authorized evidence; mutations require explicit confirmation and existing permissions. Credit-model promotion remains a separate independent governance gate.

## Phase 5 — Controlled pilot and release acceptance

Deliver an approved pilot environment, onboarding and support guidance, telemetry/alerts, retention/deletion/legal-hold controls, restore and rollback exercises, accessibility verification, and recorded security/privacy acceptance. Validate the full workflow with intended users and representative data under approved handling conditions.

Done when a pilot analyst completes refresh → quality review → activation → investigation → assigned action → resolution → outcome comparison → traceable report across separate sessions. The pilot meets the success thresholds agreed in Phase 0. Tenant abuse tests, service-backed quality/security checks, required manual accessibility checks, restore/rollback, incident ownership, and operational targets have acceptance evidence. All release blockers are closed; remaining non-blocking limitations have owners and are visible. Only then call the defined pilot release complete.

## Completion rules

- A screen, enum, adapter, or passing unit test alone does not finish a user capability.
- Each phase needs requirement-linked acceptance cases, implementation, automated checks, applicable authorization/audit/privacy/accessibility evidence, operational guidance, and product-owner acceptance.
- Historical test results are evidence of prior work; rerun the applicable gates for the delivered release. Do not waive the configured coverage gate because infrastructure tests were skipped.
- Foundations can be built before provider/customer decisions, but dependent deployment and real-data handling wait for those decisions and approvals.
- Do not promise dates before scope, ownership, environment, and budget are known. Prioritize phases 0–2; select phase 3 integrations using pilot demand. Phase 4 must not delay a useful, trusted operational workflow.
- Final success is the accepted end-to-end pilot journey, not the number of connectors, charts, or models.

## Immediate next work

Record the Phase 0 decision checklist and acceptance owners. In parallel, restore the locked Python 3.12 verification environment and specify the effective-quality API/UI slice against the existing services. Use `current_baseline.md` to avoid rebuilding completed demo features. No production rewrite, provider purchase, publication, or real-data deployment is authorized merely by this plan.
