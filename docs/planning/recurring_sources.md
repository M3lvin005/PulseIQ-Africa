# Recurring connections — implemented pilot contract

The optional saved host exposes **Connections** for authenticated active workspace
members. It shows bounded refresh history, exact imported version IDs, downstream
import state, row reconciliation, stale-source alerts and failure codes. The owning
data steward can request refresh/replay, pause and resume. Browser controls require
an authoritative active session, same-origin request, CSRF token and rate limit.
No source credentials, endpoints or SQL are sent to the browser.

## Configure and run

This phase supplies runnable adapters and a one-shot scheduler. No external account
is connected automatically. Copy the [example registry](../../deploy/pilot/recurring-sources.example.json)
to protected server settings, keep only needed connections, replace all example
IDs/endpoints and grant the configured actor an active **data_steward** membership.
The registry uses secret references such as `PULSEIQ_SOURCE_SHEETS_TOKEN`; put actual
credentials in protected environment/secret settings. Never commit the registry,
tokens, provider passwords or service DSNs. Do not register production sources in
the synthetic local pilot. One connection's definition is immutable after first
registration; a changed schema, keys, destination or interval requires a new ID
and explicit review. Pause the superseded connection.

For a fresh database, apply migrations in order through `0016_recurring_sources.sql`.
**Existing prepared pilot init.sql embeds only the migrations present when it was
created.** An operator must apply the additive migration to that database as the
migration owner. Do not regenerate or overwrite `.pulseiq-pilot/` credentials or
assume mounting a newer init file upgrades an existing PostgreSQL volume.
The unlaunched preparation in this workspace has had the additive migration
appended and its manifest updated without rotating credentials. This prepares
first initialization only; it does not migrate any existing database volume.

Runtime environment:

| Setting | Meaning |
| --- | --- |
| `PULSEIQ_RECURRING_DATABASE_DSN` | App-role PostgreSQL DSN with explicit `sslmode=verify-full` and `sslrootcert`; never an admin login |
| `PULSEIQ_SOURCE_*` | Registry-referenced provider credentials, separately revocable |
| `PULSEIQ_RECURRING_S3_REGION` | Quarantine storage region |
| `PULSEIQ_RECURRING_S3_ENDPOINT` | Optional operator-approved HTTPS S3-compatible endpoint; absent uses regional AWS |
| `PULSEIQ_RECURRING_S3_CA_FILE` | Optional private CA bundle for the approved endpoint |
| `PULSEIQ_RECURRING_S3_BUCKET` / `PULSEIQ_RECURRING_S3_OWNER` | Existing private quarantine bucket and exact 12-digit owner |
| `PULSEIQ_SOURCE_S3_ACCESS_KEY` / `PULSEIQ_SOURCE_S3_SECRET_KEY` | Explicit restricted quarantine writer credentials |

Run from the installed project environment, with settings loaded securely:

```powershell
python -m pulseiq.recurring_runtime register --registry C:\protected\sources.json
python -m pulseiq.recurring_runtime refresh --registry C:\protected\sources.json
python -m pulseiq.recurring_runtime status --registry C:\protected\sources.json
python -m pulseiq.recurring_runtime retry --registry C:\protected\sources.json --connection CONNECTION_UUID
```

`pause` and `resume` accept the same arguments. Register once, then invoke `refresh`
once a minute using the deployment supervisor or host scheduler. The durable due
time means that idle ticks do not fetch. Configure a **four-minute hard process
deadline**, shorter than the five-minute database lease, and no overlapping
unbounded supervisors. A killed process becomes reclaimable after lease expiry.
Run this connector process separately from the scanner worker, with egress limited
to the exact configured provider/database and storage destinations. It is not
enabled in the prepared local Compose bundle, since no providers are configured.

## Provider boundaries

