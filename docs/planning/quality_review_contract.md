# Effective-quality review application contract

Status: implemented ASGI request layer and authenticated browser review surface, 2026-11-03. `src/pulseiq/quality_api.py` composes the routes below with existing domain services. The production host, managed login/provider integration and pilot navigation remain open; no deployed API or production-ready workspace is claimed. Existing domain invariants are authoritative. Covers REQ-ID-001/002/004, REQ-QUAL-001/002/003, REQ-DATA-007, REQ-SEC-005, and REQ-NFR-004/005.

## Boundary and request composition

The production review surface reads persisted validation evidence. It never derives access from Streamlit session state, query parameters, a submitted actor ID, or client role claims. Demo assessment remains a separate synthetic-data experience.

For each request, verify the secure cookie using `BrowserRequestAuthenticator` and the authoritative session registry. Construct exact organization/workspace request scope for PostgreSQL repositories. Invoke the existing authorization-aware domain service, which checks current membership, session and permission. Mutation additionally verifies exact Origin and CSRF through the existing browser-session codec before executing the command. Missing or unavailable authentication/authorization infrastructure fails closed.

Request and correlation IDs must not encode source filenames or portfolio identifiers. Log safe codes and IDs, never cookie headers, CSRF values, raw records, override reasons or request bodies. Responses carry no-store headers; exact credentialed CORS applies only to approved origins.

## Implemented HTTP surface

Base: `/api/v1/organizations/{organization_id}/workspaces/{workspace_id}`. Persisted identifiers and mutation idempotency keys are UUIDs; reject malformed identifiers before database access. The authenticated actor is exclusively server-derived.

| Method and path | Permission | Behavior |
|---|---|---|
| GET `/validation-runs/{run_id}/review` | `dataset.view` | Authorize the exact run before returning a no-store HTML document. Response-specific CSP nonces protect inline CSS/JS. The document fetches only protected same-origin evidence routes; it embeds no source records or session cookie. |
| GET `/validation-runs/{run_id}/metadata` | `dataset.view` | Return immutable mapping/run/policy/definition/artifact references, source shape, completed time, six dimensions, original capability results and current acknowledgement permission. Blocking rule references are reconstructed from persisted issue-to-capability links. |
| GET `/validation-runs/{run_id}/quality` | `dataset.view` | Call `ValidationQualityQueryService.get`; serialize exact immutable summary and server-time effective warning status. |
| GET `/validation-runs/{run_id}/issues?cursor=…&limit=…` | `dataset.view` | Authorized evidence query; stable issue ordinal ordering, default 50/max 100 records; signed actor/run/scope-bound cursor. |
| GET `/validation-runs/{run_id}/issues/{ordinal}/overrides?cursor=…&limit=…` | `dataset.view` | Authorized history query; bounded stable ordering; expose reason and actor reference only within this authorized workspace view. |
| POST `/validation-runs/{run_id}/issues/{ordinal}/overrides` | `quality.override` | Call `QualityWarningOverrideService.override` after authentication, Origin/CSRF, payload validation and rate limiting. |

Quality summary fields mirror `EffectiveValidationQuality`: `validation_run_id`, `dataset_version_id`, `organization_id`, `workspace_id`, `composite_score`, `blocking_issue_count`, `warning_issue_count`, `active_override_count`, `effective_warning_count`, `informational_issue_count`, `status`, `evaluated_at`. UTC timestamps use ISO 8601. No client-supplied evaluation time. Summary does not assert activation eligibility or revise immutable capability gates.

Issue records include run/ordinal identity, rule ID/version, severity, dimension, affected capabilities, affected count, normalized column, recovery guidance, policy override eligibility, and masked examples already retained by validation. Never return raw source values or invent row locations: current persisted examples are hashes, not row addresses. A row-addressable export needs a separate privacy-reviewed evidence contract before claiming DATA-007 complete.

Mutation body accepts only `reason` (trimmed 10–1000 characters) and timezone-aware `expires_at`; reject unknown fields and bodies above 8 KiB. `Idempotency-Key` supplies the UUID request ID. Reject booleans/nonintegers for issue ordinal and values outside 1–1000. Domain expiry is 15 minutes–90 days relative to server execution time. The UI should choose a practical default such as 24 hours; server enforcement remains authoritative.

