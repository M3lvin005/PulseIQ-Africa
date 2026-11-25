"""Operator CLI remains scoped, TLS-only and silent about credentials."""

import json
from contextlib import contextmanager
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from pulseiq.recurring import ConnectionError, snapshot
from pulseiq.recurring_runtime import S3QuarantineWriter, main
from test_recurring import definition


def fake_runtime(monkeypatch, tmp_path, *, role=("pulseiq_app", "pulseiq_app", False, False)):
    registry = tmp_path / "sources.json"
    registry.write_text(json.dumps([asdict(definition())]), encoding="utf-8")
    events = []

    class Pool:
        def __class_getitem__(cls, value):
            return cls

        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        @contextmanager
        def connection(self):
            yield SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchone=lambda: role))

    class Repository:
        def __init__(self, pool, scope):
            events.append(("scope", scope))

        def register(self, *args):
            events.append(("register",))

        def status(self, *args):
            return {"sources": [], "history": []}

        def control(self, *args):
            events.append(("control", args[1]))

    monkeypatch.setattr("pulseiq.recurring_runtime.ConnectionPool", Pool)
    monkeypatch.setattr("pulseiq.recurring_runtime.PostgresRecurringRepository", Repository)
    monkeypatch.setattr("pulseiq.recurring_runtime.boto3.client", lambda *args, **kwargs: SimpleNamespace())
    monkeypatch.setattr("pulseiq.recurring_runtime.refresh_once", lambda *args: "import_queued")
    environment = {
        "PULSEIQ_RECURRING_DATABASE_DSN": (
            "host=db.example.com user=pulseiq_app dbname=app sslmode=verify-full sslrootcert=/ca.crt"
        ),
        "PULSEIQ_RECURRING_S3_REGION": "eu-west-1",
        "PULSEIQ_SOURCE_S3_ACCESS_KEY": "private-access-key",
        "PULSEIQ_SOURCE_S3_SECRET_KEY": "private-secret-key",
        "PULSEIQ_RECURRING_S3_BUCKET": "quarantine",
        "PULSEIQ_RECURRING_S3_OWNER": "123456789012",
    }
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    return registry, events


@pytest.mark.parametrize("command", ["register", "status", "refresh", "retry", "pause", "resume"])
def test_cli_commands_bind_explicit_scope_and_never_echo_credentials(monkeypatch, tmp_path, capsys, command):
    registry, events = fake_runtime(monkeypatch, tmp_path)
    assert main([command, "--registry", str(registry)]) == 0
    output = capsys.readouterr().out
    assert "private-access-key" not in output and "private-secret-key" not in output
    assert events[0][1].actor_id == definition().actor_id
    assert events[0][1].workspace_id == definition().workspace_id


@pytest.mark.parametrize(
    "setting,value",
    [
        ("PULSEIQ_RECURRING_DATABASE_DSN", "host=localhost dbname=app sslmode=disable"),
        ("PULSEIQ_RECURRING_S3_ENDPOINT", "http://unsafe.example"),
        ("PULSEIQ_RECURRING_S3_OWNER", "invalid"),
    ],
)
def test_cli_refuses_insecure_configuration(monkeypatch, tmp_path, capsys, setting, value):
    registry, _ = fake_runtime(monkeypatch, tmp_path)
    monkeypatch.setenv(setting, value)
    assert main(["refresh", "--registry", str(registry)]) == 1
    assert "credentials_logged" in capsys.readouterr().out


def test_cli_refuses_admin_database_role_and_unknown_connection(monkeypatch, tmp_path):
    registry, _ = fake_runtime(monkeypatch, tmp_path, role=("postgres", "postgres", True, True))
    assert main(["register", "--registry", str(registry)]) == 1
    assert main(["status", "--registry", str(registry), "--connection", "missing"]) == 1


def test_storage_metadata_mismatch_and_configuration_are_safe():
    with pytest.raises(ConnectionError):
        S3QuarantineWriter(None, "", "123456789012")
    data = snapshot(["id"], [["a"]], ("id",))
    client = SimpleNamespace(put_object=lambda **kwargs: None, head_object=lambda **kwargs: {"ContentLength": 0})
    with pytest.raises(ConnectionError) as caught:
        S3QuarantineWriter(client, "quarantine", "123456789012").write("quarantine/a", data)
    assert caught.value.code == "source_storage_metadata_mismatch"