- **Sheets:** reads the selected bounded range via Sheets v4 `values.get`, rows and
  unformatted values. Grant only the `spreadsheets.readonly` OAuth scope and file
  access. Supply either a bearer token directly in `PULSEIQ_SOURCE_*`, or an OAuth
  refresh credential JSON (`{"refresh_token","client_id","client_secret"}`, with
  optional `"token_uri"` defaulting to `https://oauth2.googleapis.com/token`) so
  the adapter exchanges the refresh token for a fresh access token on each run.
  Trailing omitted blank cells are padded. A range is an intentional
  selected snapshot: data outside it is not observed. Include a stable unique
  business key and map dates/units explicitly in intake review.
  Source date columns must use ISO date text (`YYYY-MM-DD`) in an approved export
  range. Unformatted Sheets date cells can be serial numbers; this adapter does
  not infer an epoch or locale and does not silently reinterpret them as dates.
- **PostgreSQL:** an operator-approved, pinned `hostaddr` and named TLS host,
  certificate verification, a read-only transaction and quoted relation/column
  identifiers. No arbitrary SQL/DSN is accepted from browsers. Grant the provider
  account SELECT only on an approved export view, deny function-execution side
  effects, and restrict network egress. SQL-side per-cell size guards and a
  one-row cursor batch bound transferred values; statement/lock/connect timeouts
  and the process supervisor bound work. Private provider IPs require explicit
  operator configuration. No incremental watermark or writeback is performed.
- **HTTPS JSON:** exact operator-approved HTTPS URL without userinfo, query token
  or fragment. The response must be a complete JSON array of flat records matching
  configured columns. Public IPs only; all DNS results are checked and the chosen
  address is pinned for the TLS connection. No proxies, redirects, cookie sharing,
  pagination, compression or arbitrary browser URL entry. Use a dedicated full
  snapshot/export endpoint; paginated data must not be presented as complete.

All adapters cap 50,000 records, 200 columns, 32,768 characters per value and 10MiB
serialized CSV. Oversize/shape errors fail the refresh rather than silently truncate.
Duplicate/blank business keys and duplicate JSON fields are rejected. Reconciliation
stores only hashed business keys and row hashes: added, removed, changed, unchanged.
Dates, currencies and business definitions are still confirmed by a steward.

## Durable behavior and recovery

A scoped transaction locks due work with `SKIP LOCKED`. A fresh UUID lease token
fences concurrent/stale completion, with a database-clock expiry check after object
storage I/O. Active stewardship is checked at claim, completion and recovery.
Membership revocation prevents subsequent publishing. The source snapshot is first
written to quarantine with checksum and conditional creation, then trusted HEAD
metadata is verified. The version and existing `dataset.scan` import job commit
atomically with refresh history. There is no automatic activation, automatic
mapping approval or bypass of malware scanning/validation.

The baseline is the **last fetched snapshot**, not the last validated/activated
version. “Import queued” is explicitly distinct from downstream success. Stable
ordering and checksum detect unchanged data and avoid duplicate imports. Explicit
**Refresh now** is a replay request: it clears the deduplication checksum so an
unchanged source can be imported again after a downstream failure. Resume alone
preserves deduplication. Existing readers remain pinned to their chosen version.

Retryable network/429/5xx/storage failures back off 5, 10, 20, 40 minutes, then pause
after five failures. Authentication revocation, duplicate keys and schema changes
pause immediately; fix the secret or register a newly reviewed definition before
resuming. The page shows in-app alerts; no email/SMS/webhook is sent or configured.
Stale means no success after twice the expected interval (or an initial schedule
overdue by an interval). Latest 200 sources/events are shown; this is an explicitly
bounded history view, not an unbounded audit export.

If the process dies after object write but before database commit, a quarantine
object may remain. Apply an explicitly approved quarantine expiry policy; a failed/revoked
lease cannot publish it. Database/object backup and deletion acceptance remain
deployment responsibilities. Current tests establish source behavior and database
integration; no live Sheets/database/API credentials or egress are claimed tested.

## Primary implementation references

- [Sheets values.get](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/get)
- [Sheets authorization scopes](https://developers.google.com/workspace/sheets/api/scopes)
- [Psycopg transaction configuration](https://www.psycopg.org/psycopg3/docs/basic/transactions.html)

These document the exact read endpoint, ROWS/rendering options, read-only OAuth
scope and read-only transaction setup used by the adapters.