The request layer rejects duplicate security headers, duplicate JSON keys, repeated or unknown pagination parameters and mutation query parameters. Mutations require JSON; stream reading stops above 8 KiB and has a five-second receive timeout. Correlation/rate-limit request IDs are generated on the server and remain separate from the caller's mutation idempotency key. Repeating an idempotency key cannot bypass rate limits. New actor policies default to 120 quality reads/minute and 10 acknowledgements/10 minutes, with the existing configurable rate-policy service.

Continuation cursors are HMAC-signed with an explicitly supplied key, expire after 15 minutes, and bind actor, organization, workspace, validation run and resource/issue. Contents are encoded references, not encrypted secrets; no source records or credentials belong in cursors. Each page still revalidates session and current membership. There are no default keys or permissive fallback repositories.

Successful creation returns 201 with the override identity, run/issue identity, actor reference, creation/expiry times, reason, and `replayed: false`. Exact replay returns 200 with the original override and `replayed: true`. A replay after expiry remains an expired historical acknowledgement; it does not renew it. Changed reason, expiry, actor or issue under the same request key returns conflict according to the existing service. Refresh the quality summary after either success; do not infer fresh counts from the mutation response.

## Error contract

Envelope: `error: {code, message, recovery_action, request_id}`. Use allowlisted messages; never serialize exception text. Authorization precedes evidence lookup to prevent existence disclosure. An authenticated actor lacking workspace permission receives generic forbidden; an authorized exact-scope lookup with no match receives not found, including cross-workspace resource references.

| HTTP status | Category | Recovery |
|---|---|---|
| 400 | Malformed identifier/body/key | Correct the specified safe field; no echo of submitted values. |
| 408/413/415 | Timed-out body, oversized body, unsupported content type | Correct request size/type or retry the same intended mutation with its original key. |
| 401 | Missing/invalid/expired/revoked session | Sign in again; no mutation occurred. |
| 403 | Permission, MFA, Origin or CSRF failure | Show the appropriate safe access/session recovery; no automatic retry. |
| 404 | Validation run or warning unavailable in scope | Refresh the selected dataset/run; do not disclose another tenant. |
| 409 | Request conflict or active overlapping override | Refresh history; reuse a key only for the original intent. |
| 422 | Non-overrideable issue or invalid expiry | Explain policy or expiry bounds; preserve form input locally for correction. |
| 429 | Rate limit | Honor retry guidance; never automatically repeat a mutation with a new key. |
| 503 | Session/store/audit dependency unavailable | Show retryable service failure; never claim success or expose partial writes. |

On an ambiguous network failure, retain the original key and exact body for a user-initiated retry. Persistence must atomically commit the override and audit event; no UI success before committed service response. Repository failures need explicit adapters for safe error classification; catch-all success fallbacks are forbidden.

## Review experience

Show source version, mapping/run/policy versions, completed time, evaluated time, six original dimensions and immutable capability readiness before an effective-state summary. Keep original warnings, acknowledged warnings and remaining warnings distinct. Blocking issues stay visible even when all warnings have acknowledgements. Display “warnings acknowledged” rather than implying repaired data.

Use a semantic paginated issue table with a named issue detail region, recovery guidance and history. The acknowledge action is available only when the current actor is permitted and the issue is a policy-approved warning. The server repeats that check. Require reason and explicit expiry; explain that expiry restores warning visibility and never fixes source records. Hide no original evidence after submission.

Represent loading, no completed run, no issues, permission denied, stale selection, expired session, submit pending, conflict, dependency failure and success explicitly. A changed dataset selection invalidates pending display responses for the previous selection. Preserve the issue selection across refresh if it still exists. Never enable activation merely because effective status is healthy.

Use labeled inputs, inline error associations, keyboard access, visible focus and a polite status announcement after refresh/submission. Focus the first invalid field after rejection. Do not use color alone for status or auto-dismiss required recovery guidance. Check narrow screens, actual 200% zoom and a screen reader in addition to automated checks.

## Acceptance cases

