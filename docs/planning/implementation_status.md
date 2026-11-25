# Implementation Status

## Team, recurring sources, business modules and release evidence — 2026-11-15

Status: **implementation expanded; live providers and controlled-release acceptance remain open**.

- Saved investigations now support bounded server-side finding/member/case-ID search, mine/everyone, lifecycle and UTC due-work filters. Continuation cursors bind the exact filters. Existing tenant/session/role checks, assignments and optimistic action history are preserved. Outcome review adds distinct-record cohort transition charts, exact tables, matched saved-capture comparison and privacy-filtered JSON. Different source cohorts are never pooled into a rate. See `team_workflows.md`.
- Read-only recurring Sheets, PostgreSQL and HTTPS JSON sources have explicit operator definitions and environment secret references. Migration 0016 adds scoped durable schedules and histories; fenced leases, unchanged detection, key/row-hash reconciliation, bounded retries, credential/schema pause, resume and explicit replay enter the existing quarantine/scan pipeline atomically. No activation occurs automatically. Connections status/control is composed into the retained host and workspace navigation, including stale and downstream failed/quarantined state. Provider fetches use verified TLS, bounded payloads and restricted destinations; PostgreSQL values are bounded before client materialization. See `recurring_sources.md` for actual credential/supervisor setup still required.
- The anonymous app now has independent sales, inventory, operations and finance uploads without portfolio-required fields. Confirmed mappings/grain/units feed linked filters, category drill-down, monthly comparisons, waterfalls, stock exposure and weighted attainment heatmaps, exact tables and reproducible formula-safe CSV exports. Inventory uses the latest complete selected snapshot, rates are not summed, missing data remains unavailable, and provenance hashes original canonical evidence rather than formula-neutralized exports. More → Explore business modules provides phone discovery. Clear workspace removes business widget/upload state while preserving other sessions. Retained generic business activation/report history is explicitly not implemented; see `business_modules.md`.
- Release evidence CLI requires ten explicit fresh, scoped, hashed acceptance artifacts; a local pass cannot accept production. Retention CLI produces reference/hold-aware dry-run plans only. Encrypted recovery bundles authenticate manifest/file names/bytes, enforce bounded portable paths and recover into a new private directory without executing SQL or replacing existing data. These tools do not establish physical deletion or live database/object/identity recovery. See `release_acceptance.md`. Running the empty acceptance template currently returns not ready with all actual acceptance checks missing.
- Independent review fixed oversized database-cell transfer, failed-import replay, database-clock lease fencing, strict archive/JSON validation, path conflicts and a business fingerprint collision. Connections client controls now have a 15-second timeout and explicit reload-after-uncertain-result guidance, with executable success/rejection/lost-response/timeout/duplicate-press checks in CI.
- Verification: fresh full regression checkpoint **1,197 passed, 4 skipped, 91.21% branch-aware coverage**, including all nine new core modules in the existing 90% gate (`output/verification/next_phase_full_2026-11-15.log`). Final focused rerun after the downstream-status/business refinements: **204 passed, 1 Windows directory-symlink capability skip** (`next_phase_final_targeted_2026-11-15.log`), including real PostgreSQL team/recurring/host checks, 66 recurring unit/API/adapter/CLI tests, 23 business engine tests, 10 Streamlit AppTest cases and recovery/release checks. The full suite's other three skips require external Redis/S3 services. Both disposable database servers were stopped and temporary password files removed. All shipped JavaScript checks pass, including connection timeout/recovery behavior. No service/browser acceptance is inferred from these results.
- Ruff/format currently passes 240 Python files; strict mypy passes 133 source files; lock check and package build pass. The wheel includes the new connections asset and business modules and excludes private pilot files. The configured medium/high source scan reports zero findings/errors. The 5,000-row representative smoke check passes. No real provider credentials were configured, scheduler enabled or services deployed.
- Prepared first-start pilot bootstrap now includes migration 0016 with credentials preserved; no existing database was mutated. An existing PostgreSQL volume still requires the additive migration. The machine's runtime/hostname/CA prerequisites remain unchanged. Actual source acceptance, retained generic business schemas, approved erasure, live recovery, assistive-technology/zoom testing and representative analyst verification remain open.

## Chosen local pilot environment — 2026-11-15

Status: **private bundle prepared and locally verified; services have not been launched because this machine lacks the required runtime and local configuration**.

- Selected a local acceptance environment now, preserving the existing PostgreSQL/OIDC/S3 interfaces for a later managed deployment. The decision is in `local_pilot_decision.md`. No cloud accounts, purchases, production region or release approval were created.
- Added a portable nine-service Compose bundle with digest-pinned PostgreSQL, Valkey, Keycloak, SeaweedFS, ClamAV and TLS edge, plus app/bootstrap/worker services. Only `127.0.0.1:443` is published; backend services are private and the scanner alone has update egress. The worker has a real four-minute process deadline. Database and object metadata/data use persistent volumes; actual restart retention still needs live acceptance.
- Added separate explicit `local-pilot` loaders, fixed private endpoints and local-CA verification. The production loader still rejects this mode. Generated files are protected under ignored `.pulseiq-pilot/`, excluded from the build context, and preserved on repeated preparation. No Windows features, hosts entries or trust stores were changed. Pilot users must change their initial password and enroll actual OTP; no server sessions or constant MFA claims are seeded.
- Added a real-endpoint storage contract probe covering signed POST, checksum/size rejection, trusted HEAD metadata, conditional writes, copying and exact bytes. It cleans only its own UUID-scoped objects and reports owner-header enforcement separately; it never grants production acceptance. Bootstrap waits through bounded service warm-up and refuses a failed probe.
- Actual generated SQL bootstrap passed against disposable PostgreSQL 18.6: all 15 migrations, three restricted direct runtime logins and two exact authoritative identity bindings verified (`output/verification/pilot_database_bootstrap_2026-11-14.json`). This is database evidence, not container/TLS acceptance. The disposable server was stopped and its temporary credential file removed.
- The official Compose 5.7.1 parser, downloaded to temporary storage and verified against the publisher SHA-256, accepts the real generated configuration with `config --quiet` without printing environment secrets or launching services (`pilot_compose_validation_2026-11-14.json`). Static tests guard real OTP/PKCE, image pins, network isolation, private mounts, source persistence and deadline wiring. CI now prepares and validates the bundle and scans the shipped probe.
- Fresh full regression: **1,026 passed, 3 external-service skips, 91.27% branch-aware coverage** (`pilot_recheck_full_2026-11-15.log`); targeted PostgreSQL journey: **8 passed**. Final startup refinements (bounded 5xx retry, explicit local storage account metadata and certificate expiry detection) additionally pass **89 focused pilot/host/worker tests**. Strict mypy passes 123 source files, Ruff/formatting passes 220 Python files, and the configured medium/high source scan reports no findings. Its one narrow B104 annotation covers the private-container listener; standalone serving remains loopback-only and the Compose network/publication tests guard that boundary.
- A prior target run ended with a connection timeout and a 13-hour recorded duration. It is retained in `pilot_final_targeted_2026-11-14.log`; the fresh disposable rerun passed without relaxing timeouts. No container runtime, real provider OTP, S3, scanner or browser acceptance is inferred from passing source/database tests.
- Current read-only preflight (`pilot_preflight_2026-11-15.json`): bundle prepared and certificates valid, but no local Linux container engine is available, the six pilot hostnames do not resolve and the generated CA is not trusted. The Windows session is not an administrator, WSL status did not report a usable installation, and no active hypervisor was observed. Follow `deploy/pilot/README.md` for administrator WSL/runtime setup, the prepared hosts entry, explicit CA trust, launch and live acceptance. The anonymous app remains untouched by this setup.

## Optional saved journey and exact-version analysis/reports — 2026-11-14

Status: **local implementation and database verification complete for the requested items 1 and 2; real-service and browser acceptance remain open**.

- Composed the optional retained host with explicit saved CSV intake, resumable job/status history, confirmed mapping, validation/activation navigation, exact active-source analysis, saved outcome components, immutable report history and native audited sign-out. Anonymous Streamlit use remains independent. A configured `PULSEIQ_SAVED_APP_ORIGIN` adds navigation only; it never transfers temporary state.
- Added separate direct app/auth pools, actual role/privilege/grant/forced-RLS checks, shared Redis readiness, bounded S3 resources and secret-safe pool logging. Partial startup, shutdown and cancellation clean up resources. The isolated worker owns a dedicated role and actual scan/normalize/validate adapters; real ClamAV, service credentials and an externally enforced process deadline are prerequisites.
- Saved intake requires explicit retention consent, browser checksum and exact scoped storage metadata; direct uploads omit application cookies and allow only the configured regional S3 origin. Reservation/mapping retries preserve the original actor/intent. Actual queued, scanning, mapping, validation, ready and failure states are shown. Saved intake supports CSV; anonymous values-only Excel remains separate.
- Analysis checks current operation permission, exact activation/run/version/mapping/artifact/schema provenance, source checksum and bounded expansion, mapping replay and privacy before returning aggregates. Interactive line/bar/month-to-month change charts use native window/month controls, linked comparisons and exact tables. Missing months remain gaps and invalid currencies/definitions remain unavailable. HTML/JSON report downloads require the expected activation/revision; changing source returns a conflict.
- Migration `0015_saved_reports.sql` adds append-only aggregate snapshots and standalone HTML with matching hashes, nonce, exact lineage and atomic audit. Historical downloads return stored bytes after later source changes. Report readers can discover workspace report history without dataset access. Analyst saves share the activation advisory lock; a redundant pointer row lock was removed because PostgreSQL also applied the steward-only UPDATE RLS policy to that read.
- Full regression on disposable PostgreSQL 18.6: **988 passed, 3 external Redis/S3-dependent skips, 91.73% branch-aware coverage** (`output/verification/saved_journey_final_full_2026-11-14.log`). Targeted journey including actual worker/app/auth role checks: **8 passed** (`saved_journey_final_targeted_2026-11-14.log`). After converting constant SQL projections to driver SQL composition for scanner clarity, all eight database tests passed again (`saved_journey_postscan_targeted_2026-11-14.log`). Every test database was stopped and temporary credential files removed; logs redact disposable passwords.
- Verification also includes strict mypy across 119 source files, Ruff/formatting across 210 Python files, six offline client checks, representative 5,000-row application smoke, a zero-finding medium/high source scan and a locked dependency audit reporting no known vulnerabilities. The wheel includes intake/analysis assets, saved modules and both host/worker launch commands. A subsequent focused analysis-navigation test verifies the report link preserves capability/activation/revision and is absent when history is not composed.
- Earlier targeted failures are retained in the November 13 journey/retry logs: isolated test-helper import, synthetic future test time, an incomplete quarantine fixture, and the actual analyst pointer-lock problem described above. Tests were corrected and the source-lock issue fixed without weakening source/time or permission gates. The first local source scanner invocation selected Python 3.15 and could not build PyYAML; running the pinned scanner under project Python 3.12 succeeded. The initial query-construction findings were code-owned column projections; explicit driver composition cleared them without disabling checks.
- No saved-service environment settings were configured during implementation. Live OIDC provisioning/MFA, PostgreSQL/Redis, bucket owner/IAM/CORS/encryption, a real scanner/supervisor, HTTPS/proxy behavior and representative browser/accessibility acceptance are still required. Retained PDF artifacts, retention/deletion/recovery acceptance, recurring sources and broader business modules are not delivered by this milestone. See `saved_host_runbook.md`, `saved_worker_runbook.md` and `remaining_work.md`.

