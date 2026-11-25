"""Local service selection cannot replace production configuration or disable TLS."""

import json
import subprocess
import sys
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from pulseiq import pilot_preflight, pilot_runtime
from pulseiq.pilot_config import PILOT_OBJECT_ORIGIN, PilotSettings
from test_pilot_setup import environment
from test_pilot_setup import prepared as prepared


def test_object_client_uses_fixed_pilot_endpoint_ca_and_explicit_separate_credentials(prepared, monkeypatch):
    _, directory = prepared
    settings = PilotSettings(environment(directory / "app.env"))
    calls = []

    class Session:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def client(self, service, **kwargs):
            calls.append(kwargs)
            return "client"

    monkeypatch.setattr(pilot_runtime, "PILOT_CA", str(directory / "tls/ca.crt"))
    monkeypatch.setattr(pilot_runtime.boto3, "Session", Session)
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://untrusted.example")
    assert pilot_runtime.object_client(settings) == "client"
    assert calls[1]["endpoint_url"] == PILOT_OBJECT_ORIGIN
    assert calls[1]["verify"] == str(directory / "tls/ca.crt")
    assert calls[1]["config"].ignore_configured_endpoint_urls
    assert calls[0]["aws_access_key_id"] == settings.secret("PILOT_S3_ACCESS_KEY")


@pytest.mark.parametrize("probe_ok", [True, False])
@pytest.mark.parametrize("warming", [True, False])
def test_storage_bootstrap_requires_real_contract_probe_and_never_puts_keys_in_arguments(
    prepared, monkeypatch, probe_ok, warming
):
    _, directory = prepared
    settings = PilotSettings(environment(directory / "bootstrap.env"))
    calls = []

    class Client:
        ready_checks = 0

        def list_buckets(self):
            self.ready_checks += 1
            if warming and self.ready_checks == 1:
                raise pilot_runtime.ClientError(
                    {"Error": {"Code": "502"}, "ResponseMetadata": {"HTTPStatusCode": 502}}, "ListBuckets"
                )
            return {}

        def create_bucket(self, **kwargs):
            calls.append(kwargs)

        def put_bucket_cors(self, **kwargs):
            calls.append(kwargs)

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(pilot_runtime, "object_client", lambda _: Client())
    monkeypatch.setattr(pilot_runtime.time, "sleep", lambda _: None)
    monkeypatch.setattr(Path, "is_file", lambda _: True)

    def run(arguments, **kwargs):
        assert settings.secret("PILOT_S3_SECRET_KEY") not in " ".join(arguments)
        assert kwargs["env"]["AWS_SECRET_ACCESS_KEY"] == settings.secret("PILOT_S3_SECRET_KEY")
        assert "--ca-file" in arguments and kwargs["timeout"] == 120
        return SimpleNamespace(
            returncode=0 if probe_ok else 1,
            stdout=json.dumps(
                {
                    "storage_contract": "passed",
                    "production_acceptance": False,
                    "owner_header_enforced": False,
                }
            ).encode(),
        )

    monkeypatch.setattr(pilot_runtime.subprocess, "run", run)
    if probe_ok:
        assert pilot_runtime.bootstrap_storage(settings)["production_acceptance"] is False
    else:
        with pytest.raises(RuntimeError, match="required upload contract"):
            pilot_runtime.bootstrap_storage(settings)
    assert calls[-1] == "closed" and len(calls) == 5


def test_preflight_missing_runtime_does_not_start_or_install_anything(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot_preflight.shutil, "which", lambda _: None)
    monkeypatch.setattr(pilot_preflight.socket, "getaddrinfo", lambda *a, **kw: [])
    result = pilot_preflight.check_pilot(tmp_path)
    assert result["ready"] is False and result["runtime"] is None and result["production_acceptance"] is False
    assert len(result["blockers"]) == 4


def test_preflight_accepts_only_local_runtime_loopback_names_and_trusted_ca(prepared, monkeypatch):
    root, directory = prepared
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    ca = x509.load_pem_x509_certificate((directory / "tls/ca.crt").read_bytes())
    der = ca.public_bytes(serialization.Encoding.DER)
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(pilot_preflight.shutil, "which", lambda name: "docker" if name == "docker" else None)

    def run(command):
        output = b'"unix:///var/run/docker.sock"' if "context" in command else b"linux" if "info" in command else b"v2"
        return subprocess.CompletedProcess(command, 0, output)

    monkeypatch.setattr(pilot_preflight, "_run", run)
    monkeypatch.setattr(pilot_preflight.socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("127.0.0.1", 443))])
    monkeypatch.setattr(
        pilot_preflight.ssl, "create_default_context", lambda: SimpleNamespace(get_ca_certs=lambda **kw: [der])
    )
    result = pilot_preflight.check_pilot(root)
    assert result["ready"] is True and result["runtime"] == "docker"
    monkeypatch.setenv("DOCKER_HOST", "ssh://remote.example")
    assert pilot_preflight.check_pilot(root)["ready"] is False