| ID | Given / when | Required result |
|---|---|---|
| QR-01 | An expired or revoked server session requests a summary | 401; evidence repository is not queried. |
| QR-02 | An active actor lacks `dataset.view` or exact workspace membership | Denied before evidence lookup; client role/actor claims have no effect. |
| QR-03 | An authorized reader supplies a run from another workspace | Generic 404; no foreign metadata returned. |
| QR-04 | A run has two warnings and one active acknowledgement | Original warning count remains two; effective count is one; original score and capability gates remain unchanged. |
| QR-05 | Server evaluation reaches acknowledgement expiry | Warning returns automatically; history stays immutable; no renewal. |
| QR-06 | A blocking issue exists and every warning is acknowledged | Effective status remains blocked; blocking acknowledgement is rejected. |
| QR-07 | Analyst or other non-permitted actor posts an acknowledgement | Denied before issue lookup; no audit or override insert. |
| QR-08 | Origin/CSRF is absent, invalid or mismatched | Mutation is denied before domain command execution. |
| QR-09 | Steward submits a valid warning, reason, expiry and key | One override and one audit event commit atomically; refreshed counts reflect server time. |
| QR-10 | Response is lost and the same request is retried | Original result is returned; no duplicate history/audit. |
| QR-11 | Same key is reused with changed intent or two requests overlap | Conflict; no duplicate active acknowledgement window. |
| QR-12 | Body/type/identifier/expiry is invalid | Safe error, zero mutation, no raw body echoed or logged. |
| QR-13 | Audit/database/rate-limit infrastructure fails | Failure is visible, no fabricated success, original evidence remains usable once service recovers. |
| QR-14 | Dataset changes while a request is pending | Old response cannot replace the selected dataset's evidence. |
| QR-15 | Keyboard/screen-reader user completes review | Context, table, detail, fields, errors and success are operable and announced; no color-only dependency. |

## Implementation sequence and completion evidence

1. Restore locked runtime and record current automated baseline.
2. Implement authorized issue/history queries and test exact tenant binding, stable pagination, privacy and expiry. Domain services and PostgreSQL adapters now exist in `datasets/evidence.py` and `datasets/evidence_postgres.py`; the live PostgreSQL integration scenario passes as recorded in implementation status. Internal issue continuation uses ordinal order; history uses immutable UUID order as a live view. Public cursors still need opaque scope/run/issue binding. Concurrent acknowledgements can require a history refresh to see additions before the current UUID position; no frozen history snapshot is claimed.
3. Add production request composition and HTTP serializers/error mapping around the existing services, with end-to-end cookie/session/CSRF/permission tests.
4. Build the review surface against those routes; verify interactions and accessibility.
5. Run service-backed persistence, concurrent replay/conflict and audit-rollback tests plus the configured release gates. Record evidence in implementation status.

The route factory and query implementations close part of the integration gap. Production UI, login/provider deployment, host lifecycle/configuration, operational telemetry and real-data release retain their independent gates. The request layer must be mounted by a host that enforces the production configuration validator, owns a least-privilege database pool and shared rate-limit storage, and provides managed OIDC login/CSRF bootstrap. `postgres_quality_services` binds every request repository to the signed actor and exact organization/workspace. Starlette was already locked as a Streamlit dependency and is now explicitly declared at the same locked version; this does not accept a replacement of the entire production architecture.


## Browser implementation and verification boundaries — 2026-11-03

`quality_review.py` renders packaged HTML/CSS/JS without a new frontend dependency. The scoped review URL fixes the selected run; a new selection requires a new authorized document. The screen displays provenance, original dimensions and capability gates, effective warning counts, a semantic issue table, issue recovery, acknowledgement history, and a permitted warning form with reason and explicit UTC expiry. The clean visual direction uses solid surfaces and neutral borders without decorative glow.

Reads have a 15-second browser timeout. History responses are guarded against stale issue selections. A pending write disables changing its issue, body or page; an ambiguous response keeps the exact body/key for a manual retry. The original request remains retained after subsequent access/dependency failures until a committed result is confirmed. Pending intent is held only in memory, with a navigation warning; it is not persisted to browser storage. Acknowledgement success is reported only after the API result, and summary/history are reread. Refresh failure keeps a visible failure message rather than inventing updated counts.

Browser verification used a temporary loopback-only synthetic test host, not a production login route. It deliberately replaced a committed 201 response with a 503; retry returned 200 with the same key and one stored acknowledgement. Original score and warning count stayed visible while acknowledged/remaining counts changed. The browser reported no script errors. At the requested 375-pixel override the host actually used a 500-pixel viewport; the page fitted that actual width. Do not treat this as a verified 375-pixel result. Actual 200% zoom and screen-reader acceptance remain open, alongside production identity, navigation, hosting and operational acceptance.
