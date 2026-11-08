"""Anonymous follow-up evidence, lifecycle and portable history acceptance."""

from __future__ import annotations

import hashlib
import json
from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from pulseiq.investigations import (
    Disposition,
    InvestigationStatus,
    create_investigation,
    dataset_fingerprint,
    export_investigations,
    update_investigation,
)

NOW = datetime(2026, 11, 3, 12, tzinfo=UTC)


def evidence() -> tuple[pd.DataFrame, pd.DataFrame]:
    source = pd.DataFrame({"transaction_id": ["duplicate", "duplicate"], "transaction_amount": [50, 500]})
    evaluated = source.assign(is_suspicious=True, rule_version="test/1", risk_level="High")
    return source, evaluated


def test_snapshot_tracks_exact_duplicate_row_and_survives_source_change_and_resolution() -> None:
    source, evaluated = evidence()
    item = create_investigation(
        source,
        evaluated,
        row_position=1,
        source_label="test.csv",
        ruleset_version="test/1",
        reason="Check the duplicate",
        owner="Reviewer A",
        due_date=date(2026, 11, 4),
        now=NOW,
    )
    snapshot = item.evidence_json
    assert json.loads(snapshot)[0]["transaction_amount"] == 500
    assert item.source_row == 2
    assert item.evidence_sha256 == hashlib.sha256(snapshot.encode()).hexdigest()
    source.loc[1, "transaction_amount"] = 0
    assert dataset_fingerprint(source) != item.source_sha256
    assert item.evidence_json == snapshot
    with pytest.raises(FrozenInstanceError):
        item.source_row = 1  # type: ignore[misc]
    progress = update_investigation(
        item,
        status=InvestigationStatus.IN_PROGRESS,
        owner="Reviewer B",
        due_date=None,
        reason="Requested supporting evidence",
        now=NOW + timedelta(minutes=1),
    )
    resolved = update_investigation(
        progress,
        status=InvestigationStatus.RESOLVED,
        owner="Reviewer B",
        due_date=None,
        reason="Compared both records; no further action",
        disposition=Disposition.NO_ACTION_REQUIRED,
        now=NOW + timedelta(minutes=2),
    )
    reopened = update_investigation(
        resolved,
        status=InvestigationStatus.OPEN,
        owner="Reviewer A",
        due_date=None,
        reason="New evidence needs review",
        now=NOW + timedelta(minutes=3),
    )
    assert len(item.history) == 1
    assert reopened.history[:3] == resolved.history
    assert reopened.current.action == "Reopened"
    assert reopened.current.disposition is None
    assert reopened.evidence_json == snapshot
    exported = json.loads(export_investigations((reopened,)))
    assert len(exported["investigations"][0]["history"]) == 4
    assert "not verified" in exported["identity_assurance"]
    assert "not a signed" in exported["integrity"]


def test_snapshot_minimizes_personal_details_and_rejects_personal_notes() -> None:
    source, evaluated = evidence()
    evaluated["email"] = "person@example.com"
    evaluated["comment"] = "Contact person@example.com"
    item = create_investigation(
        source,
        evaluated,
        row_position=0,
        source_label="person@example.com.csv",
        ruleset_version="test/1",
        reason="Inspect duplicate",
        now=NOW,
    )
    exported = export_investigations((item,))
    assert b"person@example.com" not in exported
    assert "email" not in json.loads(item.evidence_json)[0]
    with pytest.raises(ValueError, match="personal"):
        create_investigation(
            source,
            evaluated,
            row_position=0,
            source_label="test.csv",
            ruleset_version="test/1",
            reason="Email person@example.com",
            now=NOW,
        )


@pytest.mark.parametrize("change", ["unflagged", "missing_flag", "position", "shape", "rules", "reason", "time"])
def test_invalid_creation_does_not_create_a_case(change: str) -> None:
    source, evaluated = evidence()
    if change == "unflagged":
        evaluated["is_suspicious"] = False
    if change == "missing_flag":
        evaluated = evaluated.drop(columns="is_suspicious")
    if change == "shape":
        evaluated = evaluated.head(1)
    with pytest.raises(ValueError):
        create_investigation(
            source,
            evaluated,
            row_position=5 if change == "position" else 0,
            source_label="test.csv",
            ruleset_version="" if change == "rules" else "test/1",
            reason="" if change == "reason" else "Review",
            now=NOW.replace(tzinfo=None) if change == "time" else NOW,
        )


def test_resolution_requires_reason_disposition_and_monotonic_history() -> None:
    source, evaluated = evidence()
    item = create_investigation(
        source,
        evaluated,
        row_position=0,
        source_label="test.csv",
        ruleset_version="test/1",
        reason="Review",
        now=NOW,
    )
    for status, reason, disposition, timestamp in [
        (InvestigationStatus.RESOLVED, "Done", None, NOW),
        (InvestigationStatus.RESOLVED, "", Disposition.NO_ACTION_REQUIRED, NOW),
        (InvestigationStatus.OPEN, "Review", Disposition.NO_ACTION_REQUIRED, NOW),
        (InvestigationStatus.OPEN, "Review", None, NOW - timedelta(seconds=1)),
    ]:
        with pytest.raises(ValueError):
            update_investigation(
                item,
                status=status,
                reason=reason,
                disposition=disposition,
                now=timestamp,
                owner="",
                due_date=None,
            )
    resolved = update_investigation(
        item,
        status=InvestigationStatus.RESOLVED,
        reason="Compared records",
        disposition=Disposition.NO_ACTION_REQUIRED,
        now=NOW,
        owner="",
        due_date=None,
    )
    with pytest.raises(ValueError, match="Reopen"):
        update_investigation(
            resolved,
            status=InvestigationStatus.RESOLVED,
            reason="Change resolution",
            disposition=Disposition.FOLLOW_UP_COMPLETED,
            now=NOW,
            owner="",
            due_date=None,
        )
    assert len(item.history) == 1