## Saved-workspace activation review controls — 2026-11-05

Status: **protected review components and navigation implemented; retained host and end-to-end saved analysis remain open**.

- Added the protected activation screen with record/field/quality summaries, collapsed exact lineage, original findings, current pointer, supported-analysis checkboxes, fresh-preview gating and a reason-required confirmation. Unsupported choices are explained and disabled. Shared clean light/dark surfaces and keyboard/status controls preserve the glow-free design.
- Added current-access/CSRF refresh and request recovery that retains the original actor/body/key after an unknown result, survives later expiry/account changes, validates the returned decision and restores retry focus. Pending intent is page-memory only; reload recovery is not claimed. Access failures show sign-in/workspace navigation.
- Workspace run cards expose activation navigation only for composed components and current data-steward permission. Run directory records now include the source dataset ID. New assets are included in wheel package data; offline runtime checks are wired into the Quality workflow.
- Focused HTTP/workspace/service verification: **73 passed**. The expanded disposable PostgreSQL workflow passes, exercising actual preview, protected HTML, fresh-session state, activation/replay/current reads and workspace navigation alongside prior isolation/concurrency/audit checks. Log: `output/verification/activation_review_targeted_2026-11-05.log`; the database was stopped and temporary credential file removed. Offline client recovery and strict mypy across 98 source files pass; full lint/formatting passes across 168 Python files.
- Final full regression on disposable PostgreSQL 18.6: **759 passed, 3 Redis/S3-dependent skips, 92.08% branch-aware coverage**, including the unchanged cold-start/reset and other UI tests. Log: `output/verification/activation_review_final_full_2026-11-05.log`. The database was stopped and temporary credentials removed. Built/inspected `output/verification/activation-review-wheel/pulseiq_africa-0.1.0-py3-none-any.whl` for the API/view and all three activation assets.
- Earlier low-memory checkpoint: **753 passed, 4 UI timeout failures, 3 skips** (`activation_http_full_2026-11-05.log`). A resource observation found about 400 MB free of 16 GB; a diagnostic cold start completed without application errors in 49.72 seconds (`cold_start_2026-11-05.log`). After available memory increased above 7 GB, the complete current-state rerun passed without relaxing test timeouts. The failed checkpoint remains recorded. Pilot-host sizing, cold-start performance and live-browser accessibility acceptance remain open; a passing rerun does not establish those operating targets.
- Next: retained-host/provider/resource composition and explicit storage opt-in, then exact active-version analytical/report binding, durable outcomes/history and recurring-source workflows. Real-user pilot sign-off, agreed contracts, retention/deletion and recovery acceptance remain necessary.

## Protected activation preview and JSON routes — 2026-11-05

Status: **service/HTTP components implemented; saved-workspace activation screens and full application journey remain open**.

- Added a read-only data-steward preview with exact source evidence, original findings, current decision/revision, combined selection eligibility and separate analytical-capability alternatives. Preview neither writes history/audit nor reserves a revision; activation still rechecks the whole command.
- Added protected preview, activation and current-source routes, real PostgreSQL request composition and optional portal routing ahead of the quality fallback. Signed session/current server session, exact Origin/CSRF, actor rate limits, strict bounded JSON, canonical identifiers, no-store/CSP and safe error classification apply. Duplicate/unknown/non-finite fields and ambiguous queries/headers fail closed. No automatic storage consent or login requirement was introduced for temporary use.
- Real-database HTTP verification exposed database-timezone differences between the original response and a replay. Activation response timestamps and state hashes now normalize to UTC. The integration verifies identical replay responses and matching before/after state hashes across replacements, in addition to real preview/create/current routes.
- Focused HTTP/service checks: **64 passed**; related rate-limit checks also passed. Strict mypy passes 97 source files; changed-file lint/formatting pass. Targeted disposable-PostgreSQL workflow passes; the full regression result is recorded below when complete.
- Remaining: activation review/history screens, pending-write/session recovery, saved analysis/report binding, opt-in storage/retained host/provider composition, recurring connectors and operational/pilot acceptance. The consolidated delivery checklist is `remaining_work.md`.

## PostgreSQL dataset activation persistence — 2026-11-03

Status: **persistent activation components implemented and real-database tested; saved-workspace HTTP/UI and downstream composition remain unfinished**.

- Migration 0013 adds immutable activation decisions and a separate revisioned current pointer. Database checks independently enforce exact tenant/source lineage, eligible analytical capabilities, non-overrideable blocks, warning/acknowledgement evidence, matching audit events and allowed pointer transitions. Forced RLS restricts current workspace/member reads and data-steward writes; the app cannot rewrite/delete history. A deferred constraint requires a pointer for committed activation history.
- `PostgresActivationRepository` implements the service transaction port with request-before-dataset advisory lock order, authoritative locked session/member checks, source-version row locks, persisted assessment reconstruction, audited insertion and pointer replacement. Current source reads re-evaluate fitness; quarantined sources are rejected. Browser credential rounding to whole seconds is supported without extending server-session expiry.
- Expanded the real-database validation workflow to exercise activation/readback, competing replacements, identical simultaneous retries, original-revision replay after later switches/fresh sign-in, changed-intent conflict, injected audit rollback, blocked-capability forgery rejected by the database, revocation denial, immutable history and cross-workspace invisibility. The default temporary Streamlit workflow still does not connect to PostgreSQL.
- Verification on disposable PostgreSQL 18.6: **717 passed, 3 Redis/S3-dependent skips, 91.93% branch-aware coverage**. Adapter coverage: 84%; service: 96%; eligibility: 99%. Log: `output/verification/activation_postgres_full_2026-11-03.log`. Targeted database workflow also passes. Strict mypy passes all 96 source files; changed-file lint and formatting pass. The test database was stopped and temporary credential files removed; verification output redacts disposable passwords before storage/display.
- Remaining: protected activation preview/command/current/history routes and controls, actual optional-storage consent and retained-host/provider composition, analytical artifact/report binding, retention/deletion/recovery procedures and live browser/accessibility/pilot acceptance. This is not saved-workspace or production completion; see `dataset_activation_contract.md`.

## Dataset activation command/query service — 2026-11-03

Status: **authorized service rules implemented; PostgreSQL activation persistence and application controls remain open**.

- Added exact-lineage activation commands, current data-steward authorization, bounded revision checks, actor/intent-bound retries, immutable decision/audit construction and one atomic transaction append port. Access is checked before replay and again after evidence loading. The port explicitly requires authoritative session/membership checks, workspace-wide request uniqueness and dataset-pointer locking.
- Added active-source metadata resolution that rechecks current status, exact lineage, selected capabilities, eligibility and warning lifetime, with no silent fallback. Consumers still require their actual operation permission; the application has not yet been wired to the query.
- Forty focused policy/service tests pass, with 96% branch-aware coverage across the two activation modules. Ninety-eight related validation/quality/service tests pass; strict mypy passes all 95 source files; changed-file lint and formatting pass. Test-only transactions exercise competing replacements, identical simultaneous retries and audit rollback, but do not prove PostgreSQL isolation or durable persistence.
- Full regression run on disposable PostgreSQL 18.6: **717 passed, 3 Redis/S3-dependent skips, 91.73% branch-aware coverage**, with the targeted real-database validation/case workflow also passing. Log: `output/verification/activation_service_full_2026-11-03.log`. The test database was stopped and the temporary credential file removed. This checks existing database workflows alongside the new service tests; it does not test a PostgreSQL activation adapter, which does not yet exist. No migration, activation endpoint, saved-workspace completion or production acceptance is claimed. See `dataset_activation_contract.md` for the remaining transaction and integration gates.

## Dataset activation eligibility — 2026-11-03

Status: **capability-specific policy implemented; retained activation workflow still unfinished**.

- Added versioned eligibility evaluation that distinguishes quality-review readiness from selected analytical capabilities. Failed/non-ready sources, unsupported/future validation and missing/contradictory readiness fail closed. Relevant original blocks remain non-overrideable; unrelated domain blocks do not disable a supported analysis.
- Original warnings remain visible. Acknowledgement labels require exact tenant/version/run/issue/rule/definition provenance and current lifetime; expiry never removes original evidence. Warning policy remains subject to pilot acceptance.
- Sixteen focused policy tests and strict module type checking pass. Corrected the offline quality-client fixture to include the required matching validation-run identity; the runtime check now passes and exercises acknowledgement controls and the optional investigation link.
- See `dataset_activation_contract.md` for required transaction, revision, idempotency, authorization, immutable lineage and downstream gates. No activation endpoint, durable active pointer or production completion is claimed. Temporary no-login use remains independent.

## Protected saved-case workflow components — 2026-11-03

