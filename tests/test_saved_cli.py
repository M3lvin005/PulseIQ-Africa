"""The optional host CLI validates before networking and suppresses access logs."""

import sys
from types import SimpleNamespace

import pytest

from pulseiq import saved_cli
from test_saved_host_config import environment


def test_missing_configuration_fails_without_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(saved_cli.os, "environ", {})
    assert saved_cli.main(["check-config"]) == 1
    assert "PULSEIQ_" in capsys.readouterr().err


def test_configuration_check_does_not_start_services(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(saved_cli.os, "environ", environment())
    assert saved_cli.main(["check-config"]) == 0
    assert "not verified" in capsys.readouterr().out


def test_serve_requires_lifecycle_and_does_not_trust_proxy_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []
    sentinel = object()
    monkeypatch.setattr(saved_cli.os, "environ", environment())
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(run=lambda app, **kwargs: calls.append(kwargs)))
    monkeypatch.setitem(
        sys.modules, "pulseiq.saved_host", SimpleNamespace(create_saved_application=lambda config: sentinel)
    )
    assert saved_cli.main(["serve", "--port", "8503"]) == 0
    assert calls == [
        {
            "host": "127.0.0.1",
            "port": 8503,
            "lifespan": "on",
            "access_log": False,
            "proxy_headers": False,
            "server_header": False,
            "limit_concurrency": 64,
            "timeout_keep_alive": 5,
        }
    ]


def test_invalid_port_cannot_start_services() -> None:
    with pytest.raises(SystemExit):
        saved_cli.main(["serve", "--port", "1"])
