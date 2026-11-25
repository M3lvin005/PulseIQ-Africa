"""Opt-in container pilot; fixed private endpoints and verified local TLS."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from .pilot_config import PILOT_BUCKETS, PILOT_CA, PILOT_OBJECT_ORIGIN, PILOT_ORIGIN, PILOT_UPLOAD_ORIGIN, PilotSettings
from .production_config import ProductionConfigurationError
from .saved_host import SavedHost, SavedHostResources, compose_saved_portal, open_saved_host_resources
from .saved_worker import candidate_jobs, open_saved_worker


def object_client(settings: PilotSettings) -> Any:
    if not Path(PILOT_CA).is_file():
        raise RuntimeError("The generated pilot TLS certificate is unavailable.")
    return boto3.Session(
        aws_access_key_id=settings.secret("PILOT_S3_ACCESS_KEY"),
        aws_secret_access_key=settings.secret("PILOT_S3_SECRET_KEY"),
        region_name="us-east-1",
    ).client(
        "s3",
        endpoint_url=PILOT_OBJECT_ORIGIN,
        verify=PILOT_CA,
        config=Config(
            signature_version="s3v4",
            connect_timeout=5,
            read_timeout=5,
            max_pool_connections=4,
            retries={"mode": "standard", "total_max_attempts": 2},
            proxies={},
            ignore_configured_endpoint_urls=True,
            s3={"addressing_style": "virtual"},
        ),
    )


def create_pilot_application(environment: dict[str, str]) -> SavedHost:
    settings = PilotSettings(environment)
    config = settings.host()

    @contextmanager
    def resources(bound: Any) -> Iterator[SavedHostResources]:
        with open_saved_host_resources(bound, object_client_factory=lambda _: object_client(settings)) as opened:
            yield opened

    def compose(bound: Any, opened: SavedHostResources, clock: Any) -> Any:
        return compose_saved_portal(bound, opened, clock, upload_origin=PILOT_UPLOAD_ORIGIN)

    return SavedHost(config, resources=resources, compose=compose)


def bootstrap_storage(settings: PilotSettings) -> dict[str, Any]:
    client = object_client(settings)
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                client.list_buckets()
                break
            except (BotoCoreError, ClientError) as error:
                if isinstance(error, ClientError):
                    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
                    if status not in {429, 500, 502, 503, 504}:
                        raise
                if time.monotonic() >= deadline:
                    raise RuntimeError("The pilot object store did not become ready.") from None
                time.sleep(2)
        for bucket in PILOT_BUCKETS:
            try:
                client.create_bucket(Bucket=bucket)
            except ClientError as error:
                code = error.response.get("Error", {}).get("Code", "")
                if code != "BucketAlreadyOwnedByYou":
                    raise
        client.put_bucket_cors(
            Bucket=PILOT_BUCKETS[0],
            CORSConfiguration={
                "CORSRules": [
                    {
                        "AllowedOrigins": [PILOT_ORIGIN],
                        "AllowedMethods": ["POST"],
                        "AllowedHeaders": ["content-type"],
                        "MaxAgeSeconds": 300,
                    }
                ]
            },
        )
    finally:
        client.close()
    # This real-server contract probe must succeed before the web host starts.
    probe = Path("/opt/pulseiq/deploy/pilot/storage-contract-probe.py")
    if not probe.is_file():
        raise RuntimeError("The pilot storage acceptance probe is unavailable.")
    probe_environment = {
        **os.environ,
        "AWS_ACCESS_KEY_ID": settings.secret("PILOT_S3_ACCESS_KEY"),
        "AWS_SECRET_ACCESS_KEY": settings.secret("PILOT_S3_SECRET_KEY"),
    }
    result = subprocess.run(
        [
            sys.executable,
            str(probe),
            "--endpoint",
            PILOT_OBJECT_ORIGIN,
            "--ca-file",
            PILOT_CA,
            "--bucket",
            PILOT_BUCKETS[0],
            "--owner",
            "123456789012",
        ],
        env=probe_environment,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("The pilot object store did not pass the required upload contract.")
    summary = json.loads(result.stdout)
    if (
        not isinstance(summary, dict)
        or summary.get("production_acceptance") is not False
        or summary.get("storage_contract") != "passed"
    ):
        raise RuntimeError("The pilot storage probe returned an invalid acceptance result.")
    return summary


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated local pilot; synthetic data only")
    parser.add_argument("command", choices=("serve", "worker", "bootstrap-storage", "check-config"))
    options = parser.parse_args(arguments)
    try:
        settings = PilotSettings(dict(os.environ))
        if options.command == "check-config":
            settings.host()
            print("Local pilot settings are valid; services and production acceptance are not verified.")
        elif options.command == "bootstrap-storage":
            summary = bootstrap_storage(settings)
            print(json.dumps(summary, sort_keys=True))
        elif options.command == "worker":
            with open_saved_worker(
                settings.worker(), object_client_factory=lambda _: object_client(settings)
            ) as runtime:
                jobs = candidate_jobs(runtime.pool, at=datetime.now(UTC), limit=1)
                for job in jobs:
                    runtime.runner.run(job)
        else:
            import uvicorn

            container = Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()
            uvicorn.run(
                create_pilot_application(dict(os.environ)),
                # The private container needs network access from its TLS edge.
                # Compose publishes only that edge on host loopback.
                host="0.0.0.0" if container else "127.0.0.1",  # nosec B104
                port=8502,
                lifespan="on",
                access_log=False,
                proxy_headers=False,
                server_header=False,
                limit_concurrency=32,
                timeout_keep_alive=5,
            )
        return 0
    except ProductionConfigurationError as error:
        print(str(error), file=sys.stderr)
    except Exception:
        print("The isolated pilot could not start safely. Check its private service setup.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
