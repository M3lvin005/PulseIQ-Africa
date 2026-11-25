"""Static deployment boundaries, independent of a Docker/WSL installation."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "deploy/pilot"


def compose() -> dict:
    # JSON is a strict YAML subset accepted by Compose; no extra parser needed.
    return json.loads((PILOT / "compose.yaml").read_text(encoding="utf-8"))


def test_only_tls_edge_is_published_and_backend_is_isolated() -> None:
    config = compose()
    published = {name: service["ports"] for name, service in config["services"].items() if service.get("ports")}
    assert published == {"edge": ["127.0.0.1:443:443"]}
    assert config["networks"]["private"]["internal"] is True
    for name, service in config["services"].items():
        assert not service.get("privileged") and not service.get("network_mode")
        assert all("docker.sock" not in volume for volume in service.get("volumes", []))
        assert service["restart"] == "no"
        if name != "clamav":
            assert "private" in service["networks"]
    assert config["services"]["clamav"]["networks"] == ["updates"]


def test_external_images_are_digest_pinned_and_secrets_are_not_baked_into_app() -> None:
    config = compose()
    for service in config["services"].values():
        image = service["image"]
        assert image == "pulseiq-pilot-app:local" or re.search(r"@sha256:[0-9a-f]{64}$", image)
    dockerfile = (PILOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--require-hashes" in dockerfile and "USER 10001:10001" in dockerfile
    assert "COPY . " not in dockerfile and ".pulseiq-pilot" not in dockerfile
    assert (
        "COPY deploy/pilot/storage-contract-probe.py /opt/pulseiq/deploy/pilot/storage-contract-probe.py" in dockerfile
    )
    for name in ("app", "worker", "storage-bootstrap"):
        service = config["services"][name]
        assert service["env_file"] == [
            f"../../.pulseiq-pilot/{'bootstrap' if name == 'storage-bootstrap' else name}.env"
        ]
        assert all(".key" not in volume for volume in service["volumes"])
    assert "ca.key" not in json.dumps(config)


def test_processing_has_real_scanner_and_enforced_per_process_deadline() -> None:
    config = compose()
    worker = config["services"]["worker"]
    assert worker["depends_on"]["clamav"]["condition"] == "service_healthy"
    command = worker["command"][0]
    assert "timeout --signal=TERM --kill-after=5s 240s" in command
    assert "python -m pulseiq.pilot_runtime worker" in command
    assert 'exit "$$result"' in command and "sleep 2" in command
    clamd = (PILOT / "clamd.conf").read_text(encoding="utf-8")
    assert "StreamMaxLength 10M" in clamd and "TCPSocket" not in clamd
    assert config["services"]["clamav"]["healthcheck"]["test"][2:4] == [
        "--config-file=/etc/clamav/clamd.conf",
        "--ping",
    ]
    assert set(config["volumes"]) >= {"postgres-data", "redis-data", "objects-data", "clamav-signatures"}


def test_tls_and_host_routing_remain_explicit_without_access_logging() -> None:
    config = compose()
    edge = (PILOT / "Caddyfile").read_text(encoding="utf-8")
    assert "output discard" in edge and "tls /run/pulseiq/tls/edge.crt /run/pulseiq/tls/edge.key" in edge
    assert "header_up Host {http.request.host}" in edge
    assert (
        "https://identity.pulseiq.localhost" in edge and "https://pulseiq-quarantine.objects.pulseiq.localhost" in edge
    )
    identity = config["services"]["identity"]
    assert identity["environment"]["KC_HOSTNAME"] == "https://identity.pulseiq.localhost"
    assert identity["environment"]["JAVA_OPTS_KC_HEAP"] == "-Xms128m -Xmx512m"
    assert identity["mem_limit"] == "1g"
    assert "--import-realm" in identity["command"]
    assert "sslmode=verify-full" in identity["environment"]["KC_DB_URL"]
    assert "hostnossl all all 0.0.0.0/0 reject" in (PILOT / "pg_hba.conf").read_text()
    valkey = (PILOT / "redis.conf").read_text()
    assert "port 0" in valkey and "tls-port 6379" in valkey and "maxmemory-policy noeviction" in valkey


def test_compose_interpolation_keeps_shell_quotes_and_http_line_endings() -> None:
    config = compose()
    health = config["services"]["identity"]["healthcheck"]["test"][-1]
    assert r"HTTP/1.0\r\n\r\n" in health
    assert r"HTTP/1.0\\r\\n" not in health
    assert 'test "$$status" = 200' in health
    assert r"\"$$status\"" not in health
    worker = config["services"]["worker"]["command"][0]
    assert '[ "$$result" -ne 0 ]' in worker
    assert r"\"$$result\"" not in worker
