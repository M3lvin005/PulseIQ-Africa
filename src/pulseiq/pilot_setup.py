"""Prepare private, restart-stable local-pilot files without starting services."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from psycopg import sql

from .pilot_config import _KEY_NAMES, PILOT_ISSUER, PILOT_OWNER

PILOT_NAMES = (
    "pulseiq.localhost",
    "identity.pulseiq.localhost",
    "objects.pulseiq.localhost",
    "pulseiq-quarantine.objects.pulseiq.localhost",
    "pulseiq-originals.objects.pulseiq.localhost",
    "pulseiq-normalized.objects.pulseiq.localhost",
)


def _protect_directory(path: Path) -> None:
    if os.name != "nt":
        path.chmod(0o700)
        return
    identity = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, check=True, timeout=10)
    sid = re.search(rb"S-1-5-(?:[0-9]+-)*[0-9]+", identity.stdout)
    if sid is None:
        raise RuntimeError("Could not establish private pilot directory permissions.")
    result = subprocess.run(
        [
            "icacls",
            str(path),
            "/inheritance:r",
            "/grant:r",
            "*" + sid.group().decode() + ":(OI)(CI)F",
            "*S-1-5-18:(OI)(CI)F",
        ],
        capture_output=True,
        timeout=10,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("Could not protect the private pilot directory.")


def _write(path: Path, content: str | bytes, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        output.write(content.encode("utf-8") if isinstance(content, str) else content)
    if os.name != "nt":
        path.chmod(mode)


def _env(values: dict[str, str]) -> str:
    return "".join(f"{name}={value}\n" for name, value in sorted(values.items()))


def _certificates(directory: Path) -> None:
    now = datetime.now(UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PulseIQ isolated local pilot CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(issuer)
        .issuer_name(issuer)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    _write(directory / "ca.crt", ca.public_bytes(serialization.Encoding.PEM), mode=0o644)
    _write(
        directory / "ca.key",
        ca_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
    )
    for name, hosts in (("edge", PILOT_NAMES), ("postgres", ("postgres",)), ("redis", ("redis",))):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])]))
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=90))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host) for host in hosts]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256())
        )
        _write(directory / f"{name}.crt", certificate.public_bytes(serialization.Encoding.PEM), mode=0o644)
        _write(
            directory / f"{name}.key",
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ),
        )


def prepare_pilot(root: Path) -> Path:
    root = root.resolve()
    template = root / "deploy/pilot/keycloak-realm.template.json"
    migrations = sorted((root / "db/migrations").glob("*.sql"))
    if not template.is_file() or len(migrations) < 15 or not (root / "pyproject.toml").is_file():
        raise ValueError("Select the PulseIQ repository with its reviewed migrations and pilot template.")
    directory = root / ".pulseiq-pilot"
    # Never silently rotate secrets while persistent identity/database volumes
    # still reference the original credentials. Partial preparations also stop.
    directory.mkdir(mode=0o700, exist_ok=False)
    _protect_directory(directory)

    def password() -> str:
        return secrets.token_urlsafe(36)

    app_password, auth_password, worker_password, identity_password = (password() for _ in range(4))
    redis_password, client_secret, steward_password, analyst_password = (password() for _ in range(4))
    common = {"PULSEIQ_ENVIRONMENT": "local-pilot"}
    object_keys = [{"key": secrets.token_urlsafe(24), "secret": password()} for _ in range(3)]
    app = {
        **common,
        "PILOT_APP_DB_PASSWORD": app_password,
        "PILOT_AUTH_DB_PASSWORD": auth_password,
        "PILOT_REDIS_PASSWORD": redis_password,
        "PILOT_OIDC_CLIENT_SECRET": client_secret,
        "PILOT_S3_ACCESS_KEY": object_keys[0]["key"],
        "PILOT_S3_SECRET_KEY": object_keys[0]["secret"],
    }
    for key in _KEY_NAMES:
        app["PILOT_" + key + "_B64"] = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    _write(directory / "app.env", _env(app))
    _write(
        directory / "worker.env",
        _env(
            {
                **common,
                "PILOT_WORKER_DB_PASSWORD": worker_password,
                "PILOT_S3_ACCESS_KEY": object_keys[1]["key"],
                "PILOT_S3_SECRET_KEY": object_keys[1]["secret"],
            }
        ),
    )
    _write(
        directory / "bootstrap.env",
        _env({**common, "PILOT_S3_ACCESS_KEY": object_keys[2]["key"], "PILOT_S3_SECRET_KEY": object_keys[2]["secret"]}),
    )
    _write(
        directory / "postgres.env",
        _env(
            {
                "POSTGRES_USER": "postgres",
                "POSTGRES_DB": "pulseiq_pilot",
                "POSTGRES_PASSWORD": password(),
                "POSTGRES_INITDB_ARGS": "--auth-host=scram-sha-256",
            }
        ),
    )
    _write(
        directory / "keycloak.env",
        _env(
            {
                "KC_DB_PASSWORD": identity_password,
                "KC_BOOTSTRAP_ADMIN_USERNAME": "pilot-admin",
                "KC_BOOTSTRAP_ADMIN_PASSWORD": password(),
            }
        ),
    )
    _write(
        directory / "redis-acl.conf",
        f"user default off\nuser pulseiq on >{redis_password} ~* &* +@all\nuser pulseiq-health on nopass +ping\n",
    )
    realm = json.loads(template.read_text(encoding="utf-8"))
    substitutions = {
        "__STEWARD_PASSWORD__": steward_password,
        "__ANALYST_PASSWORD__": analyst_password,
        "__OIDC_CLIENT_SECRET__": client_secret,
    }
    text = json.dumps(realm, ensure_ascii=False)
    if set(re.findall(r"__[A-Z][A-Z_]+__", text)) != set(substitutions):
        raise ValueError("Identity template fields do not match the reviewed pilot contract.")
    for placeholder, value in substitutions.items():
        text = text.replace(placeholder, value)
    _write(directory / "keycloak/pulseiq-pilot-realm.json", text, mode=0o644)
    _write(
        directory / "credentials.json",
        json.dumps(
            {
                "local_pilot_only": True,
                "users": [
                    {"username": "pilot-steward", "initial_password": steward_password},
                    {"username": "pilot-analyst", "initial_password": analyst_password},
                ],
            },
            indent=2,
        ),
    )
    _write(
        directory / "seaweedfs/s3.json",
        json.dumps(
            {
                "accounts": [{"id": PILOT_OWNER, "displayName": "PulseIQ isolated pilot"}],
                "identities": [
                    {
                        "name": "pulseiq-web",
                        "account": {"id": PILOT_OWNER},
                        "credentials": [{"accessKey": object_keys[0]["key"], "secretKey": object_keys[0]["secret"]}],
                        "actions": ["Read:pulseiq-quarantine", "Write:pulseiq-quarantine", "Read:pulseiq-normalized"],
                    },
                    {
                        "name": "pulseiq-worker",
                        "account": {"id": PILOT_OWNER},
                        "credentials": [{"accessKey": object_keys[1]["key"], "secretKey": object_keys[1]["secret"]}],
                        "actions": [
                            "Read:pulseiq-quarantine",
                            "Read:pulseiq-originals",
                            "Write:pulseiq-originals",
                            "Read:pulseiq-normalized",
                            "Write:pulseiq-normalized",
                        ],
                    },
                    {
                        "name": "pulseiq-bootstrap",
                        "account": {"id": PILOT_OWNER},
                        "credentials": [{"accessKey": object_keys[2]["key"], "secretKey": object_keys[2]["secret"]}],
                        "actions": ["Admin", "Read", "Write", "List", "Tagging"],
                    },
                ],
            },
            indent=2,
        ),
    )
    roles = (
        ("pulseiq_app", app_password),
        ("pulseiq_auth", auth_password),
        ("pulseiq_worker", worker_password),
        ("pulseiq_identity", identity_password),
    )
    initialization = "\n".join(
        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;")
        .format(sql.Identifier(role), sql.Literal(secret))
        .as_string()
        for role, secret in roles
    )
    initialization += "\nCREATE DATABASE pulseiq_identity OWNER pulseiq_identity;\n"
    initialization += "\n".join(path.read_text(encoding="utf-8") for path in migrations)
    org, workspace = str(UUID(int=2001)), str(UUID(int=2002))
    initialization += (
        sql.SQL("\nINSERT INTO pulseiq.organizations(organization_id,display_name) VALUES({},'Local pilot');\n")
        .format(sql.Literal(org))
        .as_string()
    )
    initialization += (
        sql.SQL(
            "INSERT INTO pulseiq.workspaces(workspace_id,organization_id,display_name) "
            "VALUES({}, {},'Local pilot - synthetic data only');\n"
        )
        .format(sql.Literal(workspace), sql.Literal(org))
        .as_string()
    )
    for index, role, label in ((1001, "data_steward", "Pilot steward"), (1002, "analyst", "Pilot analyst")):
        actor, membership = str(UUID(int=index)), str(UUID(int=index + 2000))
        initialization += (
            sql.SQL("INSERT INTO pulseiq.actors(actor_id) VALUES({});\n").format(sql.Literal(actor)).as_string()
        )
        initialization += (
            sql.SQL(
                "INSERT INTO pulseiq.memberships(membership_id,actor_id,organization_id,workspace_id,role,status,"
                "activated_at,case_label) VALUES({}, {}, {}, {}, {},'active',clock_timestamp(),{});\n"
            )
            .format(*(sql.Literal(value) for value in (membership, actor, org, workspace, role, label)))
            .as_string()
        )
        initialization += (
            sql.SQL("INSERT INTO pulseiq.oidc_identity_bindings(issuer,subject,actor_id) VALUES({}, {}, {});\n")
            .format(sql.Literal(PILOT_ISSUER), sql.Literal(actor), sql.Literal(actor))
            .as_string()
        )
    _write(directory / "postgres/init.sql", initialization)
    _certificates(directory / "tls")
    _write(directory / "hosts.txt", "127.0.0.1 " + " ".join(PILOT_NAMES) + "\n")
    _write(
        directory / "manifest.json",
        json.dumps(
            {
                "mode": "local-pilot",
                "state": "prepared-not-started",
                "production_acceptance": False,
                "created_at": datetime.now(UTC).isoformat(),
                "migrations": [path.name for path in migrations],
            },
            indent=2,
        ),
    )
    return directory


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare private local pilot files; no service launch or OS changes")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    options = parser.parse_args()
    try:
        path = prepare_pilot(options.root)
    except FileExistsError:
        print(
            "Pilot files already exist. They were preserved; no secrets or retained data were rotated.", file=sys.stderr
        )
        return 1
    except Exception:
        print(
            "Pilot preparation could not complete safely. Existing files were preserved; inspect private setup.",
            file=sys.stderr,
        )
        return 1
    print(
        f"Prepared private local pilot files in {path}. No services started and no production acceptance was granted."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