Status: **HTTP/UI components implemented and service-backed tested; retained host/provider and live-browser acceptance remain open**.

- Added protected case creation/read/action/history/directory/assignee/session routes with exact signed-session, current membership, CSRF/Origin, strict bounded JSON, actor rate-limit, safe-error and no-store/CSP controls. Cursor pages bind actor/tenant/resource and expire. Mutations return the original committed revision on identical retries; action state is rechecked by the existing case service/database transaction.
- Added recent-case cards, source-finding creation, original-evidence view, permitted action forms, member picker, due dates, resolution dispositions and paged history. UI text/DOM construction avoids user-controlled HTML. Quality-review/workspace links are explicitly enabled only for a composed case component. Auditor case access does not imply underlying dataset access. Anonymous Streamlit use remains separate and temporary.
- Migration 0012 adds operator-managed member aliases and the recent-case index. App-role alias edits are denied; current active/eligible members feed the picker, while audit identity remains the actor UUID. The database integration verifies alias paging and rejects a forged label change.
- Client recovery retains original body/key/account after a lost response, later session expiry or changed account. Retry refreshes authoritative access/CSRF, validates the success response and preserves one committed intent. Before-unload feedback protects in-memory unknown requests; durable cross-reload recovery is not claimed. Offline recovery checks are now in the Quality workflow.
- Final full run: **677 passed, 3 Redis/S3-dependent skips, 91.89% branch-aware coverage** on disposable PostgreSQL 18.6. Log: `output/verification/case_http_full_2026-11-03.log`. The database was stopped and temporary credentials removed. Focused case/quality/workspace checks and Node client recovery checks pass; strict mypy passes 93 source files, lint and all 160 Python formatting checks pass. JavaScript syntax and configured medium/high source scan pass. Built the wheel for asset inspection.
- Browser visual/keyboard/screen-reader verification remains pending; no live deployment or product-phase completion is claimed. Optional host/provider/storage setup, saved outcomes/reports, full upload/activation journey, recurring connections, recovery and pilot acceptance remain unfinished. See `saved_case_contract.md` for routes, composition and limits.

## Saved case persistence and independent review — 2026-11-03

Status: **authorized service/database foundation implemented; saved-case HTTP/UI and full pilot journey remain open**.

- Added explicit case permissions with a least-privilege role matrix; workspace admins do not implicitly view financial case evidence. Current session/membership/MFA checks apply. Assignees must be active members eligible to record work. Anonymous investigations remain separate and are not silently promoted into verified team history.
- Saved cases capture stored validation metadata and one exact issue. Creation, assignment, notes, owner-only start, independent reason/disposition-required resolution and reopening use immutable values. Source evidence remains unchanged; case resolution does not acknowledge quality warnings, waive blocks or activate data. See `saved_case_contract.md`.
- Migration 0011 adds forced-RLS case headers/events, same-tenant source foreign keys, SHA-checked evidence, append-only triggers and an audit-event link with matching actor/request/target/time checks. A deferred constraint rejects unaudited orphan cases. The application receives no update/delete grants.
- The PostgreSQL adapter locks/rechecks current session/membership and assignment rows, serializes request/case writes, enforces exact revisions, returns original committed responses on identical retries, and commits audit/event/header state atomically. Competing edits produce one success and one conflict. A fresh session can read the persisted case; the revoked session cannot read or commit a replay.
- Verification: **660 passed, 3 Redis/S3-dependent skips, 92.17% branch-aware coverage** using disposable PostgreSQL 18.6. Case service: 94%; adapter: 83%. Log: `output/verification/saved_cases_full_2026-11-03.log`. The test cluster was stopped and temporary credentials removed. Strict mypy passes 91 source files; lint and all 157 Python formatting checks pass. Application smoke and configured medium/high source scan pass. Existing dependency lock remains unchanged and valid.
- User-facing saved-case screens/routes, opt-in storage composition, paginated case/history views, saved outcomes/report integration, retention/deletion and production provider/host/pilot acceptance remain unfinished. This backend milestone does not complete the saved-workspace capability; anonymous temporary use is still the default.

## Native worksheet intake and dependency remediation — 2026-11-03

Status: **manual XLSX intake implemented for the anonymous workspace; recurring and durable workbook workflows remain open**.

- Added bounded, values-only `.xlsx` intake with explicit visible-worksheet selection and original-file SHA-256/sheet provenance. Shared header normalization, privacy screening, capability assessment and existing analytics/reporting remain authoritative. Text identifiers/lexical values are preserved; typed dates become ISO strings and booleans become 0/1. Declared worksheet dimensions are not trusted.
- Preflight checks reject excessive expansion/entries, DTD/entities, malformed/ambiguous packages, path traversal, active/connected workbook content and selected-sheet formulas/errors/merges. Physical row/cell references must be bounded, unique and ordered. The parser runs read-only without links and closes the workbook. Limits and unsupported states are documented in `workbook_intake_contract.md`.
- Added source selection to Data workspace. Switching sheets in one workbook reloads the source and resets model/currency context. Invalid replacements display recovery guidance and explicitly preserve the last valid dataset. Worksheet choices are session-owned and clear with the workspace; no shared data cache, account or database was introduced.
- Focused intake/interface verification: **64 passed**, including actual OOXML parsing behind a mocked native uploader transport, worksheet switching, dashboard/report use, rejection recovery and clear/reset. Tests also cover ZIP/XML limits, dimensions, duplicate coordinates/manifests, privacy, lexical IDs, date-conversion errors and explicit single-column delimiters. Live native browser-upload/accessibility review remains pending.
- Final service-backed suite after dependency remediation: **642 passed, 3 Redis/S3-dependent skips, 92.17% branch-aware coverage**. XLSX module: 97%. Disposable PostgreSQL 18.6 was stopped and temporary credentials removed. Log: `output/verification/xlsx_hardened_full_2026-11-03.log`. Strict mypy passes 89 source files; lint, all 154 Python formatting checks, lock verification and application smoke pass.
- Added openpyxl 3.1.5 and defusedxml 0.7.1. The required dependency audit exposed 44 vulnerability entries in three pre-existing packages; upgraded Streamlit to 1.66.1 to permit Pillow 13.0.0, plus certifi 2026.10.23 and urllib3 2.8.0. Exported hashed requirements using the exact CI command. The final audit checks 68 runtime packages, skips none and reports **0 known vulnerabilities**. Source scan at the configured medium/high severity/confidence threshold reports 0 findings. Reports: `output/verification/xlsx_dependency_audit_2026-11-03.json` and `xlsx_source_scan_2026-11-03.json`.
- This is not completion of the recurring-source phase: scheduled refresh, durable XLSX quarantine/scanning/normalization/activation, credential-backed connectors, reconciliation and pilot/host acceptance remain unfinished. The default anonymous memory-backed experience is preserved.
- Generated a validated CycloneDX 1.6 dependency inventory (`output/verification/xlsx_dependencies.cdx.json`) and built/inspected the wheel for the XLSX reader, quality page and source brand assets. Restarted the local preview on loopback after confirming no active browser connections; the updated server health endpoint returns 200. Live browser/native-upload verification is still pending.

## Action-linked outcome observations and report appendices — 2026-11-03

Status: **temporary canonical-flag comparison implemented; broader business/pilot outcomes remain open**.

- Added immutable outcome observations linked to an existing action ordinal. Exact unique transaction-ID matching, valid original/follow-up 0/1 flags, explicit comparability/observation-date attestation, a declared 0–3650-calendar-day window, monotonic capture times, idempotent repeats and safe unavailable states protect the comparison. Identical-content follow-ups are allowed as explicitly attested unchanged observations; no source-refresh authenticity or causal effect is inferred. See `investigation_outcomes.md` for the data contract and limits.
- The Investigations page now includes Follow-up outcomes, an interactive categorical flag comparison with exact table, and a standalone accessible investigation HTML download. Existing JSON export includes observations with format version 2. Source/evidence hashes, matched source-row ordinal and action link remain in every captured observation. Individual snapshots are bounded to 64 KiB; temporary workspaces permit 100 observations total.
- Portfolio HTML/PDF reports offer an explicit investigation/outcome appendix. Original and follow-up evidence and complete action/observation history carry their own source versions, separate from the current portfolio summary. User values are escaped. PDFs now use readable neutral table headers, repeated headers after page breaks and page-number footers.
- Focused domain/report/interface acceptance: **37 passed**. The interface journey checks unelapsed-window recovery, same-day explicit recording, chart availability, report generation and retention of original evidence, alongside the existing creation/resolution/reopening/reset workflow. Additional tests cover unchanged observations and snapshot size bounds. Strict mypy passes 88 source files; lint, all 151 Python formatting checks, lock verification and application smoke pass. Final suite with disposable PostgreSQL 18.6: **600 passed, 3 Redis/S3-dependent skips, 91.97% branch-aware coverage**. Investigation records: 99%; shared investigation report sections: 100%. Log: `output/verification/investigation_outcomes_full_2026-11-03.log`. The database was stopped and temporary credentials removed.
- Generated and visually inspected all four pages of `output/pdf/investigation-follow-up-sample.pdf`; text extraction verifies both flags, linked action and page labels. The sample uses synthetic data. Browser visual inspection of the live chart remains pending; AppTest covers its construction and workflow. No deployment or production/pilot acceptance is claimed.
- Still required: optional durable tenant-authorized case/outcome storage, separation of duties and concurrent-edit checks; approved business-module outcome definitions and matured cohort comparisons; recurring connector refresh/reconciliation; accepted host/provider composition, recovery/accessibility and controlled pilot evidence. The full goal remains active.

## Anonymous investigations and temporary-first default — 2026-11-03

Status: **session-owned finding-to-action workflow implemented; durable team workflow remains open**.

