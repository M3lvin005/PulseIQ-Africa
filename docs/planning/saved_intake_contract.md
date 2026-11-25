# Optional saved intake

The saved host exposes an explicit file-retention choice. Signing in never copies
data from the anonymous Streamlit session. Saved intake currently accepts one CSV
up to 10 MiB; the anonymous Excel intake is a separate workflow.

## Journey

1. Open the saved intake screen in a currently permitted workspace.
2. Choose a CSV, review its filename/size and confirm retention arrangements.
   The browser computes SHA-256 before asking for a reservation.
3. The server reserves an exact tenant/dataset/version key and bounded S3 form.
   The browser sends the reviewed file directly to the configured regional
   quarantine endpoint without application cookies or CSRF credentials.
4. Completion compares trusted storage metadata with the original size, type and
   checksum. Mismatches are durably quarantined. Matching objects queue the real
   scan/normalization pipeline; queued state is never displayed as completed.
5. Review the trusted schema. Every field starts unmapped. Confirm selected
   business meanings, nullability, amount/currency/time semantics and a reason.
   Validation is queued and its actual state is visible.
6. Open the completed original validation, then explicitly select eligible
   capabilities for activation. Charts consume the selected immutable source.

The history shows the latest 50 visible versions, with their stages, safe job
status, schema and completed validation reference. This lets another authenticated
session resume actual saved stages without retaining the browser's selected file.

## Boundaries

- Routes live under `/api/v1/organizations/{org}/workspaces/{workspace}/intake`:
  GET `review`, `session`, `status`; POST `reserve`, `complete`, `mapping`.
- Current signed/server session, membership, role permission, exact Origin/CSRF,
  rate limits, canonical identifiers, strict bounded JSON, no-store and CSP apply.
- Only intake HTML allows its exact configured S3 origin in `connect-src`.
  The form policy key and checksum must match the reserved command. There is no
  arbitrary browser-supplied upload endpoint or broad storage-origin wildcard.
- Dataset creation, reservation and audit share one request-role transaction.
  Retries bind actor/request to exact immutable expectations and reuse one version.
  Presigned forms can be reissued only within the original ten-minute window.
- Mapping retries compare the original confirmed fields/schema/reason and reuse
  one immutable mapping and validation job, even after processing advances.
- Mutation authorization and current session/membership rows are checked/locked
  in the same transaction as the save. Source writes retain forced tenant RLS.
- Unknown browser writes retain their actor/body/key, refresh CSRF before retry,
  block another save, and warn before navigation. A lost S3 result can be checked
  through trusted completion rather than creating another reservation. Page-memory
  retries do not survive reload; the server stage/history remains authoritative.
- No real malware verdict, object service, queue, provider login, retention policy,
  deletion procedure or operating target is fabricated by these components.

## Verification

HTTP tests cover explicit saving, exact endpoint hardening, strict inputs,
session/integrity denial, mapping semantics and safe failures. The offline Node
check executes the shipped client through lost-save, account-change, malformed
success and lost-upload recovery.

The disposable PostgreSQL integration runs reservation, completion, real scan and
normalization handlers, mapping, validation, activation and exact-version analysis
using actual request/worker database roles. Object storage and the scanner are
explicit test doubles; it does not establish a deployed service or real malware
protection. A second case verifies quarantine commit, signing rollback and expiry.
Root verification records the database execution result separately.

Live acceptance still requires operator-provisioned storage CORS/IAM, scanner,
worker/outbox/queue, provider identity, approved retention/deletion arrangements,
representative data and browser/accessibility checks.
