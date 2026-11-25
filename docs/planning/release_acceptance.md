# Release acceptance and recovery

These checks apply to the deployment/workspace being released. Passing source
tests is implementation evidence; it does not accept a different environment,
an actual recovery, assistive technology or a real analyst's workflow.

## Evidence gate

Start with `deploy/release/acceptance.example.json`. All ten checks initially
remain absent. Each completed check needs a named reviewer, actual acceptance
time, exact environment and scope, an evidence artifact path beneath a private
evidence root, and its SHA-256. Do not include raw customer data, bearer tokens,
passwords or connection strings in evidence. Keep sensitive recordings private.

```powershell
.venv/Scripts/python.exe -m pulseiq.release_readiness check acceptance.json --evidence-root PRIVATE_EVIDENCE_DIRECTORY
```

Exit 0 means every scoped artifact is present, hashes match and explicit passes
are no more than 30 days old. Exit 1 means outstanding evidence; exit 2 means
invalid input. Evidence cannot be dated in the future. Local-pilot acceptance
never becomes production acceptance. This checks the evidence record, not the
truth of an operator's attestation; the reviewer is accountable for the actual
task. Tests and synthetic fixtures must not be submitted as real-user evidence.

Each `checks` entry follows this shape, populated only after the actual task:

```json
{
  "complete_workflow": {
    "status": "passed",
    "environment": "local-pilot",
    "scope": "EXACT_DEPLOYMENT_AND_WORKSPACE",
    "reviewer": "REVIEWER_REFERENCE",
    "accepted_at": "ACTUAL_TIME_WITH_TIMEZONE",
    "artifact": "workflow-observation.json",
    "sha256": "ACTUAL_ARTIFACT_SHA256"
  }
}
```

## Tasks that earn each pass

| Check | Required observation |
| --- | --- |
| `data_definitions` | Business owner accepts row grain, currency/unit, time zone, returns/sign conventions, operational denominators and inventory snapshot semantics. Confirm unmapped/unavailable fields remain unavailable. |
| `retention_deletion` | Approve lifetimes, legal holds, audit retention and backup expiry. Test an abandoned upload, source deletion, saved reports/outcomes referencing it, object versions and recovery from old backups. Record which copies still exist and when they expire. A planner output alone is insufficient. |
| `backup_restore` | Capture consistent database, identity and all referenced object bytes; recover into an isolated stack, verify hashes/row counts, sign in, reopen an exact-version report and outcome. Measure loss window and recovery time against owner-approved targets. |
| `accessibility_keyboard` | In both themes use only keyboard for upload, mapping, charts, drill-down, assignment, comparisons, refresh recovery and export. Verify names, order, visible focus, no traps and status announcements. |
| `accessibility_screen_reader` | Representative NVDA/Chrome or Firefox and VoiceOver/Safari tasks. Read chart alternatives and compare exact numbers; verify alerts and errors are announced. Record combinations actually used. |
| `accessibility_zoom` | Actual browser 200% and 400% zoom, 320 CSS px reflow, large text, reduced motion, high contrast and long/worst-case values. No clipped controls or unavailable export actions. |
| `real_user_workflow` | Representative analysts complete unprompted tasks on their accepted source semantics. Record task success, misunderstandings, time, findings and accepted remediation; developer simulation does not count. |
| `tenant_isolation` | Two organizations/workspaces with independent actors. Revoke access during a read/action; retry stale revision, cursor and report URL. Confirm scoped evidence, no cross-tenant object access and safe recovery messages. |
| `source_refresh_recovery` | Refresh each configured real source, unchanged refresh, changed/reconciled refresh, schema drift, expired/revoked credential, rate limit and interrupted job. Verify no duplicate activation and that previous analysis stays reproducible. |
| `complete_workflow` | Fresh login with real OTP → connect/refresh → scan/map/validate → explicit activation → investigate → assign/due work → observe → later-session comparison → save/download report → sign out/return. Also complete anonymous upload → analysis → download → reset without sign-in. |

## Encrypted recovery exports

`pulseiq.recovery_bundle` packages an **operator-captured** coherent export set.
It does not capture services or execute SQL. It encrypts the manifest, file names
and exact file bytes with AES-256-GCM using a fresh random nonce. SHA-256 checks
also verify each recovered file. The pilot limit is 64 MiB total and 2,048 files;
larger deployments need the managed backup system and object-version manifests.

