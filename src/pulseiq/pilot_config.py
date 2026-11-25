"""Explicit isolated-pilot settings, never a production configuration fallback."""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import quote

from .production_config import ProductionConfigurationError, ProductionSecurityConfig, SavedHostConfig
from .saved_worker_config import SavedWorkerConfig

PILOT_ORIGIN = "https://pulseiq.localhost"
PILOT_ISSUER = "https://identity.pulseiq.localhost/realms/pulseiq-pilot"
PILOT_OBJECT_ORIGIN = "https://objects.pulseiq.localhost"
PILOT_UPLOAD_ORIGIN = "https://pulseiq-quarantine.objects.pulseiq.localhost"
PILOT_CA = "/run/pulseiq/tls/ca.crt"
PILOT_OWNER = "123456789012"
PILOT_BUCKETS = ("pulseiq-quarantine", "pulseiq-originals", "pulseiq-normalized")
_KEY_NAMES = (
    "SESSION_SIGNING_KEY",
    "CSRF_KEY",
    "RATE_LIMIT_PEPPER",
    "LOGIN_BINDING_KEY",
    "CURSOR_SIGNING_KEY",
    "FILENAME_BINDING_KEY",
)


@dataclass(frozen=True, slots=True)
class PilotSettings:
    environment: Mapping[str, str] = field(repr=False)

    def __post_init__(self) -> None:
        if self.environment.get("PULSEIQ_ENVIRONMENT") != "local-pilot":
            raise ProductionConfigurationError(("PULSEIQ_ENVIRONMENT",))

    def secret(self, name: str) -> str:
        value = self.environment.get(name, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{24,128}", value):
            raise ProductionConfigurationError((name,))
        return value

    def keys(self) -> tuple[bytes, ...]:
        values = []
        for key in _KEY_NAMES:
            name = "PILOT_" + key + "_B64"
            value = self.secret(name)
            try:
                decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
            except ValueError:
                raise ProductionConfigurationError((name,)) from None
            if len(decoded) < 32:
                raise ProductionConfigurationError((name,))
            values.append(decoded)
        if len(set(values)) != len(values):
            raise ProductionConfigurationError(tuple("PILOT_" + key + "_B64" for key in _KEY_NAMES))
        return tuple(values)

    def database_url(self, role: str, secret_name: str) -> str:
        if role not in {"pulseiq_app", "pulseiq_auth", "pulseiq_worker"}:
            raise ValueError("Unsupported pilot runtime role.")
        password = quote(self.secret(secret_name), safe="")
        return f"postgresql://{role}:{password}@postgres:5432/pulseiq_pilot?sslmode=verify-full&sslrootcert={PILOT_CA}"

    def host(self) -> SavedHostConfig:
        keys = self.keys()
        # These references explicitly record that a local pilot has no production
        # acceptance. The production loader is never invoked or bypassed here.
        unaccepted = "local-pilot/not-production-approved"
        provider = PILOT_ISSUER + "/protocol/openid-connect"
        security = ProductionSecurityConfig(
            app_origin=PILOT_ORIGIN,
            allowed_origins=frozenset({PILOT_ORIGIN}),
            oidc_issuer=PILOT_ISSUER,
            oidc_authorization_endpoint=provider + "/auth",
            oidc_token_endpoint=provider + "/token",
            oidc_jwks_uri=provider + "/certs",
            oidc_client_id="pulseiq-pilot",
            oidc_redirect_uri=PILOT_ORIGIN + "/auth/callback",
            session_key_id="local-pilot-v1",
            session_signing_key=keys[0],
            csrf_key=keys[1],
            rate_limit_pepper=keys[2],
            database_url=self.database_url("pulseiq_app", "PILOT_APP_DB_PASSWORD"),
            redis_url=f"rediss://pulseiq:{self.secret('PILOT_REDIS_PASSWORD')}@redis:6379/0?ssl_cert_reqs=required&ssl_ca_certs={PILOT_CA}",
            quarantine_bucket=PILOT_BUCKETS[0],
            kms_key_arn=unaccepted,
            malware_scanner_endpoint="https://scanner.pulseiq.localhost",
            audit_checkpoint_key_arn=unaccepted,
            privacy_acceptance_reference=unaccepted,
            security_acceptance_reference=unaccepted,
            restore_drill_reference=unaccepted,
        )
        return SavedHostConfig(
            security=security,
            auth_database_url=self.database_url("pulseiq_auth", "PILOT_AUTH_DB_PASSWORD"),
            login_binding_key=keys[3],
            cursor_signing_key=keys[4],
            filename_binding_key=keys[5],
            mfa_amr_values=frozenset({"otp"}),
            normalized_bucket=PILOT_BUCKETS[2],
            aws_region="us-east-1",
            expected_bucket_owner=PILOT_OWNER,
            oidc_client_secret=self.secret("PILOT_OIDC_CLIENT_SECRET"),
        )

    def worker(self) -> SavedWorkerConfig:
        return SavedWorkerConfig(
            self.database_url("pulseiq_worker", "PILOT_WORKER_DB_PASSWORD"),
            *PILOT_BUCKETS,
            "us-east-1",
            PILOT_OWNER,
            "/run/clamav/clamd.sock",
        )
