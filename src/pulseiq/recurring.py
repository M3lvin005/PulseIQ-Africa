"""Bounded read-only recurring-source contracts and deterministic reconciliation.

Connections are operator-owned definitions, never browser-supplied URLs or SQL.
Only secret references are stored; credentials and source rows stay out of history.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 200
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_SECRET = re.compile(r"^PULSEIQ_SOURCE_[A-Z0-9_]{1,100}$")


class ConnectionError(ValueError):
    """Safe public error code; provider responses must never be logged."""

    def __init__(self, code: str, *, retryable: bool = False) -> None:
        self.code, self.retryable = code, retryable
        super().__init__("The recurring source could not be refreshed.")


@dataclass(frozen=True, slots=True)
class SourceDefinition:
    connection_id: str
    organization_id: str
    workspace_id: str
    actor_id: str
    dataset_id: str
    label: str
    kind: str
    interval_minutes: int
    key_columns: tuple[str, ...]
    secret_ref: str
    options: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        for value in (self.connection_id, self.organization_id, self.workspace_id, self.actor_id, self.dataset_id):
            if str(UUID(value)) != value:
                raise ConnectionError("invalid_source_definition")
        if (
            self.kind not in {"sheets", "postgres", "https_json"}
            or not 15 <= self.interval_minutes <= 43_200
            or not 1 <= len(self.label) <= 100
            or any(ord(c) < 32 for c in self.label)
            or not 1 <= len(self.key_columns) <= 10
            or len(set(self.key_columns)) != len(self.key_columns)
            or not all(isinstance(c, str) and 1 <= len(c) <= 100 for c in self.key_columns)
            or not _SECRET.fullmatch(self.secret_ref)
        ):
            raise ConnectionError("invalid_source_definition")
        if self.kind == "https_json":
            if set(self.options) != {"url", "columns"}:
                raise ConnectionError("invalid_source_definition")
            endpoint = urlsplit(str(self.options["url"]))
            if (
                endpoint.scheme != "https"
                or not endpoint.hostname
                or endpoint.port not in {None, 443}
                or endpoint.username is not None
                or endpoint.password is not None
                or endpoint.fragment
                or endpoint.query
                or len(str(self.options["url"])) > 2000
            ):
                raise ConnectionError("invalid_source_definition")
            _columns(self.options["columns"])
        elif self.kind == "sheets":
            if (
                set(self.options) != {"spreadsheet_id", "range"}
                or not re.fullmatch(r"[A-Za-z0-9_-]{10,150}", str(self.options["spreadsheet_id"]))
                or not re.fullmatch(
                    r"[A-Za-z0-9_ '!.-]{1,100}![A-Z]{1,3}[1-9][0-9]*:[A-Z]{1,3}[1-9][0-9]*", str(self.options["range"])
                )
            ):
                raise ConnectionError("invalid_source_definition")
        else:
            if set(self.options) != {
                "host",
                "port",
                "database",
                "user",
                "schema",
                "table",
                "columns",
                "ca_file",
                "hostaddr",
            }:
                raise ConnectionError("invalid_source_definition")
            for name in ("database", "user", "schema", "table"):
                if not _NAME.fullmatch(str(self.options[name])):
                    raise ConnectionError("invalid_source_definition")
            _columns(self.options["columns"])
            if not all(_NAME.fullmatch(str(c)) for c in self.options["columns"]):
                raise ConnectionError("invalid_source_definition")
            if type(self.options["port"]) is not int or not 1 <= self.options["port"] <= 65535:
                raise ConnectionError("invalid_source_definition")
            import ipaddress

            try:
                ipaddress.ip_address(str(self.options["hostaddr"]))
            except ValueError as exc:
                raise ConnectionError("invalid_source_definition") from exc
            if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", str(self.options["host"])) or not str(self.options["ca_file"]):
                raise ConnectionError("invalid_source_definition")


def _columns(value: Any) -> tuple[str, ...]:
    if (
        not isinstance(value, (list, tuple))
        or not 1 <= len(value) <= MAX_COLUMNS
        or not all(isinstance(c, str) and c and len(c) <= 100 and not any(ord(x) < 32 for x in c) for c in value)
        or len(set(value)) != len(value)
    ):
        raise ConnectionError("invalid_columns")
    return tuple(value)


def _scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ConnectionError("invalid_source_value")
        return str(value)
    if not isinstance(value, (str, int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        raise ConnectionError("invalid_source_value")
    text = str(value)
    if len(text) > 32_768 or "\x00" in text:
        raise ConnectionError("invalid_source_value")
    return text


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    csv_bytes: bytes = field(repr=False)
    checksum: str
    row_hashes: Mapping[str, str] = field(repr=False)
    columns: tuple[str, ...]


def snapshot(columns: Sequence[str], rows: Sequence[Sequence[Any]], keys: tuple[str, ...]) -> SourceSnapshot:
    """Require complete bounded snapshots and stable, unique business identifiers."""
    names = _columns(columns)
    if len(rows) > MAX_ROWS or not all(key in names for key in keys):
        raise ConnectionError("source_limit_or_key_mismatch")
    indexes = [names.index(key) for key in keys]
    output: list[tuple[str, list[str]]] = []
    hashes: dict[str, str] = {}
    total = 0
    for row in rows:
        if len(row) != len(names):
            raise ConnectionError("source_shape_changed")
        values = [_scalar(value) for value in row]
        total += sum(len(value.encode("utf-8")) for value in values)
        if total > MAX_BYTES:
            raise ConnectionError("source_too_large")
        identity = [values[index] for index in indexes]
        if any(not value.strip() for value in identity):
            raise ConnectionError("source_key_missing")
        key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
        if key in hashes:
            raise ConnectionError("source_duplicate_key")
        hashes[key] = hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()
        output.append((key, values))
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(names)
    writer.writerows(values for _, values in sorted(output))
    data = stream.getvalue().encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ConnectionError("source_too_large")
    return SourceSnapshot(data, hashlib.sha256(data).hexdigest(), hashes, names)


def reconcile(previous: Mapping[str, str] | None, current: SourceSnapshot) -> dict[str, int | bool]:
    old, new = previous or {}, current.row_hashes
    return {
        "baseline": previous is None,
        "rows": len(new),
        "added": len(new.keys() - old.keys()),
        "removed": len(old.keys() - new.keys()),
        "changed": sum(old[key] != new[key] for key in old.keys() & new.keys()),
        "unchanged": sum(old[key] == new[key] for key in old.keys() & new.keys()),
    }


def require_aware(moment: datetime) -> None:
    if moment.tzinfo is None:
        raise ValueError("Timezone-aware scheduling is required.")