- The Streamlit workspace requires no login/database. Temporary-workspace controls explain server memory, permit a privacy-filtered dataset download, and clear session data/models/widget references and investigations. Session disconnection is not represented as secure erasure. Optional storage remains an explicit future opt-in.
- Risk review now creates an investigation from an exact flagged source-row position, including duplicate identifiers. Captured privacy-filtered evidence, source SHA-256, ruleset reference and initial reason remain unchanged as action history grows. A source change displays a mismatch warning. Repeated intake of the same source row/ruleset points to its existing case; sessions are bounded to 100 cases.
- Added the Investigations page with status filtering, open/overdue/resolved counts, optional responsible-person labels and dates, reason-required actions, disposition-required resolution, reason-required reopening, captured evidence and complete JSON downloads. Local labels neither verify identities nor send notifications. Histories are immutable Python values within the session, not a durable or independently tamper-proof audit trail. Resolving a case does not rewrite risk evidence.
- Focused domain/UI acceptance: **11 passed**. The UI journey exercises actual form creation, duplicate prevention, resolution, reassignment label, reopening, source change warning, download availability and clear/reset. Domain checks cover duplicate source identities, snapshot immutability, export provenance, privacy minimization, invalid creation, required resolution fields and monotonic action times. Strict mypy passes 87 source files; lint, all 149 Python formatting checks and lock verification pass. Full suite with disposable PostgreSQL 18.6: **576 passed, 3 Redis/S3-dependent skips, 91.84% branch-aware coverage**, including 100% for the investigation domain module. Log: `output/verification/temporary_investigations_full_2026-11-03.log`.
- The full objective still requires optional authorized durable cases, concurrent-edit protection, team assignments, separation of duties, outcome comparisons, recurring connections and operational/pilot acceptance. Temporary cases are useful progress, not completion of those requirements. Browser visual verification was unavailable because the browser policy denied preview access.

## Protected retained-workspace directory — 2026-11-03

Status: **authorized directory and run navigation implemented; production host/provider composition remains open**.

- Migration 0010 adds operator-managed organization/workspace names and actor-only membership discovery without granting portfolio visibility. Exact-tenant run queries retain their existing authorization and RLS boundaries.
- Protected workspace and run-list pages link to the authenticated quality-review screen. Current session/membership/MFA checks precede output; actor/resource/tenant-bound signed cursors, safe errors and no-store/security headers apply. The portal composes the existing auth, workspace and quality applications without a Streamlit login bypass.
- Verification before the temporary-workspace changes: **564 passed, 3 service-dependent skips, 91.73% coverage** using disposable PostgreSQL 18.6; targeted database/HTTP directory checks passed. Log: `output/verification/workspace_portal_full_2026-11-03.log`. The cluster was stopped and temporary credentials removed. A synthetic browser fixture exercised workspace → runs → protected quality review and keyboard navigation; it is not a deployed production environment.

## Signed provider-token verification — 2026-11-03

Status: **RS256 token adapter implemented and connected in callback tests; managed-provider and host acceptance remain open**.

- Added `identity/oidc_verifier.py` with a configured-endpoint HTTPS transport and strict RS256 ID-token verification. TLS certificates/hostnames are verified, redirects/proxies/compressed responses are not used, responses are size-bounded, and socket operations have a five-second timeout. Absolute request deadlines and outbound network acceptance remain host responsibilities.
- Signature verification uses PyJWT with a fixed algorithm and public RSA key restrictions. Claims enforce exact issuer/audience/authorized party, nonce, expiry, issued/authentication time and explicit provider MFA markers. Supplied access-token/code hashes are checked. Duplicate JSON fields, ambiguous key IDs, embedded/token-supplied key locations, private/encryption keys and unsupported signing extensions fail closed.
- Supports public clients and explicit `client_secret_post`; other client-authentication methods and signing algorithms are not yet implemented. JWKS is fetched fresh for each exchange; caching/provider-quota acceptance remains open. The client secret, authorization code and tokens are never returned in the verified identity.
- Added generated-key signature/claim tests, transport policy tests and an actual signed-token callback-to-authoritative-session test. A wrong signer is denied and recorded as a failed sign-in. Managed provider/network responses remain stand-ins in these checks; no real provider acceptance is claimed.
- Locked PyJWT 2.15.1 and cryptography 50.0.2; regenerated hashed requirements using the exact CI command. Lock check, lint, all 140 Python formatting checks, strict mypy (81 source files) and application smoke pass. Full service-backed suite: **556 passed, 3 Redis/S3-dependent skips, 91.75% branch-aware coverage**. New verifier module: 93% coverage. Log: `output/verification/oidc_verifier_full_2026-11-03.log`. The disposable database was stopped and temporary credentials removed.
- Remaining: production provider/client/MFA configuration and acceptance, host/pool/key composition, protected workspace navigation, pending-secret cleanup, logout/retention, operational deadlines and the complete pilot journey.


## Browser-bound sign-in callback — 2026-11-03

Status: **authenticated redirect boundary implemented; managed verification and workspace entry remain open**.

- Added `auth_api.py` with a same-origin POST start, short-lived signed HttpOnly/Secure/Lax browser binding, strict callback parameter/issuer checks and fixed post-login target. The existing login service owns transaction consumption, verified identity policy, session creation and event persistence. No default key, provider client, account provisioning or login bypass was added.
- Added start/callback rate limits using the existing policies and authoritative request client address; no forwarded header trust is inferred. Responses are no-store/no-referrer with security headers and safe request references. Callback logging suppression and production proxy/transport policy remain host requirements.
- Added explicit query response mode and maximum authentication age to authorization requests. Fixed the post-exchange clock check so an expired transaction cannot issue a session. Browser-bound provider cancellation now consumes the flow and records a generic authentication event without provider error text.
- Verification: **512 passed, 3 Redis/S3-dependent skips, 91.73% branch-aware coverage** against disposable PostgreSQL 18.6. Strict mypy passes 80 source files; Ruff and formatting pass. The temporary cluster was stopped and its credential file removed. Log: `output/verification/auth_callback_full_2026-11-03.log`.
- Token exchange/JWKS signature verification, managed provider acceptance, protected `/workspace`, startup pool/key composition, expired pending-secret cleanup, retention/logout and pilot workflow acceptance remain open. See `authentication_flow.md` for the boundary and test limits.


## Durable sign-in transaction store — 2026-11-03

Status: **durable OIDC persistence implemented; usable production sign-in remains open**.

- Added migration `0009_oidc_login.sql` and `PostgresOidcLoginRepository` for provisioned issuer/subject bindings, pending one-time login transactions and append-only authentication events. The isolated `pulseiq_auth` role has no portfolio, membership mutation or identity-provisioning permissions. Tenant and worker roles receive no access to login secrets.
- Successful completion consumes one exact transaction revision, creates the active server session and writes its authentication event in one PostgreSQL transaction. It repeats the exact active identity binding lookup at completion. Nonce/PKCE secrets are cleared for terminal transactions; provider codes/tokens and raw login state are not stored. Concurrent callbacks can commit only once.
- Updated the login repository port to carry the verified identity into the final binding check; the in-memory adapter also repeats that check. Existing identity unit checks pass (79 tests). Strict mypy passes 79 source files; Ruff passes.
- Added a live integration scenario for expiry visibility, unknown-identity denial, one-time consumption, competing callbacks, event-failure rollback, terminal secret erasure, immutable authentication events, restricted role privileges and visibility of the issued session through the existing tenant identity adapter. The targeted scenario passes against disposable PostgreSQL 18.6.
- Final full suite against isolated PostgreSQL 18.6: **495 passed, 3 Redis/S3-dependent skips, 91.66% branch-aware coverage**. Log: `output/verification/oidc_store_full_2026-11-03.log`. The cluster was stopped and temporary credentials removed.
- Provider token exchange/signature verification, browser-bound callback/CSRF handling, dedicated pool/configuration composition, expired pending-secret cleanup, retention/export, workspace entry/navigation and managed-provider/pilot acceptance remain open. No production login bypass, external account, provider purchase or deployment was introduced.


## Authenticated quality-review screen — 2026-11-03

Status: **protected browser surface implemented; production composition and acceptance remain open**.

- Added metadata and HTML review routes to the existing authenticated application. Both require exact-run authorization before evidence output. The document carries no-store/security headers and response-specific CSP nonces, with a session-bound CSRF token for mutations. No login bypass or default production credentials were added.
- Exposed immutable validation provenance, six dimensions and capability gates, including stored blocking-rule references. Added PostgreSQL and HTTP acceptance assertions for exact artifact/mapping values, foreign-tenant isolation and protected document generation.
- Added a clean, responsive browser review with original/effective state separation, paginated issue/history reads, named issue detail, recovery guidance and a permission/policy-controlled reason/UTC-expiry form. Pending ambiguous writes retain their original key/body and disable changing intent until confirmed. Evidence and acknowledgements remain separate from activation policy.
- Full local suite with disposable PostgreSQL 18.6: **494 passed, 3 Redis/S3-dependent skips, 91.77% branch-aware coverage**. Log: `output/verification/quality_review_full_suite_2026-11-03.log`. The temporary cluster was stopped and its credential file removed. Lock check and formatting pass.
- Focused API/evidence checks: **65 passed**. Strict mypy passes **78 source files**; Ruff passes. Built a wheel and inspected it for the quality HTML/CSS/JS and brand assets.
- Browser recovery check: simulated loss of a committed success, then retried; both requests used the same key and committed one acknowledgement. Original warning count/score remained visible, current counts/history refreshed. No browser script errors. Screenshot: `output/quality-review/review-evidence.jpg`.
- Narrow layout verified at the browser's actual 500-pixel minimum; true 375-pixel, actual 200% zoom and screen-reader verification remain open. The production host, managed OIDC bootstrap, pilot selection/navigation and end-to-end operational acceptance remain unfinished.


## Clean interface refinement — 2026-11-02

Removed decorative section/control shadows, hero glow, coloured tab underlines and dropdown focus halos at the user’s request. Selected controls use solid fills and neutral borders; keyboard navigation retains a crisp two-pixel outline. The 26 UI tests pass. Browser verification covers tabs and dropdowns. This supersedes the earlier glow/material styling description below.

## Approved identity and interface polish — 2026-11-02

Direction A (evidence aperture) is selected and integrated into the sidebar and favicon. The delivery at `output/pulseiq-brand/` includes vector lockups, custom outlined lettering, monochrome/reversed masters, web icons, presentation boards, scale tests and a usage guide; `output/pulseiq-brand-kit.zip` packages the kit.

