from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pulseiq.release_readiness import REQUIRED_CHECKS, RetentionPolicy, evaluate_release, main, plan_retention

NOW = datetime(2026, 11, 15, tzinfo=UTC)


def evidence(tmp_path: Path, environment: str = "local-pilot") -> dict:
    artifact = tmp_path / "test-evidence.txt"
    artifact.write_bytes(b"Synthetic acceptance fixture, not live acceptance.")
    return {
        "environment": environment,
        "scope": "synthetic-fixture",
        "checks": {
            name: {
                "status": "passed",
                "environment": environment,
                "scope": "synthetic-fixture",
                "reviewer": "test-fixture",
                "accepted_at": NOW.isoformat(),
                "artifact": artifact.name,
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
            }
            for name in REQUIRED_CHECKS
        },
    }


def test_all_evidence_required_and_local_cannot_approve_production(tmp_path: Path) -> None:
    manifest = evidence(tmp_path)
    result = evaluate_release(manifest, tmp_path, now=NOW)
    assert result["ready"] is True and result["production_accepted"] is False
    del manifest["checks"]["real_user_workflow"]
    result = evaluate_release(manifest, tmp_path, now=NOW)
    assert result["ready"] is False
    assert {"check": "real_user_workflow", "status": "missing"} in result["checks"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "pending"),
        ("reviewer", ""),
        ("scope", "other"),
        ("environment", "production"),
        ("sha256", "x" * 64),
        ("artifact", "../test-evidence.txt"),
        ("artifact", "C:/secrets.txt"),
        ("artifact", "test\\evidence.txt"),
        ("artifact", "./test-evidence.txt"),
        ("accepted_at", "2026-11-15"),
        ("accepted_at", "bad"),
    ],
)
def test_invalid_evidence_never_passes(tmp_path: Path, field: str, value: object) -> None:
    manifest = evidence(tmp_path)
    manifest["checks"]["complete_workflow"][field] = value
    assert evaluate_release(manifest, tmp_path, now=NOW)["ready"] is False


def test_tampering_scope_and_freshness(tmp_path: Path) -> None:
    manifest = evidence(tmp_path)
    assert evaluate_release(manifest, tmp_path, now=NOW + timedelta(days=31))["ready"] is False
    assert evaluate_release(manifest, tmp_path, now=NOW - timedelta(seconds=1))["ready"] is False
    (tmp_path / "test-evidence.txt").write_bytes(b"tampered")
    result = evaluate_release(manifest, tmp_path, now=NOW)
    assert all(item["status"] == "checksum_mismatch" for item in result["checks"])


@pytest.mark.parametrize("change", ["environment", "scope", "checks", "unknown"])
def test_malformed_gate_manifest(tmp_path: Path, change: str) -> None:
    manifest = evidence(tmp_path)
    if change == "unknown":
        manifest["checks"]["made_up"] = {}
    else:
        manifest[change] = None
    with pytest.raises(ValueError):
        evaluate_release(manifest, tmp_path, now=NOW)


def record(identity: str = "upload-1", **changes: object) -> dict:
    return {
        "id": identity,
        "scope": "workspace-a",
        "kind": "abandoned_upload",
        "created_at": (NOW - timedelta(days=40)).isoformat(),
        "sha256": "a" * 64,
        "legal_hold": False,
        "references": [],
        **changes,
    }


def test_retention_never_erases_holds_or_history_and_hash_is_stable() -> None:
    policy = RetentionPolicy("owner-reviewed/pilot-v1", 1, 30, 30)
    records = [
        record("held", legal_hold=True),
        record("history", references=["activation-1"]),
        record("young", created_at=(NOW - timedelta(hours=1)).isoformat()),
        record("saved", kind="saved_data"),
        record("old-backup", kind="backup"),
        record(),
    ]
    result = plan_retention(records, policy, scope="workspace-a", now=NOW)
    assert result["dry_run"] is True and result["deletion_executed"] is False
    decisions = {item["id"]: item["decision"] for item in result["records"]}
    assert decisions == {
        "held": "retain_legal_hold",
        "history": "retain_referenced_history",
        "young": "retain_until_expiry",
        "saved": "requires_privileged_erasure_review",
        "old-backup": "eligible_for_operator_review",
        "upload-1": "eligible_for_operator_review",
    }
    assert (
        result["plan_sha256"]
        == plan_retention(list(reversed(records)), policy, scope="workspace-a", now=NOW)["plan_sha256"]
    )
    assert (
        result["plan_sha256"]
        != plan_retention(records, policy, scope="workspace-a", now=NOW + timedelta(seconds=1))["plan_sha256"]
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"scope": "workspace-b"},
        {"kind": "unknown"},
        {"legal_hold": "false"},
        {"sha256": "bad"},
        {"references": None},
        {"references": [""]},
        {"created_at": "2026-11-16T00:00:00+00:00"},
        {"created_at": "2026-11-14"},
    ],
)
def test_retention_inventory_fails_closed(changes: dict) -> None:
    with pytest.raises(ValueError):
        plan_retention([record(**changes)], RetentionPolicy("policy-1", 1, 30, 30), scope="workspace-a", now=NOW)