@pytest.mark.parametrize("endpoint", ["ssh://server.example", "tcp://192.0.2.1:2375"])
def test_remote_docker_context_is_rejected(monkeypatch, endpoint):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(
        pilot_preflight, "_run", lambda command: subprocess.CompletedProcess(command, 0, json.dumps(endpoint).encode())
    )
    assert pilot_preflight._local_engine("docker", "docker") is False


def test_check_config_has_no_network_side_effect_and_errors_do_not_echo_secrets(prepared, monkeypatch, capsys):
    _, directory = prepared
    settings = environment(directory / "app.env")
    monkeypatch.setattr(pilot_runtime.os, "environ", settings)
    assert pilot_runtime.main(["check-config"]) == 0
    assert "production acceptance are not verified" in capsys.readouterr().out
    settings["PILOT_APP_DB_PASSWORD"] = "private-invalid-value"
    assert pilot_runtime.main(["check-config"]) == 1
    error = capsys.readouterr().err
    assert "PILOT_APP_DB_PASSWORD" in error and "private-invalid-value" not in error


def test_pilot_application_construction_does_not_open_resources(prepared, monkeypatch):
    _, directory = prepared
    opened = []
    monkeypatch.setattr(pilot_runtime, "object_client", lambda settings: opened.append(True))
    app = pilot_runtime.create_pilot_application(environment(directory / "app.env"))
    assert app is not None and opened == []


def test_worker_uses_its_own_settings_without_browser_credentials(prepared, monkeypatch):
    _, directory = prepared
    monkeypatch.setattr(pilot_runtime.os, "environ", environment(directory / "worker.env"))
    calls = []

    @contextmanager
    def opened(config, **kwargs):
        assert "pulseiq_worker:" in config.database_url
        yield SimpleNamespace(pool=None, runner=SimpleNamespace(run=lambda job: calls.append(job)))

    monkeypatch.setattr(pilot_runtime, "open_saved_worker", opened)
    monkeypatch.setattr(pilot_runtime, "candidate_jobs", lambda *args, **kwargs: ("job",))
    assert pilot_runtime.main(["worker"]) == 0 and calls == ["job"]


def test_serve_outside_a_container_binds_only_loopback(prepared, monkeypatch):
    _, directory = prepared
    monkeypatch.setattr(pilot_runtime.os, "environ", environment(directory / "app.env"))
    calls = []
    monkeypatch.setattr(pilot_runtime, "create_pilot_application", lambda env: "application")
    monkeypatch.setattr(pilot_runtime, "Path", lambda path: SimpleNamespace(exists=lambda: False))
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(run=lambda app, **kwargs: calls.append(kwargs)))
    assert pilot_runtime.main(["serve"]) == 0
    assert calls[0]["host"] == "127.0.0.1" and calls[0]["access_log"] is False
    assert calls[0]["proxy_headers"] is False


def test_missing_ca_prevents_object_client_creation(prepared, monkeypatch):
    _, directory = prepared
    monkeypatch.setattr(pilot_runtime, "PILOT_CA", str(directory / "missing.crt"))
    with pytest.raises(RuntimeError, match="certificate is unavailable"):
        pilot_runtime.object_client(PilotSettings(environment(directory / "app.env")))


def test_preflight_rejects_expired_certificates_even_when_ca_was_trusted(prepared, monkeypatch):
    root, directory = prepared
    from cryptography import x509

    certificate = x509.load_pem_x509_certificate((directory / "tls/edge.crt").read_bytes())
    monkeypatch.setattr(
        pilot_preflight, "datetime", SimpleNamespace(now=lambda tz: certificate.not_valid_after_utc + timedelta(days=1))
    )
    monkeypatch.setattr(pilot_preflight.shutil, "which", lambda _: None)
    monkeypatch.setattr(pilot_preflight.socket, "getaddrinfo", lambda *a, **kw: [])
    result = pilot_preflight.check_pilot(root)
    assert result["certificates_valid"] is False and result["ready"] is False
    assert any("expired" in reason for reason in result["blockers"])
