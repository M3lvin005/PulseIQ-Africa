# Optional saved case workflow

## Boundary

The default Streamlit workspace stays anonymous and temporary. Saved cases use a separate authorized service and PostgreSQL repository, created from stored validation-run/issue evidence. Temporary investigation JSON is not accepted as authenticated team history and nothing is silently copied into retained storage.

Implemented components: `cases.py`, `cases_postgres.py`, migrations `0011_saved_cases.sql`/`0012_case_directory.sql`, `case_api.py` and the protected saved-case screens. The routes are composed and verified against PostgreSQL in tests; production host/provider configuration, an end-user storage opt-in flow and live browser acceptance remain unfinished. The anonymous Streamlit app does not silently connect to these services.

## Roles and transitions

| Role | View | Create | Record work | Assign | Independently resolve |
| --- | --- | --- | --- | --- | --- |
| Data steward | Yes | Yes | Yes | No | No |
| Analyst | Yes | Yes | Yes | No | No |
| Risk reviewer | Yes | Yes | Yes | Yes | Yes |
| Approver | Yes | No | No | No | Yes |
| Auditor | Yes | No | No | No | No |
| Workspace administrator / read-only | No | No | No | No | No |

Current session, exact-workspace membership and the existing role-based MFA policy apply on every operation. Administrators do not implicitly gain case-evidence access. Assignment requires a current member eligible to record work; no email, notification or external message is sent.

Creation assigns the creator by default. Assigning another actor during creation requires assignment permission. Only the assigned actor can start work. Notes preserve status and assignment; reassignment preserves status. Resolved work must be reopened before further actions. Reopening assigns the actor who reopened it and clears the old due date/disposition.

Resolution requires in-progress work, a reason, a disposition and a permitted independent reviewer. The creator, current owner and anyone who noted, started or reopened investigation work cannot resolve it. Administrative assignment alone does not count as investigative work. A resolution records follow-up and does not alter source data, waive validation blocks, activate a dataset or make a lending decision.

## Evidence, concurrency and audit

- Capture immutable validation metadata and exactly one stored issue, bound to its run, dataset version, policy, artifact/schema hashes, issue ordinal and rule definition. Evidence JSON is limited to 64 KiB, stored verbatim and checked against its SHA-256 by PostgreSQL.
- Store immutable case headers and append-only revisioned events rather than updating a status projection. Foreign keys require the validation run to belong to the same tenant and require the issue to exist. A deferred constraint rejects a case without its first audited event. The application role has no update/delete grant; always-enabled triggers also reject mutation.
- A change requires the exact expected revision. Transaction-scoped request/case advisory locks serialize competing writes; a stale reviewer gets a conflict instead of replacing someone else's work. The repository uses the normal READ COMMITTED request-pool configuration. PostgreSQL [transaction advisory and row-lock semantics](https://www.postgresql.org/docs/18/explicit-locking.html) informed this boundary.
- UUID request keys bind to the exact actor and canonical command digest. Repeating a committed command returns its original response revision, even after later actions. Reusing its key for a different actor/body fails. Current authorization still precedes replay.
- The write transaction rechecks and locks authoritative session/membership and assignment rows. Already committed revocation/role changes win; concurrent updates serialize with the case commit. Actor and tenant scope must match the bound repository.
- Each event references an audit row with matching tenant, actor, target, action, request and time. Header/event/audit writes commit or roll back together. The existing audit chain includes case state hashes. Database constraints/triggers repeat the critical transition, ownership and independence checks. These controls do not make the database immune to its privileged operator; deployment/checkpoint/restore acceptance remains required.
- Reasons are required, one line, 10–1000 characters; high-confidence contact/account identifiers are rejected. Events are capped at 2,000 per case. This does not replace approved real-data handling or retention/deletion policy.

## Protected routes and screens

Base path: `/api/v1/organizations/{org}/workspaces/{workspace}/cases`.

