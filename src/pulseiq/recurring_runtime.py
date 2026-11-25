"""Operator-only one-shot recurring refresh; run under a four-minute supervisor.

The registry is a protected JSON file with a list of SourceDefinition objects.
Secrets are referenced from environment settings and are never printed.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from psycopg import Connection, Error
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from .postgres import DatabaseScope
from .recurring import ConnectionError, SourceDefinition, SourceSnapshot
from .recurring_adapters import fetch_source
from .recurring_postgres import PostgresRecurringRepository


class S3QuarantineWriter:
    def __init__(self, client: Any, bucket: str, owner: str) -> None:
        if not bucket or len(owner) != 12 or not owner.isdigit():
            raise ConnectionError("source_storage_config_invalid")
        self.client, self.bucket, self.owner = client, bucket, owner

    def write(self, key: str, snapshot: SourceSnapshot) -> None:
        checksum = base64.b64encode(bytes.fromhex(snapshot.checksum)).decode()
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=snapshot.csv_bytes,
                ContentType="text/csv",
                ChecksumSHA256=checksum,
                ServerSideEncryption="AES256",
                IfNoneMatch="*",
                ExpectedBucketOwner=self.owner,
            )
            metadata = self.client.head_object(
                Bucket=self.bucket, Key=key, ChecksumMode="ENABLED", ExpectedBucketOwner=self.owner
            )
            if (metadata.get("ContentLength"), metadata.get("ContentType"), metadata.get("ChecksumSHA256")) != (
                len(snapshot.csv_bytes),
                "text/csv",
                checksum,
            ):
                raise ConnectionError("source_storage_metadata_mismatch")
        except (BotoCoreError, ClientError) as exc:
            raise ConnectionError("source_storage_unavailable", retryable=True) from exc


def refresh_once(
    repository: PostgresRecurringRepository,
    definition: SourceDefinition,
    storage: S3QuarantineWriter,
    secrets: Mapping[str, str],
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    claim = repository.claim(definition, clock())
    if claim is None:
        return "not_due"
    try:
        return repository.complete(claim, fetch_source(definition, secrets), storage, clock())
    except ConnectionError as exc:
        repository.fail(claim, exc, clock())
        return "failed"


def load_registry(path: Path) -> tuple[SourceDefinition, ...]:
    if path.stat().st_size > 128 * 1024:
        raise ConnectionError("source_registry_invalid")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not 1 <= len(payload) <= 100:
        raise ConnectionError("source_registry_invalid")
    definitions = tuple(SourceDefinition(**{**value, "key_columns": tuple(value["key_columns"])}) for value in payload)
    if len({value.connection_id for value in definitions}) != len(definitions):
        raise ConnectionError("source_registry_invalid")
    return definitions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh explicitly configured read-only recurring sources.")
    parser.add_argument("command", choices=("register", "refresh", "status", "retry", "pause", "resume"))
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--connection")
    arguments = parser.parse_args(argv)
    try:
        definitions = load_registry(arguments.registry)
        if arguments.connection:
            definitions = tuple(value for value in definitions if value.connection_id == arguments.connection)
            if not definitions:
                raise ConnectionError("connection_not_found")
        # Connection settings must be a secure app-role DSN; the role itself is
        # checked before scoped work. These settings are never command arguments.
        dsn = os.environ["PULSEIQ_RECURRING_DATABASE_DSN"]
        settings = conninfo_to_dict(dsn)
        if settings.get("sslmode") != "verify-full" or not settings.get("sslrootcert"):
            raise ConnectionError("source_runtime_tls_required")
        with ConnectionPool[Connection[TupleRow]](dsn, min_size=1, max_size=2, timeout=10) as pool:
            with pool.connection() as connection:
                role = connection.execute(
                    "SELECT current_user,session_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user"
                ).fetchone()
                if role != ("pulseiq_app", "pulseiq_app", False, False):
                    raise ConnectionError("source_runtime_role_invalid")
            storage: S3QuarantineWriter | None = None
            if arguments.command == "refresh":
                endpoint = os.environ.get("PULSEIQ_RECURRING_S3_ENDPOINT")
                if endpoint and not endpoint.startswith("https://"):
                    raise ConnectionError("source_storage_config_invalid")
                client = boto3.client(
                    "s3",
                    endpoint_url=endpoint,
                    region_name=os.environ["PULSEIQ_RECURRING_S3_REGION"],
                    aws_access_key_id=os.environ["PULSEIQ_SOURCE_S3_ACCESS_KEY"],
                    aws_secret_access_key=os.environ["PULSEIQ_SOURCE_S3_SECRET_KEY"],
                    verify=os.environ.get("PULSEIQ_RECURRING_S3_CA_FILE") or True,
                    config=Config(
                        connect_timeout=5,
                        read_timeout=10,
                        retries={"total_max_attempts": 2},
                        proxies={},
                        ignore_configured_endpoint_urls=True,
                    ),
                )
                storage = S3QuarantineWriter(
                    client, os.environ["PULSEIQ_RECURRING_S3_BUCKET"], os.environ["PULSEIQ_RECURRING_S3_OWNER"]
                )
            statuses: list[dict[str, Any]] = []
            for definition in definitions:
                repository = PostgresRecurringRepository(
                    pool, DatabaseScope(definition.actor_id, definition.organization_id, definition.workspace_id)
                )
                now = datetime.now(UTC)
                if arguments.command == "register":
                    repository.register(definition, now)
                    result: Any = "registered"
                elif arguments.command == "refresh":
                    assert storage is not None
                    result = refresh_once(repository, definition, storage, os.environ)
                elif arguments.command == "status":
                    result = repository.status(now)
                else:
                    repository.control(definition.connection_id, arguments.command, now)
                    result = "updated"
                statuses.append({"connection_id": definition.connection_id, "result": result})
            print(json.dumps(statuses, default=lambda value: value.isoformat()))
        return 0
    except (ConnectionError, KeyError, ValueError, OSError, TypeError, Error):
        print(json.dumps({"error": "recurring_source_command_failed", "credentials_logged": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