Applied Apple Design and Emil guidance to tab trays, selected states, pointer/press feedback, dropdown focus and layered materials. Existing native keyboard interaction remains intact. Charts and evidence surfaces retain readable backgrounds. Verified the running portfolio tab and dropdown with synthetic data; screenshot: `output/pulseiq-brand/workspace-preview.jpg`. UI checks: 26 passed; Ruff and strict mypy passed (77 source files).

Also added the validation-run metadata evidence contract and authorized repository/service read needed for the upcoming review screen. Focused evidence tests: 35 passed. The new metadata SQL read still needs live integration coverage; its HTTP route and review screen remain open. This does not change the production readiness status below.


## Goal continuation — Authenticated quality-review HTTP routes, 2026-11-02

Status: **ASGI request composition implemented and verified against PostgreSQL**. The production host, managed OIDC exchange/login bootstrap, review screen and deployment acceptance remain open.

- Added `create_quality_application` with summary, paginated issue/history and warning-acknowledgement routes. `postgres_quality_services` builds per-request repositories from the signed actor and exact tenant scope; current server sessions and membership permissions are checked before evidence access. Database work runs off the asynchronous request loop.
- Composed existing secure-cookie/CSRF, exact-origin CORS/security headers, rate limits and domain services. There are no fallback sessions, repositories or default keys. The host retains ownership of production configuration validation, least-privilege pools and managed/shared services.
- Added 15-minute signed continuation references bound to actor/workspace/run/resource, strict page bounds, duplicate-header/query/JSON-field rejection, JSON-only mutation bodies, 8 KiB streamed-body limits and receive timeout. Server-generated correlation/rate request IDs are separate from idempotency keys; successful replay returns the original acknowledgement without renewing it.
- Added separate quality-read/acknowledgement rate policies and allowed the idempotency header in approved-origin preflight responses. Error envelopes use safe codes and never echo raw exceptions or request bodies. Immutable evidence, permission, non-overrideable blockers and audited persistence remain enforced by existing services.
- Promoted already-locked Starlette 1.6.0 to an explicit dependency; no dependency versions changed. Added the new request module to the configured coverage scope rather than excluding it from the release gate.
- Verification: **58 focused HTTP/security/rate tests pass**. The complete PostgreSQL-backed suite passes **481 tests, with 3 Redis/S3 service skips and 91.66% branch-aware coverage**. New HTTP-module coverage rounds to 93%. The live integration scenario exercises HTTP → signed cookie/current session → membership → RLS summary/issue reads plus CSRF denial and idempotent acknowledgement replay. Log: `output/verification/quality_api_full_suite_2026-11-02.log`. Temporary PostgreSQL shut down cleanly. Lock, lint, format and strict mypy (76 source files) pass.
- Next: expose completed-run metadata/dimensions/capability readiness for the review screen, implement the accessible authenticated quality-review interface and host/login bootstrap, then mapping reuse and dataset activation. This slice is not an end-to-end released product.

## Goal continuation — Live PostgreSQL evidence and release coverage, 2026-11-02

Status: **PostgreSQL evidence adapter verified; full configured test/coverage gate passes locally**. HTTP application composition, persistent production login and the quality-review screen remain unfinished.

- Provisioned an isolated PostgreSQL 18.6 cluster from the official EDB Windows binary archive, bound only to 127.0.0.1 on a temporary test port, with SCRAM authentication and generated credentials. No system service or external database was used. The cluster was shut down cleanly and its temporary credential state removed after verification.
- Verified the new validation evidence SQL against actual PostgreSQL under the restricted application role: issue pagination, exact masked evidence, acknowledgement history, empty history and continuation. The full live integration file passes **27 tests with one Redis-dependent skip**, including existing RLS, immutable history, job/outbox, mapping, validation, audit and replay checks.
- Added a destructive-test connection guard: only explicit loopback targets and named `pulseiq_test`/`pulseiq_test_<suffix>` databases are accepted; service-file targets and remote host addresses are refused. Explicit `hostaddr` pinning prevents inherited connection environment from redirecting a local-looking DSN. Seven guard tests pass. The cluster must still be disposable because test roles are cluster-wide.
- Updated CI provisioning and `db/README.md` to use `pulseiq_test` rather than the generic `postgres` database. Existing pinned service image and quality thresholds remain intact.
- Authoritative full run: **457 passed, 3 skipped; 91.52% branch-aware coverage**, exceeding the configured 90% threshold without a waiver. Remaining service skips require Redis/S3 environments. Evidence is retained at `output/verification/postgres_full_suite_2026-11-02.log`. Ruff lint/format and strict mypy (75 source files) pass; whitespace checks pass.
- This supersedes earlier local statements that PostgreSQL evidence and the all-module coverage gate were unavailable. It does not establish deployed security, restore, accessibility or stakeholder acceptance. Next: compose authenticated quality HTTP routes, bound cursors and the user-facing review workflow.

## Goal continuation — Interactive portfolio comparison, 2026-11-02

Status: **implemented in the synthetic-data Streamlit workspace; browser interaction verified**. This does not integrate production identity or persistent activation.

- Added calendar-month comparison evidence with UTC boundaries, finite-value/date exclusion counts, unobserved-month gaps, signed values, source-position drill-down and a versioned definition. Category changes reconcile to observed totals; month completeness and causality are not inferred. Category/calendar ranges are bounded to 40/120.
- Added three linked visual views in Portfolio: selectable contribution bars, a reconciled waterfall bridge, and a category/month heatmap. Month and grouping selectors share the filtered portfolio scope. A keyboard-accessible contribution/period selection controls exact supporting records, paginated inspection and privacy-safe full export; comparison totals stay explicitly contextual rather than changing silently with detail selection.
- Exact chart tables/exports retain comparison months, currency, source reference and definition version. Supporting-record table rendering is capped at 250 while its export includes all selected records. Financial comparison is unavailable until existing transaction/currency capability gates pass.
- Browser interaction on the 5,000-row demo proved that selecting the Retail bar narrows 597 usable comparison records to 158. Baseline April 2026 NGN 12,789,522 plus NGN 1,392,663 of category changes reconciles to May NGN 14,182,185. Dark tab contrast and narrow comparison-card wrapping were corrected following visual inspection.
- Verification: 56 portfolio/UI tests pass; lint, format and strict mypy (75 source files) pass. Ten focused comparison/interaction checks also pass after final styling changes. Preview viewport overrides were clamped to 500 px, so a true 375 px check is not claimed. Full service-backed release coverage, manual assistive-technology acceptance and deployed operations remain open.

## Goal continuation — Validation evidence reads and visual acceptance, 2026-11-02

Status: **domain reads implemented and locally tested; PostgreSQL adapter awaiting live acceptance**.

- Added public immutable evidence scope, issue/history pages, and `ValidationEvidenceService`. Every page checks current session/membership and `dataset.view` before evidence access. Page sizes are bounded to 100; invalid, duplicate, backwards, mismatched and foreign history evidence fails closed. Acknowledgement history preserves expired entries without treating them as active.
- Added `PostgresValidationEvidenceRepository`, using exact request-scope transactions, tenant predicates, immutable run/issue lookup, bounded keyset queries and existing masked examples. Missing runs/issues are distinguished from empty results. Internal history positions use UUID order in a live view; opaque public cursor binding remains API work.
- Added 28 focused evidence tests and extended the existing live validation integration scenario with paginated issue and override-history assertions. The broader affected dataset/identity/UI/report selection passes **262 tests**. The live PostgreSQL test file collects but **21 tests skip** because no configured database is available; this does not validate the new SQL or forced-RLS behavior. Ruff, formatting and strict mypy (73 source files) pass. The full release coverage gate remains outstanding.
- Recorded the user's requirement that rich interactive charts are central. The module roadmap now requires appropriate advanced visuals, linked filters, chart-to-record navigation, exact values, accessible alternatives, responsive behavior, provenance and consistent exports. These are acceptance requirements; no new chart implementation is claimed by this cycle.
- Next: verify the new repository against disposable PostgreSQL, then compose authenticated HTTP routes/cursors and the quality-review screen. Keep visual analysis in module acceptance as source types and business domains expand.

## Goal continuation — Scope expansion and verification baseline, 2026-11-02

Status: **planning contracts delivered; locked local environment restored**. No new production capability is claimed.

- Recorded the user's broader direction: business functions beyond lending, with diverse source families. `business_modules_and_connectors.md` defines module-specific acceptance and a connector completion standard; `product_goal_and_phases.md` retains the original portfolio workflow within that broader scope.
- Added `quality_review_contract.md`: proposed routes, request/session/tenant/CSRF composition, immutable versus effective quality semantics, bounded reads, warning history, idempotent mutation, safe error handling, UI states, and 15 acceptance cases. Routes and missing issue/history read models remain to implement.
- Installed the repository's CI-pinned uv 0.12.5 and restored CPython 3.12.14 plus all 79 locked packages in the ignored project `.venv`, using `python -m uv sync --locked --all-groups`. Project dependencies and lockfile were not changed.
- Current verification: Ruff lint and format pass (124 files); strict mypy passes (71 source files); representative 5,000-row smoke passes with 735 suspicious records. Full configured pytest executes **392 passed, 23 skipped**, but correctly exits unsuccessfully because **84.97% coverage is below the required 90%**. PostgreSQL/Redis/S3 service-backed evidence remains missing locally; Docker, psql and redis-server were not found on PATH. No coverage waiver or release approval was applied.
- Next implementation: authorized persisted validation issue/history queries, then the authenticated quality-review request path and UI. Broader source coverage begins with a bounded Excel adapter after shared activation contracts, while module-specific synthetic fixtures expose current lending-only assumptions.

## Cycle 1 — Phase 1 truth and reproducibility

Status: **implemented and locally verified** on 2026-08-25. This is a stabilized demonstration slice, not the Phase 1 exit gate and not production approval.

### Delivered

