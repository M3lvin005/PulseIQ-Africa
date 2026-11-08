"""Authorized bounded reads of immutable validation evidence and acknowledgements."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pulseiq.identity import AuthenticatedActor, AuthorizationRequest, AuthorizationService, Permission, ResourceScope

from .contracts import CapabilityAssessment, DatasetCapability, QualityDimension, QualityDimensionScore, ValidationIssue
from .quality_overrides import QualityWarningOverride


@dataclass(frozen=True, slots=True)
class EvidenceScope:
    organization_id: str
    workspace_id: str
    validation_run_id: str

    def __post_init__(self) -> None:
        for value in (self.organization_id, self.workspace_id, self.validation_run_id):
            UUID(value)


@dataclass(frozen=True, slots=True)
class ValidationIssueEvidence:
    issue_ordinal: int
    rule_version: str
    issue: ValidationIssue

    def __post_init__(self) -> None:
        if type(self.issue_ordinal) is not int or not 1 <= self.issue_ordinal <= 1000:
            raise ValueError("Invalid issue ordinal.")
        if not self.rule_version.strip() or len(self.rule_version) > 120:
            raise ValueError("Invalid rule version.")


@dataclass(frozen=True, slots=True)
class IssuePage:
    scope: EvidenceScope
    dataset_version_id: str
    items: tuple[ValidationIssueEvidence, ...]
    next_after: int | None


@dataclass(frozen=True, slots=True)
class OverridePage:
    scope: EvidenceScope
    dataset_version_id: str
    issue_ordinal: int
    items: tuple[QualityWarningOverride, ...]
    next_after: str | None


@dataclass(frozen=True, slots=True)
class ValidationRunEvidence:
    scope: EvidenceScope
    dataset_version_id: str
    mapping_version_id: str
    validation_policy_version: str
    definition_version: str
    artifact_sha256: str
    schema_fingerprint: str
    row_count: int
    column_count: int
    completed_at: datetime
    dimensions: tuple[QualityDimensionScore, ...]
    capabilities: tuple[CapabilityAssessment, ...]

    def __post_init__(self) -> None:
        UUID(self.dataset_version_id)
        UUID(self.mapping_version_id)
        if self.completed_at.tzinfo is None or not 1 <= self.row_count <= 100000 or not 1 <= self.column_count <= 200:
            raise ValueError("Invalid completed validation evidence.")
        for value in (self.artifact_sha256, self.schema_fingerprint):
            if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
                raise ValueError("Invalid validation evidence fingerprint.")
        if {item.dimension for item in self.dimensions} != set(QualityDimension) or len(self.dimensions) != 6:
            raise ValueError("Validation evidence requires six distinct dimensions.")
        if {item.capability for item in self.capabilities} != set(DatasetCapability) or len(self.capabilities) != 6:
            raise ValueError("Validation evidence requires each capability exactly once.")
        if any(not value or len(value) > 120 for value in (self.validation_policy_version, self.definition_version)):
            raise ValueError("Invalid validation evidence version.")


class ValidationEvidenceRepository(Protocol):
    def get_run(self, scope: EvidenceScope) -> ValidationRunEvidence | None: ...

    def list_issues(self, scope: EvidenceScope, *, after: int, limit: int) -> IssuePage | None: ...

    def list_overrides(
        self, scope: EvidenceScope, *, issue_ordinal: int, after: str | None, limit: int
    ) -> OverridePage | None: ...


class ValidationEvidenceError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__("Validation evidence could not be read.")
        self.code = code


class ValidationEvidenceService:
    """Authorize every page, including history pages, before querying evidence.

    Continuation positions are internal keyset bounds. An HTTP adapter must wrap
    them in an opaque scope/run/issue-bound cursor; they are never access grants.
    History uses immutable UUID order and is a live view, not a frozen snapshot.
    """

    def __init__(self, repository: ValidationEvidenceRepository, authorization: AuthorizationService) -> None:
        self._repository = repository
        self._authorization = authorization

    def _authorize(self, actor: AuthenticatedActor, scope: EvidenceScope) -> None:
        decision = self._authorization.authorize(
            AuthorizationRequest(
                actor=actor,
                permission=Permission.DATASET_VIEW,
                scope=ResourceScope(
                    organization_id=scope.organization_id,
                    workspace_id=scope.workspace_id,
                    resource_type="validation_run",
                    resource_id=scope.validation_run_id,
                ),
            )
        )
        if not decision.allowed:
            raise ValidationEvidenceError(decision.reason_code)

    def details(self, actor: AuthenticatedActor, scope: EvidenceScope) -> ValidationRunEvidence:
        self._authorize(actor, scope)
        evidence = self._repository.get_run(scope)
        if evidence is None or evidence.scope != scope:
            raise ValidationEvidenceError("validation_run_not_found")
        return evidence

    def can_acknowledge(self, actor: AuthenticatedActor, scope: EvidenceScope) -> bool:
        return self._authorization.authorize(
            AuthorizationRequest(
                actor=actor,
                permission=Permission.QUALITY_OVERRIDE,
                scope=ResourceScope(
                    scope.organization_id, scope.workspace_id, "validation_run", scope.validation_run_id
                ),
            )
        ).allowed

    def can_investigate(self, actor: AuthenticatedActor, scope: EvidenceScope) -> bool:
        return self._authorization.authorize(
            AuthorizationRequest(
                actor,
                Permission.CASE_CREATE,
                ResourceScope(scope.organization_id, scope.workspace_id, "validation_run", scope.validation_run_id),
            )
        ).allowed

    @staticmethod
    def _limit(limit: int) -> None:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Evidence page limit must be between 1 and 100.")

    def issues(self, actor: AuthenticatedActor, scope: EvidenceScope, *, after: int = 0, limit: int = 50) -> IssuePage:
        self._limit(limit)
        if type(after) is not int or not 0 <= after <= 1000:
            raise ValueError("Invalid issue continuation position.")
        self._authorize(actor, scope)
        page = self._repository.list_issues(scope, after=after, limit=limit)
        if page is None or page.scope != scope:
            raise ValidationEvidenceError("validation_run_not_found")
        ordinals = [item.issue_ordinal for item in page.items]
        if (
            len(ordinals) > limit
            or ordinals != sorted(set(ordinals))
            or any(ordinal <= after for ordinal in ordinals)
            or (page.next_after is not None and (len(ordinals) != limit or page.next_after != ordinals[-1]))
        ):
            raise ValidationEvidenceError("invalid_evidence_page")
        return page

    def overrides(
        self,
        actor: AuthenticatedActor,
        scope: EvidenceScope,
        *,
        issue_ordinal: int,
        after: str | None = None,
        limit: int = 50,
    ) -> OverridePage:
        self._limit(limit)
        if type(issue_ordinal) is not int or not 1 <= issue_ordinal <= 1000:
            raise ValueError("Invalid issue ordinal.")
        position = UUID(after) if after is not None else None
        self._authorize(actor, scope)
        page = self._repository.list_overrides(scope, issue_ordinal=issue_ordinal, after=after, limit=limit)
        if page is None or page.scope != scope or page.issue_ordinal != issue_ordinal:
            raise ValidationEvidenceError("validation_warning_not_found")
        keys = [UUID(item.override_id) for item in page.items]
        if (
            len(keys) > limit
            or keys != sorted(set(keys))
            or any(position is not None and key <= position for key in keys)
            or any(
                item.organization_id != scope.organization_id
                or item.workspace_id != scope.workspace_id
                or item.validation_run_id != scope.validation_run_id
                or item.dataset_version_id != page.dataset_version_id
                or item.issue_ordinal != issue_ordinal
                for item in page.items
            )
            or (page.next_after is not None and (len(keys) != limit or page.next_after != page.items[-1].override_id))
        ):
            raise ValidationEvidenceError("invalid_evidence_page")
        return page
