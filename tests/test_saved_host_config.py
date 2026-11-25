"""Optional retained hosting cannot inherit anonymous/demo credentials."""

import pytest

from pulseiq.production_config import ProductionConfigurationError, load_saved_host_config, saved_workspace_entry_url
from test_production_config import _environment, _secret


def environment() -> dict[str, str]:
    values = _environment()
    values.update(
        PULSEIQ_DATABASE_URL="postgresql://pulseiq_app@db.internal/pulseiq?sslmode=verify-full",
        PULSEIQ_AUTH_DATABASE_URL="postgresql://pulseiq_auth@db.internal/pulseiq?sslmode=verify-full",
        PULSEIQ_LOGIN_BINDING_KEY_B64=_secret(b"l"),
        PULSEIQ_CURSOR_SIGNING_KEY_B64=_secret(b"u"),
        PULSEIQ_FILENAME_BINDING_KEY_B64=_secret(b"f"),
        PULSEIQ_OIDC_MFA_AMR_VALUES="mfa,otp",
        PULSEIQ_OIDC_CLIENT_AUTH_METHOD="none",
        PULSEIQ_NORMALIZED_BUCKET="pulseiq-normalized",
        PULSEIQ_AWS_REGION="eu-west-1",
        PULSEIQ_EXPECTED_BUCKET_OWNER="123456789012",
    )
    return values


@pytest.mark.parametrize(
    "origin", ["", "http://localhost:8502", "https://user:secret@example.com", "https://x.com/?data=x"]
)
def test_optional_entry_does_not_expose_unconfigured_or_unsafe_navigation(origin: str) -> None:
    assert saved_workspace_entry_url({"PULSEIQ_SAVED_APP_ORIGIN": origin}) is None


def test_optional_entry_is_only_a_link_to_the_separate_saved_app() -> None:
    assert saved_workspace_entry_url({"PULSEIQ_SAVED_APP_ORIGIN": "https://saved.pulseiq.africa"}) == (
        "https://saved.pulseiq.africa/saved"
    )


def test_saved_host_explicit_policy_and_secret_safe_representation() -> None:
    config = load_saved_host_config(environment())
    assert config.mfa_amr_values == frozenset({"mfa", "otp"})
    assert config.oidc_client_secret is None
    assert "postgresql" not in repr(config)
    assert "binding_key" not in repr(config)
    values = environment()
    values.update(PULSEIQ_OIDC_CLIENT_AUTH_METHOD="client_secret_post", PULSEIQ_OIDC_CLIENT_SECRET="private-value")
    assert load_saved_host_config(values).oidc_client_secret == "private-value"
    assert "private-value" not in repr(load_saved_host_config(values))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PULSEIQ_DATABASE_URL", "postgresql://owner@db.internal/pulseiq?sslmode=verify-full"),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_app@db.internal/pulseiq?sslmode=verify-full"),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_auth@other.internal/pulseiq?sslmode=verify-full"),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_auth@db.internal/other?sslmode=verify-full"),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_auth@db.internal/pulseiq?sslmode=verify-full&options=x"),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_auth@db.internal/pulseiq?sslmode=verify-full&host=x"),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_auth@db.internal/pulseiq?sslmode=verify-full&sslkey="),
        ("PULSEIQ_AUTH_DATABASE_URL", "postgresql://pulseiq_auth@localhost/pulseiq?sslmode=disable"),
        ("PULSEIQ_LOGIN_BINDING_KEY_B64", ""),
        ("PULSEIQ_CURSOR_SIGNING_KEY_B64", "bad"),
        ("PULSEIQ_LOGIN_BINDING_KEY_B64", _secret(b"s")),
        ("PULSEIQ_CURSOR_SIGNING_KEY_B64", _secret(b"l")),
        ("PULSEIQ_FILENAME_BINDING_KEY_B64", _secret(b"l")),
        ("PULSEIQ_OIDC_MFA_AMR_VALUES", ""),
        ("PULSEIQ_OIDC_MFA_AMR_VALUES", "mfa,mfa"),
        ("PULSEIQ_OIDC_MFA_AMR_VALUES", "mfa, OTP"),
        ("PULSEIQ_OIDC_CLIENT_AUTH_METHOD", "client_secret_basic"),
        ("PULSEIQ_OIDC_CLIENT_AUTH_METHOD", "client_secret_post"),
        ("PULSEIQ_OIDC_CLIENT_SECRET", "unexpected"),
        ("PULSEIQ_NORMALIZED_BUCKET", "Bad/Bucket"),
        ("PULSEIQ_AWS_REGION", "invalid"),
        ("PULSEIQ_EXPECTED_BUCKET_OWNER", "123"),
        ("PULSEIQ_REDIS_URL", "rediss://redis.internal/0?ssl_cert_reqs=required&ssl_check_hostname=false"),
        ("PULSEIQ_REDIS_URL", "rediss://redis.internal/0?ssl_cert_reqs=required&socket_timeout=0"),
        ("PULSEIQ_REDIS_URL", "rediss://redis.internal/0?ssl_cert_reqs=required&ssl_ca_certs="),
        ("PULSEIQ_REDIS_URL", "rediss://redis.internal/0?ssl_cert_reqs=required#ignored"),
    ],
)
def test_saved_host_rejects_ambiguous_or_incomplete_configuration(name: str, value: str) -> None:
    values = environment()
    values[name] = value
    with pytest.raises(ProductionConfigurationError) as failure:
        load_saved_host_config(values)
    assert "postgresql" not in str(failure.value)
    assert "unexpected" not in str(failure.value)


def test_missing_host_fields_are_reported_together() -> None:
    values = _environment()
    with pytest.raises(ProductionConfigurationError) as failure:
        load_saved_host_config(values)
    assert set(failure.value.invalid_fields) >= {
        "PULSEIQ_AUTH_DATABASE_URL",
        "PULSEIQ_LOGIN_BINDING_KEY_B64",
        "PULSEIQ_CURSOR_SIGNING_KEY_B64",
        "PULSEIQ_OIDC_MFA_AMR_VALUES",
        "PULSEIQ_OIDC_CLIENT_AUTH_METHOD",
    }
