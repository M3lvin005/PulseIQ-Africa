"""Minimal isolated worker configuration; no browser or identity-provider keys."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .production_config import ProductionConfigurationError, _valid_runtime_database_url


@dataclass(frozen=True, slots=True)
class SavedWorkerConfig:
    database_url: str = field(repr=False)
    quarantine_bucket: str
    originals_bucket: str
    normalized_bucket: str
    aws_region: str
    expected_bucket_owner: str
    clamd_socket: str = field(repr=False)


def load_saved_worker_config(environment: Mapping[str, str]) -> SavedWorkerConfig:
    """Validate only the dedicated worker's explicit infrastructure settings."""
    invalid: list[str] = []
    database = environment.get("PULSEIQ_WORKER_DATABASE_URL", "")
    if environment.get("PULSEIQ_ENVIRONMENT") != "production":
        invalid.append("PULSEIQ_ENVIRONMENT")
    if not _valid_runtime_database_url(database, "pulseiq_worker"):
        invalid.append("PULSEIQ_WORKER_DATABASE_URL")
    buckets: list[str] = []
    for name in ("PULSEIQ_QUARANTINE_BUCKET", "PULSEIQ_ORIGINALS_BUCKET", "PULSEIQ_NORMALIZED_BUCKET"):
        value = environment.get(name, "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", value):
            invalid.append(name)
        buckets.append(value)
    region = environment.get("PULSEIQ_AWS_REGION", "")
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+){1,2}-[1-9]", region):
        invalid.append("PULSEIQ_AWS_REGION")
    owner = environment.get("PULSEIQ_EXPECTED_BUCKET_OWNER", "")
    if not re.fullmatch(r"[0-9]{12}", owner):
        invalid.append("PULSEIQ_EXPECTED_BUCKET_OWNER")
    socket = environment.get("PULSEIQ_CLAMD_SOCKET", "")
    if (
        not socket
        or "\x00" in socket
        or len(os.fsencode(socket)) > 100
        or not Path(socket).is_absolute()
        or ".." in Path(socket).parts
    ):
        invalid.append("PULSEIQ_CLAMD_SOCKET")
    if invalid:
        raise ProductionConfigurationError(tuple(invalid))
    return SavedWorkerConfig(database, buckets[0], buckets[1], buckets[2], region, owner, socket)