- Python 3.12 project metadata, `uv.lock`, isolated `.venv`, locked hosting export, Ruff, strict mypy, pytest, branch coverage, and Streamlit AppTest.
- Deep `pulseiq.datasets` public seam with immutable contracts, six separately visible quality dimensions, block/warn issues, recovery actions, and capability-local readiness.
- Defense-in-depth guards on UI and direct rule/model service calls; missing critical columns no longer reach their legacy default paths.
- Deep `pulseiq.portfolio_metrics` seam with `AVAILABLE`/`UNAVAILABLE`, definition version, dataset SHA-256 reference, unit/currency, event period, quality state, numerator/denominator where relevant, and rule logic version.
- Removed Dashboard/Home claims that transaction value is revenue or binary non-default share is repayment rate.
- Version-stamped prototype anomaly outputs and rule-derived counts (`prototype-risk-rules/2.0.0`).
- Dashboard, deterministic assistant, semantic HTML report, and PDF report now consume the same governed metric snapshot.
- Empty data scores `0%`; missing or wholly invalid dependencies render `Not available` instead of zero/100%.
- Explicit upload currency confirmation; the synthetic demo alone defaults explicitly to NGN.
- Accessible textual validation states, recovery guidance, exact quality table, visible focus outline, HTML escaping, semantic HTML report, and primary teal corrected from 2.93:1 to 5.56:1 against white.

### Verification evidence

```text
uv lock --check                         pass
ruff check app.py src scripts tests     pass
mypy src/pulseiq                        pass (15 modules, strict)
pytest -q                               pass (coverage gate >=90%)
python scripts/smoke_check.py           pass (5,000-row demo workflow)
Streamlit AppTest                       empty/block/model/rule/dashboard/report/demo states pass
```

## Cycle 2 — Bounded ingestion, export safety, and CI

Status: **implemented and locally verified** on 2026-08-25.

- Immutable upload policy/result/error contracts with stable safe error codes.
- UTF-8/BOM decoding, allowed delimiter detection, binary rejection, atomic parsing, and 10 MB/100,000-row/200-column prototype limits.
- Content SHA-256 metadata and source-to-normalized header lineage; normalization collisions and empty headers are blocked.
- Conservative governed-concept suggestions remain visibly unconfirmed.
- Formula-neutralized UTF-8 CSV serialization for validation issues and flagged records.
- Read-only GitHub Actions quality workflow with commit-pinned checkout/setup actions and the local lock/lint/format/type/test/smoke gates.

## Cycle 3 — Rule evidence coverage

Status: **implemented and locally verified** on 2026-08-25.

- Seven stable rule definitions now return `triggered`, `clear`, or `not_evaluated` for each row.
- Missing or invalid row evidence is preserved rather than median-imputed.
- Per-row evaluated/non-evaluated counts, rule IDs, coverage state, ruleset version, and reviewer notes are exported.
- Rule coverage and trigger counts are separately visible in the UI, assistant answers, and HTML/PDF report.

## Cycle 4 — Governed model exploration

Status: **implemented and locally verified** on 2026-08-25. This remains an unapproved demonstration, not model validation.

- Immutable eligibility, feature-profile, issue, bundle, and run-provenance contracts.
- Only explicit versioned `defaulted`/`repayment_status` outcome mappings are accepted; unknown target rows are excluded and synthetic/single-class fallback targets are prohibited.
- Prototype minimum row/class, missingness, and categorical-cardinality guards render before training.
- Numeric/categorical treatment occurs inside scikit-learn pipelines rather than before splitting.
- Customer-group-isolated train/validation/holdout splitting where usable IDs exist; selection occurs on validation and final metrics on untouched holdout.
- Accuracy, precision, recall, F1, ROC-AUC, PR-AUC, Brier score, log loss, and confusion matrix carry run/data/target/feature/split/dependency/code lineage.
- Individual scoring is explicitly uncalibrated, routes only to manual review, and reports explanation unavailable instead of hand-written logic disconnected from the model.

## Cycle 5 — Rendered interaction and accessibility hardening

Status: **implemented and browser-verified** on 2026-08-25, with residual platform/manual checks documented separately.

- Browser checks at 320, 375, 768, 1024, and 1440 px found no horizontal overflow or clipped main content.
- Tablet/sidebar layouts wrap cards instead of truncating metric labels and values.
- Correct H1 → H2 hierarchy, non-heading sidebar brand, visible skip link/focus target, 3 px focus outline, and reduced-motion CSS.
- Repaired Home → Upload navigation through keyed widget callbacks.
- Browser uploader and parser now agree on the 10 MB limit.
- Every Plotly view has an adjacent named semantic-table alternative; compact tables use captions and explicit header scopes.
- Full rendered model eligibility → training → scoring flow passes with manual-review-only semantics.
- Evidence and honest Streamlit/assistive-technology residuals are in `accessibility_verification.md`.

## Cycle 6 — Security and supply-chain gates

Status: **implemented and locally verified** on 2026-08-25 for the synthetic-data prototype boundary. This is not production security approval.

- Separate read-only Security workflow on changes, manual dispatch, and a weekly schedule.
- Locked dependency audit (`pip-audit==2.10.1`), medium/high Python source gate (`bandit==1.9.4`), and fail-closed repository secret scan (`detect-secrets==1.5.0`).
- Reproducible, schema-validated CycloneDX 1.6 SBOM generated from the locked environment and retained for 30 days.
- All GitHub Actions pinned to immutable commits; scanners pinned to exact versions.
- Browser stack traces hidden, developer toolbar minimized, external error links and framework telemetry disabled, and CORS/XSRF explicitly enabled.
- Removed direct unused `joblib`; no model/pickle artifact loading surface exists.
- OWASP-mapped audit, severity/exception policy, responsible disclosure policy, and deployment/rollback/security-incident runbooks.
- Conditional-critical/high production blockers remain explicit: identity/tenancy/RBAC, secure persistence and upload quarantine, rate/job isolation, immutable audit telemetry, and hardened deployment infrastructure.

## Cycle 7 — Identity and workspace authorization foundation

Status: **in progress and locally verified at the domain seam** on 2026-08-25. No OIDC provider, secure-cookie/API adapter, database, or production tenant boundary is deployed.

- Canonical Actor, Organization, Workspace, Membership, Role, Permission, Portfolio Customer, and Dataset Version language in root `CONTEXT.md`.
- Provider-neutral authenticated-actor contract with session lifetime and authentication-method evidence; no custom password/JWT implementation.
- Exact organization/workspace active-membership lookup and default-deny authorization decisions.
- Seven required roles with an executable exact least-privilege permission matrix and separation between model training and approval.
- Configurable MFA policy with conservative MFA defaults for mutation-capable roles.
- Audited role-change and revocation commands with required reason/request ID, membership revision, immediate effect, before/after hashes, and an atomic persistence port.
- One-time, bounded workspace invitations with admin authorization, HMAC-bound normalized email, digest-only token persistence, verified-recipient acceptance, MFA, expiry/reissue, duplicate suppression, atomic membership activation, and replay resistance.
- Mandatory authoritative server-session lookup on every authorization decision plus audited self-logout and immediate revocation, with no permissive fallback.
- PostgreSQL 18.6 migration and pooled Psycopg adapter for organization/workspace membership, actor-scoped sessions, digest-only invitations, optimistic revisions, forced RLS, append-only per-workspace audit chaining, and transactional outbox creation.
- Adversarial live-database verification covers active RLS, cross-tenant reads/writes, actor/session isolation, invitation acceptance/reissue/overlap, domain-service transactions, audit immutability/outbox, and authorization-index planner eligibility.
- Duplicate active membership/ID, cross-workspace target, no-op/unauthorized mutation, session expiry/revocation/mismatch, invitation recipient/expiry/replay, and last-admin guards.
- Full gate: 117 tests, 91.66% branch-aware coverage, 37 strictly typed source files, and 11 live PostgreSQL integration tests.
- Detailed adapter obligations and open production work in `identity_authorization_contract.md`.

### Still required for the Phase 1 exit gate

- Reusable mapping-template lineage, validation execution/issues/overrides, typed materialization, activation, and the complete accessible mapping UI/API workflow.
- Managed OIDC and secure-cookie/CSRF integration, invitation delivery/revocation, deployed PostgreSQL operations/PITR, cross-process revocation propagation, and externally verifiable audit storage.
- Removal of legacy metric/default helpers after all remaining callers and compatibility needs are proven absent.
- Independent model validation, temporal/point-in-time leakage review, confidence intervals, calibration, threshold/cost analysis, fairness/slice evaluation, explanation validation, registry approval, and monitoring.
- Manual NVDA/VoiceOver, actual 200% zoom, axe integration, and production-shell landmark verification.
- Deployed-environment smoke/rollback exercise and dynamic security evidence once a hosting environment exists.
- Stakeholder decisions, representative source schemas, metric glossary, privacy/security review, and legal/DPIA gates.

## Current next vertical slice

Continue from the verified identity, ingestion, and mapping foundations without treating them as deployed production services:

1. implement accessible effective-quality and override API/UI presentation;
2. implement reusable mapping templates with schema compatibility checks and explicit target-version confirmation;
3. implement activation plus downstream typed Parquet materialization without training/validation leakage;
4. expose secure API contracts and accessible upload/scanning/mapping/validation UI states backed by current server sessions and CSRF controls;
5. add quotas/rate limits, retention/legal hold/deletion, queue/scanner/object-store telemetry, and operator workflows;
6. approve providers/jurisdictions, deploy a non-production environment, and prove tenant abuse, restore, incident, rollback, and accessibility controls.

## Cycle 8 — Governed dataset persistence and isolated ingestion

Status: **in progress and locally verified at the domain/database/storage/job-adapter seams** on 2026-08-25. No approved S3-compatible provider, deployed malware-scanner service, deployed Redis/Celery worker, API, or production database is deployed.

