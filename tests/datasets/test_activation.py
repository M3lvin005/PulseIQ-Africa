from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from pulseiq.datasets.activation import evaluate_activation
from pulseiq.datasets.contracts import (
    AssessmentStatus,
    CapabilityAssessment,
    DatasetAssessment,
    IssueSeverity,
    QualityDimension,
    ValidationIssue,
)
from pulseiq.datasets.contracts import (
    DatasetCapability as Capability,
)
from pulseiq.datasets.quality_overrides import QualityWarningOverride
from pulseiq.datasets.upload_contracts import DatasetVersionStatus as Status
from pulseiq.datasets.validation import VALIDATION_POLICY_VERSION, ValidationRun, ValidationVerdict

NOW = datetime(2026, 11, 3, tzinfo=UTC)


def run() -> ValidationRun:
    issue = ValidationIssue(
        code="missing_repayment",
        severity=IssueSeverity.BLOCK,
        dimension=QualityDimension.FITNESS,
        message="Repayment evidence is missing.",
        recovery="Provide repayment evidence.",
        affected_capabilities=(Capability.REPAYMENT_ANALYTICS,),
    )
    return ValidationRun(
        validation_run_id="run",
        organization_id="org",
        workspace_id="workspace",
        dataset_version_id="version",
        mapping_version_id="mapping",
        validation_policy_version=VALIDATION_POLICY_VERSION,
        artifact_sha256="a" * 64,
        schema_fingerprint="b" * 64,
        verdict=ValidationVerdict.PASSED,
        dataset_status=Status.READY,
        completed_at=NOW - timedelta(hours=1),
        assessment=DatasetAssessment(
            rows=10,
            columns=3,
            composite_score=90,
            dimensions=(),
            issues=(issue,),
            definition_version="quality/1",
            capabilities=(
                CapabilityAssessment(Capability.QUALITY_REVIEW, AssessmentStatus.READY),
                CapabilityAssessment(Capability.TRANSACTION_ANALYTICS, AssessmentStatus.READY),
                CapabilityAssessment(Capability.REPAYMENT_ANALYTICS, AssessmentStatus.BLOCKED, (issue.code,)),
            ),
        ),
    )


def evaluate(source: ValidationRun, **kwargs: object):
    return evaluate_activation(
        source,
        current_status=Status.READY,
        capabilities=(Capability.TRANSACTION_ANALYTICS,),
        evaluated_at=NOW,
        **kwargs,
    )


def test_activation_is_per_capability_and_never_rewrites_evidence() -> None:
    source = run()
    assert evaluate(source).eligible
    result = evaluate_activation(
        source,
        current_status=Status.READY,
        capabilities=(Capability.TRANSACTION_ANALYTICS, Capability.REPAYMENT_ANALYTICS),
        evaluated_at=NOW,
    )
    assert not result.eligible
    assert result.blocking_issue_ordinals == (1,)
    assert source.assessment.issues[0].severity is IssueSeverity.BLOCK


@pytest.mark.parametrize("status", [item for item in Status if item not in (Status.READY, Status.ACTIVE)])
def test_non_ready_versions_cannot_activate(status: Status) -> None:
    result = evaluate_activation(
        run(), current_status=status, capabilities=(Capability.TRANSACTION_ANALYTICS,), evaluated_at=NOW
    )
    assert not result.eligible
    assert "dataset_not_ready" in result.rejection_codes


def test_missing_duplicate_or_inconsistent_readiness_fails_closed() -> None:
    source = run()
    for capabilities in (
        (),
        source.assessment.capabilities * 2,
        (CapabilityAssessment(Capability.TRANSACTION_ANALYTICS, AssessmentStatus.READY, ("block",)),),
    ):
        assert not evaluate(replace(source, assessment=replace(source.assessment, capabilities=capabilities))).eligible
    unscoped = replace(source.assessment.issues[0], affected_capabilities=())
    assert not evaluate(replace(source, assessment=replace(source.assessment, issues=(unscoped,)))).eligible


def test_failed_future_and_unsupported_validations_are_rejected() -> None:
    assert not evaluate(replace(run(), verdict=ValidationVerdict.BLOCKED, dataset_status=Status.FAILED)).eligible
    assert not evaluate(replace(run(), completed_at=NOW + timedelta(seconds=1))).eligible
    assert not evaluate(replace(run(), validation_policy_version="unknown/2")).eligible


@pytest.mark.parametrize(
    "capabilities", [(), (Capability.QUALITY_REVIEW,), (Capability.TRANSACTION_ANALYTICS,) * 2, ("unknown",)]
)
def test_invalid_selections_are_rejected(capabilities) -> None:
    with pytest.raises(ValueError):
        evaluate_activation(run(), current_status=Status.READY, capabilities=capabilities, evaluated_at=NOW)
    with pytest.raises(ValueError):
        evaluate_activation(
            run(),
            current_status=Status.READY,
            capabilities=(Capability.TRANSACTION_ANALYTICS,),
            evaluated_at=NOW.replace(tzinfo=None),
        )


def test_acknowledgements_are_exact_and_expire_without_hiding_warnings() -> None:
    source = run()
    warning = replace(
        source.assessment.issues[0],
        code="duplicate_rows",
        severity=IssueSeverity.WARN,
        affected_capabilities=(Capability.TRANSACTION_ANALYTICS,),
        override_allowed=True,
    )
    source = replace(source, assessment=replace(source.assessment, issues=(warning,)))
    override = QualityWarningOverride(
        override_id="override",
        organization_id="org",
        workspace_id="workspace",
        dataset_version_id="version",
        validation_run_id="run",
        issue_ordinal=1,
        rule_id=warning.code,
        rule_version="quality/1",
        overridden_by="actor",
        overridden_at=NOW - timedelta(minutes=30),
        expires_at=NOW + timedelta(minutes=30),
        request_id="request",
        reason="Reviewed original duplicate evidence.",
    )
    result = evaluate(source, overrides=(override,))
    assert result.eligible
    assert result.warning_issue_ordinals == result.acknowledged_warning_ordinals == (1,)
    for field in (
        "organization_id",
        "workspace_id",
        "dataset_version_id",
        "validation_run_id",
        "rule_id",
        "rule_version",
    ):
        assert evaluate(source, overrides=(replace(override, **{field: "other"}),)).acknowledged_warning_ordinals == ()
    expired = evaluate_activation(
        source,
        current_status=Status.ACTIVE,
        capabilities=(Capability.TRANSACTION_ANALYTICS,),
        evaluated_at=override.expires_at,
        overrides=(override,),
    )
    assert expired.warning_issue_ordinals == (1,)
    assert expired.acknowledged_warning_ordinals == ()
    assert evaluate(source, overrides=(replace(override, issue_ordinal=2),)).acknowledged_warning_ordinals == ()
    assert (
        evaluate(
            source, overrides=(replace(override, overridden_at=NOW + timedelta(minutes=1)),)
        ).acknowledged_warning_ordinals
        == ()
    )
    assert (
        evaluate(
            source, overrides=(replace(override, overridden_at=NOW - timedelta(hours=2)),)
        ).acknowledged_warning_ordinals
        == ()
    )
    source = replace(source, assessment=replace(source.assessment, issues=(replace(warning, override_allowed=False),)))
    assert evaluate(source, overrides=(override,)).acknowledged_warning_ordinals == ()