1. Put the pilot into a maintenance window: block new writes, stop refresh/import
   supervisors and uploads, then wait for running jobs. A database snapshot alone
   cannot establish consistency with independently changing object/identity data.
2. Use trusted PostgreSQL 18 tools and private service/password configuration to
   export the application database and separate identity database in custom
   format (`pg_dump --format=custom --no-password --file=...`). Include restricted
   role definitions without password hashes or securely provision matching roles
   in the recovery stack. Preserve ownership, grants, RLS, triggers and extensions.
3. Capture every referenced original/normalized object and needed quarantine
   upload, object version/checksum/metadata and required non-secret configuration.
   An empty bucket needs an explicit inventory file under category `object`.
   Keep service secrets/CA private keys in separate encrypted secret recovery;
   do not include `.pulseiq-pilot/` recursively.
4. Enumerate explicit files in `capture.json`; no recursive file discovery occurs:

```json
{"files":[
  {"path":"app.dump","category":"database"},
  {"path":"identity.dump","category":"identity"},
  {"path":"objects/inventory.json","category":"object"},
  {"path":"objects/normalized-example.parquet","category":"object"}
]}
```

5. Supply an independently generated base64 32-byte key through private
   `PULSEIQ_RECOVERY_KEY` environment configuration. Keep an offline/separate
   copy of the key; never place it beside the bundle or in logs/chat.

```powershell
.venv/Scripts/python.exe -m pulseiq.recovery_bundle pack PRIVATE_CAPTURE_DIRECTORY --destination PRIVATE_BACKUP_PATH --capture-reference CAPTURE_RECORD_REFERENCE
.venv/Scripts/python.exe -m pulseiq.recovery_bundle verify PRIVATE_BACKUP_PATH
.venv/Scripts/python.exe -m pulseiq.recovery_bundle recover PRIVATE_BACKUP_PATH --destination NEW_PRIVATE_RECOVERY_DIRECTORY
```

Existing bundle paths and recovery directories are refused. No plaintext is
written before the complete encrypted container, paths and checksums validate.
Recovered files receive a private directory ACL. Failed disk writes can leave a
partial **new** recovery directory; inspect it and choose a fresh directory for
retry. Commands print counts/hashes only. Restored SQL is never executed by this
tool. Import trusted exports with `pg_restore --exit-on-error --single-transaction`
into an independently provisioned empty isolated database; never use `--clean`
against a live deployment. Restore object bytes/metadata and identity separately,
then perform the `backup_restore` workflow above. The tool always reports
`live_restore_accepted: false`: file recovery alone cannot accept service recovery.

Primary contracts: [PostgreSQL pg_dump](https://www.postgresql.org/docs/18/app-pgdump.html),
[pg_restore](https://www.postgresql.org/docs/18/app-pgrestore.html),
[Cryptography authenticated encryption](https://cryptography.io/en/stable/hazmat/primitives/aead/).

## Retention review

`pulseiq.release_readiness retention-plan INVENTORY.json` is deliberately read-only.
Input includes exact scope and each record's `id`, `scope`, `kind`, aware
`created_at`, `sha256`, boolean `legal_hold` and explicit `references` list.
Kinds are `abandoned_upload`, `saved_data` and `backup`; approved policy supplies
`reference`, `abandoned_upload_days`, `saved_data_days`, `backup_days`.
It emits a deterministic, hashed plan and never deletes data.

Legal holds and referenced history remain retained even after a lifetime elapses.
Unreferenced saved data still requires privileged erasure review: existing
immutable report/outcome/audit triggers must not be silently disabled. A later
approved erasure procedure must quiesce writers, re-resolve every reference and
hold, handle versioned object copies and old backups, record deletion receipts,
and prevent restore from resurrecting deleted data. No general-purpose browser
delete button or bypass of immutable evidence is introduced by this phase.

## Current boundary

Local encrypted exact-byte recovery and evidence/retention logic can be tested
without live services. Full database/object/identity restoration, physical
erasure, assistive-technology checks and real-user acceptance remain open until
the actual environment, owners and users are available. The Windows local pilot
still requires its documented runtime/hostname/CA setup before service acceptance.