- Authorized, tenant-bound direct-upload reservation with filename-free quarantine keys, keyed filename binding, exact MIME/size/SHA-256 expectations, and bounded 5–15 minute policy lifetime.
- Trusted object-metadata completion, durable mismatch quarantine, idempotent completion replay, and reference-only scan jobs.
- PostgreSQL migration for dataset/version/job metadata with forced RLS, immutable upload expectations, optimistic revisions, globally unique job idempotency, five-attempt bound, 8 KiB payload cap, and transactional `job.queued` outbox creation.
- Pooled Psycopg repository sharing the identity adapter's validated request-scope transaction kernel; pending reservation, completion/job/audit, and quarantine/audit writes are atomic.
- Live PostgreSQL proof covers matching completion, replay returning the original job, mismatch quarantine, and absence of job/outbox work after mismatch.
- Boto3-compatible private-quarantine adapter with exact presigned-POST policy conditions, default SSE-S3, checksum-enabled HEAD, base64/hex normalization, ETag rejection, safe provider errors, and strict server-owned key shape.
- Live localhost S3-compatible proof rejects incorrect payload bytes and accepts/inspects the exact checksum-bound CSV. The archived MinIO community image is test-only and explicitly not an approved deployment dependency.
- PostgreSQL outbox and import-job lease migration with `SKIP LOCKED` claims, token-bound settlement/heartbeat, bounded payloads, retry availability, dead-letter evidence, expired-lease recovery, and five-attempt ceilings.
- Celery 5.6/Redis publisher and consumer with allowlisted queues/topics, reference-only JSON envelopes, stable outbox task IDs, no result backend, late acknowledgements, bounded publish retry, visibility/task timeouts, one-message prefetch, and duplicate-safe job claiming.
- Live PostgreSQL→dispatcher→Celery→Redis proof verifies publication acknowledgement, exclusive execution, retry/heartbeat/success, stale-token rejection, and duplicate no-op behavior.
- Bounded ClamAV INSTREAM adapter with framed 10 MiB ceiling, response/time limits, guaranteed connection closure, safe verdicts, and retryable provider-error classification.
- Scan pipeline re-verifies bytes, SHA-256, UTF-8, binary exclusion, and tenant/version-owned keys while streaming to the scanner; only a clean exact object can be promoted.
- Idempotent server-side promotion to the clean-original prefix uses SHA-256 verification and conditional creation. Normalized Parquet writes also use exact SHA-256, SSE-S3, owner binding, conditional creation, and post-write verification; production immutability still requires bucket versioning/Object Lock and IAM policy.
- Lexical CSV normalization preserves values such as leading-zero identifiers and literal empty/`N/A` cells until semantic mapping. PyArrow 25 writes deterministic Zstandard Parquet with page checksums, source/header lineage, normalized names, and normalization version metadata.
- Worker migration and repository atomically coordinate job and dataset state: `uploaded → scanning`; retries remain scanning; complete scan/promotion/normalization moves to `mapping_required`; malware/tamper outcomes quarantine; exhausted infrastructure outcomes fail.
- Immutable PostgreSQL normalized-artifact lineage records object/source/schema SHA-256, dimensions, normalization version, and exact ordered source/normalized field evidence. Worker access is insert-only and idempotent; forced RLS exposes rows only to the exact request tenant.
- Steward-only schema confirmation binds every submitted field to trusted artifact evidence and requires explicit target type, unit, currency mode/code, period, transaction direction, and time semantics. Caller-invented columns, duplicate concepts, implicit row currency, stale schema fingerprints, and unauthorized roles are rejected.
- Confirmed mapping versions/fields are immutable under forced RLS. Confirmation atomically moves `mapping_required → validating`, inserts the mapping, queues a reference-only `dataset.validate` job/outbox, and appends chained audit evidence.
- Validation re-verifies the exact object SHA-256, Parquet page checksums, embedded schema fingerprint, dimensions, mapping identity, and target-type parseability. It never imputes missing/invalid values and persists only bounded hashed examples.
- Completed run evidence is normalized across immutable run, dimension, capability, issue, affected-capability, and masked-example tables under forced RLS. Dataset settlement is capability-aware: quality-review readiness drives `ready/failed`, while dependent-purpose blocks remain visible rather than failing a usable version.
- Validation completion is replay-safe across the evidence-commit/job-ack boundary: the durable job ID is the run ID, exact persisted details are compared on retry, and job success denotes completed execution independently of the data verdict.
- Data Stewards can create only policy-approved warning overrides under `quality.override`; every acknowledgement has bounded expiry, reason, actor, request ID, before/after hashes, and an atomic chained audit event. Blocking issues remain immutable and non-overrideable.
- Override history is append-only under forced RLS. Transaction serialization and a PostgreSQL exclusion constraint prevent overlapping windows, while request replay returns the original row without duplicating audit evidence.
- The authorized effective-quality read model preserves original issue counts, excludes only currently active warning overrides, restores warnings automatically at expiry, and never lets an override suppress blocking status.
- Combined infrastructure gate: 277 tests, 1 optional S3-compatible environment skip, and 90.06% branch-aware coverage across 64 strictly typed source files. All PostgreSQL/Redis integration tests pass against disposable PostgreSQL 18.6 and Redis 8.10.1 containers; pinned dependencies have no known vulnerabilities, and Ruff, formatting, mypy, Bandit, fail-closed secret scanning, and the previously validated reproducible CycloneDX 1.6 SBOM gate pass.
- Detailed provider, worker, scanner, lifecycle, and operations obligations in `dataset_ingestion_contract.md`.

## Cycle 9 — Trust-first responsive workspace shell

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-25. This is a high-fidelity prototype shell, not the authenticated production web client.

- Synthesized the supplied references into PulseIQ's own light cobalt decision workspace: white labeled desktop rail, pale canvas, dense governed metric surfaces, and semantic green only for healthy/approved state.
- Added the distinctive workspace trust ribbon so source, semantic meaning, quality, and the next governed action precede KPI interpretation.
- Rebuilt Overview around governed measurements, portfolio evidence, and an attention queue; unavailable evidence and warnings remain explicit.
- Replaced the rule-priority pie with a sorted horizontal bar comparison and retained the named semantic-table alternative.
- Added one native five-destination phone control bound to the same page state as the desktop rail; browser interaction proved Data routes to Upload Data.
- Browser geometry at 320, 375, 768, and 1440 px found no horizontal overflow. Mobile hides the desktop rail and redundant expand control; tablet/desktop hide the bottom control.
- Token contrast checks pass for the implemented normal-text pairs, 44px primary targets remain in place, focus/reduced-motion rules are preserved, and trust-ribbon source text is escaped.
- UI behavior coverage is 11 passing AppTest/unit checks, including shared mobile navigation and trust-ribbon injection resistance.
- The design selection, comparison wireframes, tokens, information architecture, residual accessibility work, and production-shell release gate remain explicit in the UI/UX and accessibility documents.

## Cycle 10 — Semantic themes and cross-device alignment

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Production preference persistence and framework-independent components remain part of the later web client.

- Replaced page-level colour literals with one semantic token contract covering canvas, surfaces, fields, text, borders, actions, status, charts, overlays, shadows, spacing, radius, and motion.
- Added native System, Light, and Dark appearance modes. System follows `prefers-color-scheme`; explicit choices survive Streamlit reruns and navigation within the session.
- Mapped dark surfaces and status colours independently rather than inverting the light palette. Verified normal-text contrast examples range from 7.11:1 to 14.91:1 in the dark mapping and from 5.41:1 to 14.33:1 in the light mapping.
- Made Plotly backgrounds transparent to the semantic card surface and mapped tick, title, legend, and grid styling in both themes.
- Normalized the 4 px spacing scale, adaptive page/card/hero padding, 16 px layout gaps, 44 px primary controls, and 50 px-or-taller mobile navigation targets.
- Corrected the mobile boundary to 767.98 px and browser-proved navigation handoff at both 767 and 768 px. Rendered checks at 320, 375, 767, 768, and 1440 px found zero document-level horizontal overflow and no fixed-control collision.
- Added a portable design-system contract in `design_system.md`; the production client must preserve these semantics while replacing Streamlit-specific selectors and adding durable no-flash preference persistence.
- UI behavior coverage is 15 passing AppTest/unit checks. The full locally available suite passes with 259 tests and 23 expected PostgreSQL/Redis environment skips; Ruff, formatting, mypy across 64 source files, lock integrity, Bandit, dependency audit, fail-closed secret inspection, and the 5,000-row application smoke check also pass. Cycle 8 retains the independent disposable PostgreSQL/Redis 90.06% coverage proof because Docker Desktop failed before this UI-only rerun could create any service container.

## Cycle 11 — Evidence intake and risk review workflows

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Durable schema confirmation, case assignment/disposition, and production search remain later authenticated workflows.

- Reframed Data as an evidence-intake workflow rather than a file utility: source validation, semantic/currency confirmation, quality review, and downstream use expose explicit pending/current/ready/warning/blocked language.
- Added a responsive intake surface that separates upload action from exact prototype checks and limits. Demo and sidebar loading now execute before rendering, keeping the active-source label and page evidence state consistent.
- Preserved exact issue severity, affected counts, recovery guidance, capability blocking, safe issue export, and source preview; the visual workflow does not invent an activation state that the prototype cannot govern.
- Reframed Risk as human review evidence, with an explicit non-fraud/non-decision disclaimer, the workspace trust ribbon, flagged share, high-priority count, rule coverage, and the existing chart/table alternatives.
- Added Priority, Triggered rule, and customer/transaction filters. Filters change only the review subset, announce the matching count, preserve source rule output, and export the filtered evidence.
- Browser interaction proved the High filter narrows 735 flagged demo records to the expected two. Geometry at 320, 375, and 1440 px found no document-level horizontal overflow; the intake stages and risk filters stack in source order on phone.
- Rendered inspection caught and fixed an H1→H3 heading skip and a one-render stale sidebar source. Focused UI coverage is 17 passing tests. The full locally available gate passes with 261 tests and 23 expected PostgreSQL/Redis environment skips, plus Ruff, formatting, mypy across 64 source files, lock integrity, Bandit, and the representative 5,000-row smoke check.

## Cycle 12 — Portfolio evidence and report delivery

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Drill-down, saved views, scheduled delivery, and authenticated report history remain later production workflows.

