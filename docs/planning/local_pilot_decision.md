# Local acceptance now, managed services after acceptance

Decision recorded: 2026-11-15. The user delegated the environment choice.

Use an isolated local pilot first. No cloud accounts or service settings are
configured, and deploying a paid shared environment before the workflow has
live acceptance would add operating commitments prematurely. Keep PostgreSQL,
OIDC, S3-compatible storage and the worker boundary as the migration seams for a
later managed environment. No production region, jurisdiction, budget or release
approval is implied by this decision.

The local bundle selects PostgreSQL, Valkey, Keycloak with actual OTP, persistent
SeaweedFS and ClamAV, behind a loopback-only TLS edge. Infrastructure images are
version/digest pinned. It uses separate database roles and object identities,
generated independent secrets, explicit pilot-only endpoints and a real storage
contract probe. It never falls back to memory-backed storage or a fake clean
scan. Production configuration continues to reject the `local-pilot` mode.

The anonymous Streamlit app remains independent and available. Local pilot
credentials/configuration are under the ignored, access-protected
`.pulseiq-pilot/` directory. They are preserved on repeat preparation so persistent
identity/database volumes do not lose their matching keys. Local retained data
is not automatically erased by stopping containers. Use synthetic data until
handling, retention and release acceptance are recorded.

The current Windows session is not elevated. No Docker/Podman runtime was found,
WSL status did not report a usable installation, the hypervisor was not active,
and the pilot subdomains did not resolve. The local CA has not been trusted.
Therefore no services were started or declared live. The prepared bundle can run
on a suitable local Linux-container runtime or an explicitly selected isolated
Linux host; a remote container context is rejected by the local preflight.

For this Windows machine, use the open-source Podman Desktop path after an
administrator enables WSL 2 and completes the required restart. Follow the
[official Windows installation guide](https://podman-desktop.io/docs/installation/windows-install).
Configure its Compose provider, add the prepared hosts-file entry and explicitly
trust the generated certificate for the browser user. The [pilot runbook](../../deploy/pilot/README.md)
contains the exact preparation, read-only preflight, validation and launch steps.
The package does not modify Windows features, hosts or trust stores automatically.

Once the local journey passes real provider MFA, storage/scanner behavior,
restart retention, browser/keyboard and analyst acceptance, prepare a separately
reviewable managed-service deployment. Reuse the application's existing strict
production configuration, authoritative subject bindings, independent credentials
and exact-version data/report contracts; do not copy synthetic pilot identities
or mark local acceptance references as production approvals.
