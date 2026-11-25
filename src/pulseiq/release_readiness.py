"""Fail-closed release evidence and reference-aware retention planning.

No missing acceptance evidence is synthesized. This module plans retention;
it cannot bypass immutable records or delete production data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REQUIRED_CHECKS = (
    "data_definitions",
    "retention_deletion",
    "backup_restore",
    "accessibility_keyboard",
    "accessibility_screen_reader",
    "accessibility_zoom",
    "real_user_workflow",
    "tenant_isolation",
    "source_refresh_recovery",
    "complete_workflow",
)
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_ENVIRONMENTS = {"local-pilot", "staging", "production"}
MAX_EVIDENCE_BYTES = 16 * 1024 * 1024
MAX_INPUT_BYTES = 4 * 1024 * 1024


def _bounded_bytes(path: Path, limit: int) -> bytes:
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise ValueError("Evidence input must be a bounded regular file.")
    with path.open("rb") as source:
        content = source.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Evidence input exceeds the bounded size limit.")
    return content


def _moment(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("A timezone-aware timestamp is required.")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("A timezone-aware timestamp is required.")
    return moment.astimezone(UTC)


def _now(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("A timezone-aware clock is required.")
    return value.astimezone(UTC)


def evaluate_release(
    manifest: dict[str, Any], evidence_root: Path, *, now: datetime, max_age_days: int = 30
) -> dict[str, object]:
    """Check scope, freshness, explicit outcome and on-disk SHA-256 evidence."""
    moment = _now(now)
    if type(max_age_days) is not int or not 1 <= max_age_days <= 90:
        raise ValueError("Evidence age must be between 1 and 90 days.")
    environment = manifest.get("environment")
    if not isinstance(environment, str) or environment not in _ENVIRONMENTS:
        raise ValueError("An explicit release environment is required.")
    scope = manifest.get("scope")
    if not isinstance(scope, str) or not scope.strip() or len(scope) > 160:
        raise ValueError("An explicit deployment/workspace scope is required.")
    checks = manifest.get("checks")
    if not isinstance(checks, dict) or set(checks) - set(REQUIRED_CHECKS):
        raise ValueError("Invalid acceptance check names.")
    root = evidence_root.resolve(strict=True)
    results: list[dict[str, str]] = []
    for name in REQUIRED_CHECKS:
        entry = checks.get(name)
        status = "missing"
        if isinstance(entry, dict):
            status = "invalid"
            try:
                accepted = _moment(entry.get("accepted_at"))
                path_name = entry.get("artifact")
                sha256 = entry.get("sha256")
                reviewer = entry.get("reviewer")
                if (
                    entry.get("status") != "passed"
                    or entry.get("environment") != environment
                    or entry.get("scope") != scope
                    or not isinstance(reviewer, str)
                    or not reviewer.strip()
                    or len(reviewer) > 160
                    or not isinstance(path_name, str)
                    or "\\" in path_name
                    or ":" in path_name
                    or Path(path_name).is_absolute()
                    or any(part in {"", ".", ".."} for part in path_name.split("/"))
                    or not isinstance(sha256, str)
                    or _SHA256.fullmatch(sha256) is None
                ):
                    raise ValueError("Invalid evidence.")
                path = root / path_name
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root) or resolved != path.absolute():
                    raise ValueError("Evidence must stay in its declared root.")
                if accepted > moment or accepted < moment - timedelta(days=max_age_days):
                    status = "stale_or_future"
                elif hashlib.sha256(_bounded_bytes(path, MAX_EVIDENCE_BYTES)).hexdigest() != sha256:
                    status = "checksum_mismatch"
                else:
                    status = "passed"
            except (ValueError, OSError, TypeError):
                pass
        results.append({"check": name, "status": status})
    ready = all(item["status"] == "passed" for item in results)
    return {
        "version": "release-evidence/1",
        "environment": environment,
        "scope": scope,
        "evaluated_at": moment.isoformat(),
        "ready": ready,
        "production_accepted": ready and environment == "production",
        "checks": results,
    }


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    """Operator-approved lifetimes, not a default permission to erase history."""

    reference: str
    abandoned_upload_days: int
    saved_data_days: int
    backup_days: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.reference, str)
            or not self.reference.strip()
            or len(self.reference) > 160
            or any(
                type(days) is not int or not 1 <= days <= 3650
                for days in (self.abandoned_upload_days, self.saved_data_days, self.backup_days)
            )
        ):
            raise ValueError("Retention needs an approved reference and bounded positive lifetimes.")


def plan_retention(
    records: list[dict[str, Any]], policy: RetentionPolicy, *, scope: str, now: datetime
) -> dict[str, object]:
    """Produce a deterministic review plan; history and holds always block erase.

    Candidates remain proposals. At execution time, a privileged operator must
    re-resolve references, quiesce writers, inspect object versions and recheck
    legal holds. Backup expiry cannot substitute for source deletion.
    """
    moment = _now(now)
    if (
        not isinstance(scope, str)
        or not scope.strip()
        or len(scope) > 160
        or not isinstance(records, list)
        or len(records) > 10000
    ):
        raise ValueError("A bounded scope/inventory is required.")
    planned: list[dict[str, object]] = []
    identities: set[str] = set()
    lifetimes = {
        "abandoned_upload": policy.abandoned_upload_days,
        "saved_data": policy.saved_data_days,
        "backup": policy.backup_days,
    }
    for record in records:
        if not isinstance(record, dict) or set(record) != {
            "id",
            "scope",
            "kind",
            "created_at",
            "sha256",
            "legal_hold",
            "references",
        }:
            raise ValueError("Retention inventory fields must be explicit.")
        identity, kind = record["id"], record["kind"]
        references = record["references"]
        if (
            not isinstance(identity, str)
            or not 1 <= len(identity) <= 160
            or identity in identities
            or record["scope"] != scope
            or not isinstance(kind, str)
            or kind not in lifetimes
            or type(record["legal_hold"]) is not bool
            or not isinstance(record["sha256"], str)
            or not _SHA256.fullmatch(record["sha256"])
            or not isinstance(references, list)
            or len(references) > 100
            or any(not isinstance(item, str) or not item or len(item) > 160 for item in references)
        ):
            raise ValueError("Invalid or cross-scope retention inventory.")
        identities.add(identity)
        created = _moment(record["created_at"])
        if created > moment:
            raise ValueError("Retention inventory cannot originate in the future.")
        expiry = created + timedelta(days=lifetimes[kind])
        if record["legal_hold"]:
            decision = "retain_legal_hold"
        elif references:
            decision = "retain_referenced_history"
        elif moment < expiry:
            decision = "retain_until_expiry"
        elif kind == "saved_data":
            decision = "requires_privileged_erasure_review"
        else:
            decision = "eligible_for_operator_review"
        planned.append(
            {
                "id": identity,
                "kind": kind,
                "sha256": record["sha256"],
                "expires_at": expiry.isoformat(),
                "decision": decision,
            }
        )
    body: dict[str, object] = {
        "version": "retention-plan/1",
        "policy_reference": policy.reference,
        "scope": scope,
        "as_of": moment.isoformat(),
        "dry_run": True,
        "records": sorted(planned, key=lambda item: str(item["id"])),
    }
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**body, "plan_sha256": digest, "deletion_executed": False}


def _read(path: Path) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate manifest field.")
            result[key] = value
        return result

    def finite(value: str) -> Any:
        raise ValueError("Non-finite manifest value.")

    try:
        value = json.loads(_bounded_bytes(path, MAX_INPUT_BYTES), object_pairs_hook=unique, parse_constant=finite)
    except RecursionError as exc:
        raise ValueError("Input manifest nesting exceeds supported bounds.") from exc
    if not isinstance(value, dict):
        raise ValueError("Input must be an object.")
    pending: list[tuple[Any, int]] = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 32:
            raise ValueError("Input manifest nesting exceeds supported bounds.")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "retention-plan"))
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--evidence-root", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = _read(args.manifest)
        now = datetime.now(UTC)
        if args.command == "check":
            result = evaluate_release(manifest, args.evidence_root or args.manifest.parent, now=now)
        else:
            policy = RetentionPolicy(**manifest["policy"])
            result = plan_retention(manifest["records"], policy, scope=manifest["scope"], now=now)
    except (ValueError, OSError, TypeError, KeyError):
        print(json.dumps({"error": "Invalid release or retention evidence; no data was changed."}))
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0 if args.command == "retention-plan" or result.get("ready") is True else 1


if __name__ == "__main__":
    sys.exit(main())
