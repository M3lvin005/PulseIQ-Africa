# Local pilot object storage

Use **SeaweedFS 4.53** for the isolated local pilot. It is a persistent object
store, not an in-memory AWS mock. Keep production on the existing configured S3
adapter and verify the target's actual storage contract before using real data.

Pinned publisher image:

```text
chrislusf/seaweedfs:4.53@sha256:ccad23e18639c8b98cee17e7100b95830a06077b56d8e5b006d6dcf8ec5e94a0
```

The official repository is active and the [4.53 release](https://github.com/seaweedfs/seaweedfs/releases/tag/4.53)
was published November 8, 2026. The [publisher registry tag](https://hub.docker.com/v2/repositories/chrislusf/seaweedfs/tags/4.53)
was checked for that digest. Do not replace this pin with `latest`. MinIO's
[community repository is archived](https://github.com/minio/minio), so it was not
selected for a new maintained pilot.

## Verified source coverage and remaining proof

The pinned [POST policy handler](https://github.com/seaweedfs/seaweedfs/blob/4.53/weed/s3api/s3api_object_handlers_postpolicy.go)
validates the signed policy and exact size range and forwards validated `X-Amz-*`
form fields to the object writer. The [object writer](https://github.com/seaweedfs/seaweedfs/blob/4.53/weed/s3api/s3api_object_handlers_put.go)
computes requested SHA-256 checksums, compares the expected checksum and implements
conditional writes. The [object response handler](https://github.com/seaweedfs/seaweedfs/blob/4.53/weed/s3api/s3api_object_handlers.go)
returns stored checksums when `ChecksumMode=ENABLED` is requested for the whole
object. These are source findings, **not a completed runtime acceptance test**.

`ExpectedBucketOwner` enforcement has not been established. The probe reports
that negative check separately. A successful local-pilot report must never be
presented as production owner/IAM or encryption acceptance.

## Persistent service configuration

The pinned [server flags](https://github.com/seaweedfs/seaweedfs/blob/4.53/weed/command/server.go)
support this all-in-one local service command:

```text
server -dir=/data -s3 -s3.port=8333
  -s3.domainName=objects.pulseiq.localhost
  -s3.config=/etc/seaweed/s3.json
  -s3.allowedOrigins=https://pulseiq.localhost
  -s3.port.iceberg=0 -s3.port.lance=0
```

Keep `/data` on a named persistent volume. The embedded filer defaults its
LevelDB directory to the master's metadata directory, whose default is `-dir`.
Do not publish the internal master, volume, filer or S3 ports on the host. The
pilot TLS edge routes the exact object hosts and preserves the signed Host.

The [credential configuration schema](https://github.com/seaweedfs/seaweedfs/blob/4.53/weed/pb/iam.proto)
has `accounts` and `identities`. Accounts contain `id`, `displayName`,
`emailAddress`; each identity has `name`, `credentials` (`accessKey`, `secretKey`),
`actions` and an `account` reference. Generate private keys locally; never commit
an actual credential file. Give the web identity quarantine read/write and
normalized read access; give the worker quarantine reads, originals promotion
and normalized writes/reads. Reserve administrative credentials for initialization
and this disposable probe. Do not configure an anonymous identity.

## Required runtime contract probe

After the runtime, TLS edge, DNS/host aliases and private pilot credentials are
configured, execute:

```text
python deploy/pilot/storage-contract-probe.py
  --endpoint https://objects.pulseiq.localhost
  --ca-file <generated-pilot-ca.crt>
  --bucket pulseiq-probe --owner 123456789012
  --addressing-style virtual
```

The bucket must already exist. Supply only generated local-pilot access keys in
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. The probe does not fall back to a
user's AWS profile or cloud metadata credentials. It permits only an explicit
HTTPS `.localhost` endpoint on port 443, verifies the supplied CA, sends no app
cookies, follows no redirects and uses no ambient HTTP proxy.

It tests a real signed browser POST, an invalid checksum, an invalid size with a
valid checksum, trusted HEAD SHA-256/size metadata, immutable conditional PUT,
copy/checksum preservation and bounded exact bytes. Failure exits nonzero.
`--require-owner-enforcement` additionally requires wrong-owner HEAD to be denied.
Without that flag, lack of owner-header enforcement is explicitly reported and
never treated as production acceptance.

Only five disposable objects below a fresh `_pulseiq-contract-probe/<uuid>/`
prefix are removed. Existing bucket contents are not listed or deleted. Probe
cleanup failure also exits nonzero. Successful execution is evidence about the
running endpoint, not proof of durable backups, cross-account isolation or
server-side encryption at rest. Restart/recovery and production service acceptance
are separate checks.

This Windows machine had no usable Docker/Podman/WSL runtime during preparation,
so the probe has **not** been run against a live SeaweedFS service. Unit tests
exercise probe behavior with explicit fakes and do not establish compatibility.