def test_retention_duplicate_and_policy_validation() -> None:
    with pytest.raises(ValueError):
        plan_retention([record(), record()], RetentionPolicy("policy-1", 1, 30, 30), scope="workspace-a", now=NOW)
    for days in (0, -1, 3651, True):
        with pytest.raises(ValueError):
            RetentionPolicy("policy-1", days, 30, 30)


def test_cli_is_read_only_and_unaccepted_returns_nonzero(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps({"environment": "local-pilot", "scope": "workspace-a", "checks": {}}))
    original = manifest.read_bytes()
    assert main(["check", str(manifest)]) == 1
    assert json.loads(capsys.readouterr().out)["ready"] is False
    assert manifest.read_bytes() == original
    manifest.write_text("bad")
    assert main(["check", str(manifest)]) == 2


def test_plan_cli(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    manifest = tmp_path / "retention.json"
    manifest.write_text(
        json.dumps(
            {
                "scope": "workspace-a",
                "policy": {
                    "reference": "pilot/policy",
                    "abandoned_upload_days": 1,
                    "saved_data_days": 30,
                    "backup_days": 30,
                },
                "records": [record()],
            }
        )
    )
    assert main(["retention-plan", str(manifest)]) == 0
    assert json.loads(capsys.readouterr().out)["deletion_executed"] is False


@pytest.mark.parametrize(
    "raw",
    [
        '{"environment":"production","environment":"local-pilot","scope":"x","checks":{}}',
        '{"environment":"local-pilot","scope":"x","checks":{},"extra":NaN}',
        '{"environment":"local-pilot","scope":"x","checks":{},"extra":' + "[" * 1500 + "0" + "]" * 1500 + "}",
    ],
)
def test_cli_rejects_ambiguous_nonfinite_and_over_nested_json(tmp_path: Path, raw: str, capsys) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(raw)
    assert main(["check", str(path)]) == 2
    assert json.loads(capsys.readouterr().out)["error"]


def test_evidence_artifact_read_is_bounded_even_when_file_grows(tmp_path: Path, monkeypatch) -> None:
    import os

    manifest = evidence(tmp_path)
    artifact = tmp_path / "test-evidence.txt"
    original_stat = Path.stat

    def stale_stat(path, *args, **kwargs):
        info = original_stat(path, *args, **kwargs)
        if path == artifact:
            values = list(info)
            values[6] = 1  # stat saw an earlier short file; the subsequent read still needs its own bound.
            return os.stat_result(values)
        return info

    monkeypatch.setattr(Path, "stat", stale_stat)
    monkeypatch.setattr("pulseiq.release_readiness.MAX_EVIDENCE_BYTES", 8)
    result = evaluate_release(manifest, tmp_path, now=NOW)
    assert result["ready"] is False
    assert all(item["status"] == "invalid" for item in result["checks"])


def test_parent_symlink_evidence_is_not_accepted(tmp_path: Path) -> None:
    manifest = evidence(tmp_path)
    real = tmp_path / "real"
    real.mkdir()
    (real / "artifact.txt").write_bytes((tmp_path / "test-evidence.txt").read_bytes())
    link = tmp_path / "alias"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("Directory symlink creation is not available for this account.")
    for entry in manifest["checks"].values():
        entry["artifact"] = "alias/artifact.txt"
    assert evaluate_release(manifest, tmp_path, now=NOW)["ready"] is False


@pytest.mark.parametrize("scope,records", [(None, []), ("scope", {}), ("scope", [None])])
def test_malformed_retention_container_is_safe_cli_error(tmp_path: Path, scope, records, capsys) -> None:
    path = tmp_path / "retention.json"
    path.write_text(
        json.dumps(
            {
                "scope": scope,
                "records": records,
                "policy": {
                    "reference": "test",
                    "abandoned_upload_days": 1,
                    "saved_data_days": 30,
                    "backup_days": 30,
                },
            }
        )
    )
    assert main(["retention-plan", str(path)]) == 2
    assert json.loads(capsys.readouterr().out)["error"]


def test_evidence_age_does_not_accept_boolean_days(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        evaluate_release(evidence(tmp_path), tmp_path, now=NOW, max_age_days=True)
