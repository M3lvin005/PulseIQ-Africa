# Isolated saved-data worker

The optional saved web app queues real jobs. A separate worker performs malware
scanning, normalization and confirmed-mapping validation. It never starts inside
Streamlit or the web host and never substitutes a clean result for an unavailable
scanner.

## Required setup

Use Python 3.12 on a host with local Unix-domain socket support and a real isolated
ClamAV `clamd` daemon. Configure a bounded INSTREAM limit matching the application's
10 MiB maximum, protect the socket from untrusted clients and keep malware
signatures current. Unsupported platforms or unavailable sockets fail the scan;
the prototype's Windows UI does not provide a scanner by itself.

Supply only these worker settings through the deployment secret store:

| Setting | Meaning |
| --- | --- |
| `PULSEIQ_ENVIRONMENT` | `production` |
| `PULSEIQ_WORKER_DATABASE_URL` | Verified-TLS direct `pulseiq_worker` login to the migrated database |
| `PULSEIQ_QUARANTINE_BUCKET` | Bucket receiving constrained browser uploads |
| `PULSEIQ_ORIGINALS_BUCKET` | Bucket for verified clean originals |
| `PULSEIQ_NORMALIZED_BUCKET` | Bucket for immutable normalized Parquet |
| `PULSEIQ_AWS_REGION` | Explicit region matching the buckets |
| `PULSEIQ_EXPECTED_BUCKET_OWNER` | Twelve-digit AWS account ID |
| `PULSEIQ_CLAMD_SOCKET` | Explicit absolute local daemon socket path |

The worker does not load browser signing keys, login secrets or the auth database
login. Its AWS identity needs scoped quarantine reads, clean-original promotion
and reads, and normalized writes/reads. Current adapters use AES256; KMS-only
bucket policies are unsupported. Provision roles and migrations separately.

## Run and supervise

`python -m pulseiq.saved_worker check-config` performs structural checks without
opening services. `python -m pulseiq.saved_worker run-once` selects at most one due
scan or validation job. `run-job <canonical-job-uuid>` executes one known job.
The installed `pulseiq-worker` command is equivalent. A bounded `--limit` up to ten
is available, but use the single-job default for supervision.

Each invocation **must run under an external hard process deadline of four
minutes**, shorter than the five-minute database lease. Configure this in the
actual service supervisor and verify that it terminates child work. Operation
timeouts alone do not enforce a whole-job deadline. This primitive does not
install a supervisor, implement heartbeats or claim unattended operating acceptance.

Repeat supervised single-job invocations to process due work. Selection commits
before external I/O. The existing runner claims a token-bound lease, settles
success/failure and schedules bounded retries. Competing workers may select the
same UUID; an unclaimed duplicate performs no processing. Expired running jobs
can recover, and exhausted attempts are durably classified. Audit outbox delivery
is a separate existing service and is not installed by this command.

Startup checks the actual worker identity, restricted privileges, required schema
security and grants. The role intentionally has column-scoped dataset lifecycle
updates; broad table update permission is not required. Resources close after
success or failure, and reported errors omit connection secrets.

## Acceptance still required

Verify actual scanner clean/malware/error responses, owner/region/IAM/CORS and
encryption settings, process deadlines, crashed-worker recovery, retries, queued
status visibility and object lifecycle cleanup with approved representative data.
The local pipeline tests use fake object storage and a fake scanner alongside
real database repositories; they do not establish live provider or scanner health.
