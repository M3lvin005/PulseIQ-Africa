"""Pilot preparation isolates generated secrets and never rotates existing state."""

import json
import shutil
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import padding

from pulseiq.pilot_config import PilotSettings
from pulseiq.pilot_setup import PILOT_NAMES, prepare_pilot
from pulseiq.production_config import ProductionConfigurationError, load_saved_host_config

ROOT = Path(__file__).resolve().parents[1]


def environment(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if line)


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    root = tmp_path_factory.mktemp("pilot")
    (root / "deploy/pilot").mkdir(parents=True)
    shutil.copy(ROOT / "pyproject.toml", root / "pyproject.toml")
    shutil.copy(ROOT / "deploy/pilot/keycloak-realm.template.json", root / "deploy/pilot")
    shutil.copytree(ROOT / "db/migrations", root / "db/migrations")
    return root, prepare_pilot(root)


def test_generated_settings_are_separate_from_production_and_worker_has_no_web_keys(prepared):
    _, path = prepared
    app = environment(path / "app.env")
    worker = environment(path / "worker.env")
    settings = PilotSettings(app)
    assert settings.host().mfa_amr_values == frozenset({"otp"})
    assert "not-production-approved" in settings.host().security.security_acceptance_reference
    assert PilotSettings(worker).worker().database_url.startswith("postgresql://pulseiq_worker:")
    assert not any("SIGNING" in key or "OIDC" in key or "APP_DB" in key for key in worker)
    assert app["PILOT_S3_ACCESS_KEY"] != worker["PILOT_S3_ACCESS_KEY"]
    with pytest.raises(ProductionConfigurationError):
        load_saved_host_config(app)
    assert all(secret not in repr(settings) for secret in app.values() if len(secret) > 24)


def test_prepare_preserves_credentials_and_refuses_existing_directory(prepared):
    root, path = prepared
    original = (path / "app.env").read_bytes()
    with pytest.raises(FileExistsError):
        prepare_pilot(root)
    assert (path / "app.env").read_bytes() == original
    assert json.loads((path / "manifest.json").read_text())["production_acceptance"] is False


def test_certificates_have_exact_service_names_and_validate_to_private_pilot_ca(prepared):
    _, path = prepared
    ca = x509.load_pem_x509_certificate((path / "tls/ca.crt").read_bytes())
    for service, names in (("edge", set(PILOT_NAMES)), ("postgres", {"postgres"}), ("redis", {"redis"})):
        leaf = x509.load_pem_x509_certificate((path / f"tls/{service}.crt").read_bytes())
        assert (
            set(
                leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(
                    x509.DNSName
                )
            )
            == names
        )
        ca.public_key().verify(
            leaf.signature, leaf.tbs_certificate_bytes, padding.PKCS1v15(), leaf.signature_hash_algorithm
        )
        assert not leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        assert leaf.not_valid_after_utc < ca.not_valid_after_utc


def test_real_identity_bindings_and_no_placeholder_credentials_remain(prepared):
    _, path = prepared
    app = environment(path / "app.env")
    realm = json.loads((path / "keycloak/pulseiq-pilot-realm.json").read_text())
    assert realm["clients"][0]["secret"] == app["PILOT_OIDC_CLIENT_SECRET"]
    sql = (path / "postgres/init.sql").read_text()
    for user in realm["users"]:
        assert user["id"] in sql
        assert user["credentials"][0]["temporary"] is True
        assert "CONFIGURE_TOTP" in user["requiredActions"]
    assert "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS" in sql
    object_store = json.loads((path / "seaweedfs/s3.json").read_text())
    assert {identity["account"]["id"] for identity in object_store["identities"]} == {"123456789012"}
    assert len({identity["credentials"][0]["accessKey"] for identity in object_store["identities"]}) == 3


def test_pilot_loader_rejects_wrong_mode_missing_and_reused_keys(prepared):
    _, path = prepared
    app = environment(path / "app.env")
    with pytest.raises(ProductionConfigurationError):
        PilotSettings({**app, "PULSEIQ_ENVIRONMENT": "production"})
    with pytest.raises(ProductionConfigurationError):
        PilotSettings({**app, "PILOT_APP_DB_PASSWORD": ""}).host()
    with pytest.raises(ProductionConfigurationError):
        PilotSettings({**app, "PILOT_CSRF_KEY_B64": app["PILOT_SESSION_SIGNING_KEY_B64"]}).host()