| Method/path | Behavior |
| --- | --- |
| GET base | Recent case summaries, keyset-paged by creation time/ID |
| POST base | Create from `validation_run_id`, `issue_ordinal`, required reason, optional owner/due date |
| GET `/assignees` | Current eligible members, assignment permission required, UUID-keyset paged |
| GET `/session` | Current actor ID and refreshed CSRF token, authenticated same-origin access |
| GET `/{case_id}` | Original evidence, current revision, permitted action hints and current participant labels |
| GET `/{case_id}/events` | Bounded immutable history page |
| POST `/{case_id}/events` | Revision-checked action with reason; assignment and resolution fields are action-specific |
| GET `/review` or `/{case_id}/review` | Protected list/create/detail/action/history screens |

Creation links from quality review use `/review?run={id}&issue={ordinal}`. The server verifies the source before rendering the create screen. A current user can create from the finding, read captured evidence, select an eligible member, record work, independently resolve/reopen where permitted, and inspect history. Role hints do not authorize writes; the service/transaction checks remain authoritative. Members without dataset-view permission do not get a source-quality link.

Mutation requests require the authoritative signed session, exact Origin, synchronizer CSRF token, UUID `Idempotency-Key`, JSON content type and a strict body schema. Reject duplicate headers/JSON fields, unknown properties, invalid types/dates, non-finite numbers, oversized or slow bodies. Bodies are limited to 8 KiB with a five-second receive deadline. Reads/writes have separate actor rate limits. Errors are safe and responses are no-store with security/CSP headers. Listing/history cursors expire after 15 minutes and bind to actor, tenant and resource.

The member picker uses operator-managed workspace aliases from `memberships.case_label`; these are display aliases, not replacements for verified actor IDs. The application cannot edit aliases. Inactive/ineligible members do not appear as new assignees. Historical actions retain their original actor IDs; displayed aliases reflect current membership metadata. Operators must configure useful, approved aliases rather than relying on generic defaults.

An uncertain write remains locked to its original body/key and original account. A manual retry first refreshes session/CSRF access, refuses a different account, and never replaces the original request with a new intent. Session expiry/access denial after an earlier unknown result does not discard the pending request. A successful response is validated before its result is considered confirmed. Pending state is only held in page memory; before-unload feedback warns against leaving it. This is not durable cross-reload request recovery.

## Host composition

The host constructs `create_case_application` with `postgres_case_services`, the same session/cursor/rate-limit/security configuration as its other protected components, and its owned pool/clock. Pass the resulting application as `cases=` to `create_portal_application` before the quality catch-all. Enable `cases_enabled=True` in the quality/workspace component factories only when the case component is composed. Without this opt-in, their case links stay hidden.

This does not create an identity provider, public credentials, a default key, a database connection, or a login bypass. Production startup/retention/privacy/provider acceptance gates and pool lifecycle remain host responsibilities.

## Acceptance evidence and remaining work

Unit checks exercise role denial, assignment, owner-only start, independent resolution/reopening, request replay, stale revisions, privacy, audit failure and revoked-session reads. Live PostgreSQL checks exercise fresh-session reads, concurrent writes, audit rollback, immutable history, cross-tenant isolation, foreign source references and orphan-case rejection. The temporary application remains separately covered.

HTTP checks exercise signed/revoked sessions, CSRF/origin boundaries, request/cursor binding, strict JSON, permissions, replay/conflict behavior, protected HTML and source selection. Service-backed tests execute the real HTTP factory against PostgreSQL. Offline Node client tests simulate response loss after commit, session expiry, account change, malformed success and known rejection, preserving one committed request. The Quality workflow runs these client checks using the hosted runner's [preinstalled Node runtime](https://github.github.com/gh-aw/reference/self-hosted-runners/).

Still required: managed host/provider and opt-in storage integration, live browser/native assistive-technology review, saved reports/outcome observations, durable import/activation linkage, search/overview prioritization, operational limits and approved pilot acceptance. These component checks do not finish the product phase or the full goal.
