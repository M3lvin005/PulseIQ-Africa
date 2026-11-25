"""Read-only local-pilot preflight; never installs features, trusts CAs or starts services."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import ssl
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from .pilot_setup import PILOT_NAMES


def _run(command: list[str]) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return subprocess.run(command, capture_output=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _local_engine(executable: str, kind: str) -> bool:
    if kind == "docker":
        override = os.environ.get("DOCKER_HOST", "")
        if override and not override.startswith(("unix:///", "npipe://")):
            return False
        result = _run([executable, "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"])
        if result is None or result.returncode:
            return False
        try:
            endpoint = json.loads(result.stdout)
            return isinstance(endpoint, str) and endpoint.startswith(("unix:///", "npipe://"))
        except (ValueError, UnicodeError):
            return False
    if os.environ.get("CONTAINER_HOST") or os.environ.get("CONTAINER_CONNECTION"):
        return False
    result = _run([executable, "system", "connection", "list", "--format", "json"])
    if result is None or result.returncode:
        return False
    try:
        connections = json.loads(result.stdout)
        if not isinstance(connections, list):
            return False
        for item in connections:
            if isinstance(item, dict) and item.get("Default") is True:
                endpoint = str(item.get("URI", ""))
                return endpoint.startswith("unix:///") or (
                    urlsplit(endpoint).scheme == "ssh"
                    and urlsplit(endpoint).hostname in {"127.0.0.1", "::1", "localhost"}
                )
    except (ValueError, UnicodeError):
        pass
    return False


def check_pilot(root: Path) -> dict[str, object]:
    root = root.resolve()
    blockers: list[str] = []
    runtime: str | None = None
    for name in ("docker", "podman"):
        executable = shutil.which(name)
        if executable and _local_engine(executable, name):
            info = _run([executable, "info", "--format", "{{.Host.OS}}" if name == "podman" else "{{.OSType}}"])
            compose = _run([executable, "compose", "version"])
            if (
                info
                and info.returncode == 0
                and info.stdout.strip() == b"linux"
                and compose
                and compose.returncode == 0
            ):
                runtime = name
                break
    if runtime is None:
        blockers.append(
            "A local Linux container engine and Compose provider are required; remote engines are not used."
        )
    directory = root / ".pulseiq-pilot"
    manifest = directory / "manifest.json"
    prepared = False
    try:
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
        prepared = metadata.get("mode") == "local-pilot" and metadata.get("state") == "prepared-not-started"
    except (OSError, ValueError, AttributeError):
        pass
    if not prepared:
        blockers.append("Prepare the private pilot bundle before starting services.")
    unresolved = []
    for name in PILOT_NAMES:
        try:
            addresses = {item[4][0] for item in socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM)}
            if not addresses or not addresses <= {"127.0.0.1", "::1"}:
                unresolved.append(name)
        except OSError:
            unresolved.append(name)
    if unresolved:
        blockers.append(
            "The pilot hostnames must resolve only to this machine; use the reviewed private hosts.txt entry."
        )
    trusted = False
    certificates_valid = False
    certificate_fingerprint: str | None = None
    try:
        certificate = x509.load_pem_x509_certificate((directory / "tls/ca.crt").read_bytes())
        now = datetime.now(UTC)
        certificates = [certificate] + [
            x509.load_pem_x509_certificate((directory / f"tls/{name}.crt").read_bytes())
            for name in ("edge", "postgres", "redis")
        ]
        certificates_valid = all(item.not_valid_before_utc <= now < item.not_valid_after_utc for item in certificates)
        der = certificate.public_bytes(serialization.Encoding.DER)
        certificate_fingerprint = hashlib.sha256(der).hexdigest()
        trusted = der in ssl.create_default_context().get_ca_certs(binary_form=True)
    except (OSError, ValueError, ssl.SSLError):
        pass
    if not trusted:
        blockers.append("The generated local CA needs explicit browser/Python trust; TLS verification stays enabled.")
    if prepared and not certificates_valid:
        blockers.append(
            "Pilot TLS certificates are missing or expired; review renewal without rotating retained credentials."
        )
    return {
        "mode": "local-pilot",
        "ready": not blockers,
        "runtime": runtime,
        "prepared": prepared,
        "unresolved_hostnames": unresolved,
        "ca_trusted": trusted,
        "certificates_valid": certificates_valid,
        "ca_sha256": certificate_fingerprint,
        "production_acceptance": False,
        "blockers": blockers,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    result = check_pilot(args.root)
    print(json.dumps(result, indent=2))
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
