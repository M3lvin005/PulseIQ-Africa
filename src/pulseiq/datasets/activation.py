"""Capability-specific eligibility for the optional retained-workspace path.

This policy evaluates trusted repository evidence, not user-submitted assessment
objects. It does not persist an active pointer or authorize a mutation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .contracts import AssessmentStatus, DatasetCapability, IssueSeverity
from .quality_overrides import QualityWarningOverride
from .upload_contracts import DatasetVersionStatus
from .validation import VALIDATION_POLICY_VERSION, ValidationRun, ValidationVerdict

ACTIVATION_POLICY_VERSION = "dataset-activation/1.0.0"


@dataclass(frozen=True, slots=True)
class ActivationEligibility:
    """Reproducible decision with original issue ordinals, never changed scores."""

    validation_run_id: str
    capabilities: tuple[DatasetCapability, ...]
    rejection_codes: tuple[str, ...]
    blocking_issue_ordinals: tuple[int, ...]
    warning_issue_ordinals: tuple[int, ...]
    acknowledged_warning_ordinals: tuple[int, ...]
    evaluated_at: datetime
    policy_version: str = ACTIVATION_POLICY_VERSION

    @property
    def eligible(self) -> bool:
        return not self.rejection_codes and not self.blocking_issue_ordinals


def evaluate_activation(
    run: ValidationRun,
    *,
    current_status: DatasetVersionStatus,
    capabilities: tuple[DatasetCapability, ...],
    evaluated_at: datetime,
    overrides: tuple[QualityWarningOverride, ...] = (),
) -> ActivationEligibility:
    """Fail closed on missing readiness; unrelated domain blocks stay independent.

    Warnings remain visible and do not become blocking errors through activation.
    Only exact, currently live, policy-approved acknowledgements label a warning
    acknowledged. An expired acknowledgement never removes its original finding.
    """

    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        raise ValueError("Activation evaluation time must be timezone-aware.")
    if not capabilities or len(set(capabilities)) != len(capabilities):
        raise ValueError("Select at least one distinct analytical capability.")
    if any(
        not isinstance(item, DatasetCapability) or item is DatasetCapability.QUALITY_REVIEW for item in capabilities
    ):
        raise ValueError("Quality review is not an analytical activation target.")
    selected = tuple(sorted(capabilities, key=lambda item: item.value))
    reasons: list[str] = []
    if current_status not in (DatasetVersionStatus.READY, DatasetVersionStatus.ACTIVE):
        reasons.append("dataset_not_ready")
    if run.verdict is not ValidationVerdict.PASSED:
        reasons.append("validation_not_passed")
    if run.completed_at > evaluated_at:
        reasons.append("validation_not_yet_completed")
    if run.validation_policy_version != VALIDATION_POLICY_VERSION:
        reasons.append("validation_policy_unsupported")
    for capability in (DatasetCapability.QUALITY_REVIEW, *selected):
        matches = tuple(item for item in run.assessment.capabilities if item.capability is capability)
        if len(matches) != 1 or matches[0].status is not AssessmentStatus.READY or matches[0].blocking_issue_codes:
            reasons.append("capability_not_ready:" + capability.value)
    blocked: list[int] = []
    warnings: list[int] = []
    acknowledged: list[int] = []
    relevant = {DatasetCapability.QUALITY_REVIEW, *selected}
    for ordinal, issue in enumerate(run.assessment.issues, start=1):
        # Missing capability scope cannot safely be treated as unrelated evidence.
        if issue.affected_capabilities and relevant.isdisjoint(issue.affected_capabilities):
            continue
        if issue.severity is IssueSeverity.BLOCK:
            blocked.append(ordinal)
        elif issue.severity is IssueSeverity.WARN:
            warnings.append(ordinal)
            if issue.override_allowed and any(
                override.organization_id == run.organization_id
                and override.workspace_id == run.workspace_id
                and override.dataset_version_id == run.dataset_version_id
                and override.validation_run_id == run.validation_run_id
                and override.issue_ordinal == ordinal
                and override.rule_id == issue.code
                and override.rule_version == run.assessment.definition_version
                and run.completed_at <= override.overridden_at
                and override.is_active_at(evaluated_at)
                for override in overrides
            ):
                acknowledged.append(ordinal)
    return ActivationEligibility(
        validation_run_id=run.validation_run_id,
        capabilities=selected,
        rejection_codes=tuple(reasons),
        blocking_issue_ordinals=tuple(blocked),
        warning_issue_ordinals=tuple(warnings),
        acknowledged_warning_ordinals=tuple(acknowledged),
        evaluated_at=evaluated_at,
    )