- Reframed Portfolio as an evidence ledger: Segment, Region, and Business type controls narrow the analytical view while preserving the immutable source snapshot and announcing the exact matching record count.
- Separated four decision measures from four secondary governed metrics. Missing dependencies remain explicitly unavailable, and metric definitions stay adjacent in an expandable operational evidence section.
- Kept the primary comparison readable: monthly transaction trend plus sorted risk-priority bars, each paired with a semantic table alternative and a concise evidence-led observation.
- Reframed Reports as a staged delivery workflow: bind source snapshot, resolve definitions, review disclosures, then download. The preview exposes source, rows, quality, rule coverage, model status, and observations before any export action.
- Made accessible HTML the primary report artifact and tagged PDF the companion download; both remain available when governed metrics are unavailable.
- Browser interaction proved the Agriculture scope narrows 5,000 source records to 715 and recomputes the visible customer metric to 643. Desktop and phone inspection found zero document-level horizontal overflow, sequential H1→H2 headings, stacked report context/insights/delivery regions, and 44 px-or-taller controls.
- Focused UI coverage is now 18 passing checks; the subsequent model/assistant slice and final full gate are recorded in Cycle 13.

## Cycle 13 — Model exploration and assistant traceability

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Authenticated model approval, calibration, deployment, and conversational feedback storage remain later production workflows.

- Added a model-exploration workflow that binds the active snapshot, checks target/feature eligibility, validates a candidate holdout, and only then permits scoring.
- Kept the demonstration-model boundary explicit in the page copy and result state: unapproved, uncalibrated, no validated local explanation, and human review required for every score.
- Added the workspace trust ribbon and ordered Model exploration workflow to the existing eligibility evidence, provenance, confusion matrix, and score form.
- Added an Assistant answer path with deterministic metric/rule resolution and an expandable evidence context containing source, row count, period, filters, rule version, and model status.
- Browser inspection at 375 px found no horizontal overflow; model workflow stages and assistant evidence context reflow in source order with H1→H2 headings preserved.
- Focused UI coverage is now 19 passing checks. The no-coverage full suite remains 263 passed and 23 expected PostgreSQL/Redis environment skips; the configured coverage run executes all 263 but reports 81.51% because those service-backed modules are skipped. Cycle 8 retains the independent 90.06% disposable-service coverage proof.

## Cycle 14 — Theme contrast and premium surface pass

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Production-shell token extraction and visual regression snapshots remain follow-up work.

- Corrected the actual Streamlit React-Aria control selectors so select labels, metric labels, combobox values, dropdown arrows, number-input buttons, expanders, and theme segments inherit the active semantic foreground/background tokens.
- Added dark-aware popover/listbox/option states and explicit hover/focus treatments for selection controls; light and dark modes now keep text and control surfaces in the same contrast family.
- Added restrained glass treatment with `backdrop-filter`, tinted borders, and solid-surface fallback for workflow, filter, report, theme, and mobile-navigation surfaces. Metric cards and dense evidence tables remain opaque for maximum legibility.
- Browser checks at 375 px and desktop confirmed zero horizontal overflow, readable dark labels/inputs, themed segmented controls, and preserved H1→H2 hierarchy.
- UI coverage is now 20 passing checks; scoped Ruff/format and mypy remain clean. The app is launched at `http://127.0.0.1:8501`.

## Cycle 15 — Responsive evidence inspectors, visual status, and activity progress

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Durable worker-backed progress, authenticated detail routes, and production tenant controls remain production-shell work.

- Added typed `EvidenceItem`, `InspectorState`, `ChartViewModel`, and `JobProgress` contracts in `src/pulseiq/ui_models.py`.
- Added one escaped, keyboard-operable responsive inspector helper. Risk flags, validation issues, portfolio records, model scores, report source rows, and Assistant evidence can now be selected and inspected without losing the active analytical scope.
- Added quality-dimension and report-evidence status visuals with semantic table alternatives, plus a holdout confusion-matrix heatmap for model exploration.
- Added truthful local job status for intake, model training, and report packaging with an Activity Center. Status copy is only marked succeeded after the underlying callback returns.
- Fixed compact desktop workflow cards to reflow into two columns, removed workflow label truncation, reserved mobile safe-area space, and made the mobile dock an opaque high-contrast surface.
- Expanded the no-data Home state into a hybrid landing/workspace entry with explicit traceable, actionable, governed value propositions and a demo-data production boundary.
- Browser checks confirmed the Report inspector, report progress, evidence status chart, four-column wide workflow, two-column 1024px workflow, dark input contrast, and 375px zero document overflow. The full no-coverage suite passes with 267 tests and 23 expected service-environment skips.

## Cycle 16 — Public landing, export parity, and final interaction audit

Status: **implemented and browser-verified for the Streamlit prototype** on 2026-08-27. Production authentication, durable workers, tenant isolation, and deployed observability remain release gates.

- Added a public `?view=landing` route with a concise product thesis, evidence-first workflow, trust boundary, and workspace CTA; the authenticated-style Home page remains the analyst overview.
- Persisted theme and page state in shareable query parameters (`theme` and `view`) while preserving System/Light/Dark semantic rendering.
- Upgraded every chart/table pair with a safe CSV export and sanitized filenames, including rule titles that contain punctuation or slashes.
- Converted the shared evidence inspector into an adjacent selector/detail layout for desktop/tablet and a naturally stacked layout on mobile.
- Added an explicit synthetic/de-identified confirmation before CSV uploads can be processed; demo loading remains available without real-data access.
- Added skeleton placeholders around upload validation, report preparation, and model training; placeholders clear after callbacks complete and Activity Center statuses remain truthful.
- Live checks confirmed landing entry/exit, dark-theme persistence, Report evidence inspector, chart export control, 1280px/1024px workflow reflow, 375px inspector stacking, opaque mobile navigation, and no document-level horizontal overflow.
- Full no-coverage suite now passes with 268 tests and 23 expected service-environment skips; Ruff, formatting, mypy, compile, smoke, and secret-pattern checks pass.
- Added Activity Center cancel/retry transitions that remain explicit (`canceled`/`queued`) and never claim a worker succeeded without a callback result.
- Added inspector pagination at 250 records per page and passed the full filtered datasets into Risk, Portfolio, Report, and Assistant inspectors; a 735-record risk queue is now reachable through three selectable pages.

## Cycle 17 — Enforced privacy and production edge-security seams

Status: **implemented and locally verified at the framework-neutral boundary** on 2026-08-27. Managed OIDC, API composition, deployed shared services, and external acceptance remain production gates.

- Replaced the upload checkbox as the only privacy control with bounded content enforcement: demo intake rejects restricted identifier columns and high-confidence email, phone, and IBAN patterns using safe codes that never echo matched values.
- Added export minimization that drops restricted direct-identifier fields, redacts detected contact/account cells, preserves pseudonymous operational IDs, and leaves the source dataframe unchanged.
- Added an HMAC-authenticated `__Host-pulseiq_session` web codec with Secure/HttpOnly/SameSite=Strict flags, 30-minute maximum lifetime, exact payload validation, independent CSRF key, exact-origin mutation checks, verification-key rotation, safe logout expiration, and authoritative session-registry composition.
- Added exact-origin credentialed CORS and nonce-based CSP/HSTS/no-store/frame/content/referrer/permissions headers for the future production API edge.
- Added privacy-preserving named rate-limit policies with HMAC-derived subjects/request IDs, deterministic local coverage, atomic Redis sliding windows, reset-after-success support, and fail-closed backend-unavailable behavior.
- Added `scripts/verify_production_config.py`, which refuses production startup without managed OIDC settings, exact HTTPS origins, independent session/CSRF/rate-limit keys, verified PostgreSQL/Redis TLS, quarantine/KMS/scanner configuration, audit checkpointing, privacy/security approvals, and restore-drill evidence references.
- Focused branch coverage for the new privacy, browser-session, HTTP-edge, rate-limit, and production-configuration modules is 97.70% (96 passing tests). The complete locally available suite passes with 349 tests and 23 expected PostgreSQL/Redis/S3 environment skips; Ruff, formatting, strict mypy, compile, smoke, Bandit, dependency audit, and fail-closed secret scanning pass.
- Live browser verification on the restarted build confirmed the disabled-until-confirmed upload boundary, demo-only source labeling, Report delivery/progress/inspector state, and zero document overflow at both 1440px and 375px.
- These controls materially narrow SEC-001/004/005/008 but do not close the release gates until they are composed into an authenticated API and operated in approved infrastructure with negative authorization, restore, incident, privacy, and penetration-test evidence.

## Cycle 18 — OIDC authorization-code and session orchestration

Status: **implemented and locally verified at the provider-neutral boundary** on 2026-08-27. The managed-provider code exchange/JWKS verifier and deployed API composition remain production gates.

- Added immutable OIDC provider, transaction, verified-identity, authentication-event, start, and result contracts with bounded URLs, scopes, TTLs, authentication age, session lifetime, UUIDs, entropy, and lifecycle invariants.
- Login start now generates cryptographically random state, nonce, and PKCE verifier, persists only the state digest, builds a code-flow/S256 authorization URL, and excludes nonce/verifier material from representations.
- Callback completion uses a cryptographic-verifier port, revalidates exact issuer, client audience, nonce, expiry, authentication age, and MFA, then resolves only pre-provisioned issuer/subject links.
- Unknown, expired, failed, and replayed state share the same safe error. Provider/claim/mapping failures consume the attempt and append a PII-free reason event; authorization codes and provider secrets are never persisted or logged.
- Successful completion atomically consumes the transaction, creates a short-lived authoritative session and authentication event, and issues the hardened secure-cookie/CSRF envelope. Session expiry is capped by both the local 30-minute limit and verified identity-token expiry.
- OIDC-focused branch coverage is 95.86%; combined edge-security focused coverage is 96.57% across 139 tests. The complete locally available suite now passes with 392 tests and 23 expected service-environment skips; the rerun of Bandit and secret scanning remains clean. The canonical all-module coverage run executes every available test but records 84.97% locally because PostgreSQL/Redis/S3 adapter paths remain skipped without those services, so the 90% release threshold still requires the service-backed CI job rather than a local waiver.
