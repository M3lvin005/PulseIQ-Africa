from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from pulseiq.datasets import (
    AssessmentStatus,
    CapabilityAssessment,
    DatasetCapability,
    EvidenceScope,
    IssuePage,
    IssueSeverity,
    OverridePage,
    QualityDimension,
    QualityDimensionScore,
    QualityWarningOverride,
    ValidationEvidenceError,
    ValidationEvidenceService,
    ValidationIssue,
    ValidationIssueEvidence,
    ValidationRunEvidence,
)
from pulseiq.identity import (
    AuthenticatedActor,
    AuthorizationService,
    InMemoryMembershipRepository,
    InMemorySessionRepository,
    Membership,
    MembershipStatus,
    Role,
    SessionRecord,
    SessionStatus,
)

NOW = datetime(2026, 11, 2, tzinfo=UTC)
SCOPE = EvidenceScope(*(str(UUID(int=value)) for value in (1, 2, 3)))
VERSION = str(UUID(int=4))


def issue(ordinal: int) -> ValidationIssueEvidence:
    return ValidationIssueEvidence(
        ordinal,
        "quality/1",
        ValidationIssue(
            "duplicate_rows",
            IssueSeverity.WARN,
            QualityDimension.UNIQUENESS,
            "Duplicate rows.",
            "Review source.",
            (),
            override_allowed=True,
        ),
    )


class Repository:
    def __init__(self) -> None:
        self.run = run_evidence()
        self.calls = 0
        self.issue_page: IssuePage | None = IssuePage(SCOPE, VERSION, (issue(1),), None)
        self.history_page: OverridePage | None = OverridePage(SCOPE, VERSION, 1, (), None)

    def get_run(self, scope: EvidenceScope) -> ValidationRunEvidence | None:
        self.calls += 1
        return self.run

    def list_issues(self, scope: EvidenceScope, *, after: int, limit: int) -> IssuePage | None:
        self.calls += 1
        return self.issue_page

    def list_overrides(
        self, scope: EvidenceScope, *, issue_ordinal: int, after: str | None, limit: int
    ) -> OverridePage | None:
        self.calls += 1
        return self.history_page


def setup(
    role: Role = Role.ANALYST, *, active: bool = True
) -> tuple[AuthenticatedActor, ValidationEvidenceService, Repository]:
    actor = AuthenticatedActor("actor", "session", NOW - timedelta(minutes=1), NOW + timedelta(minutes=5), ("mfa",))
    sessions = InMemorySessionRepository(
        [
            SessionRecord(
                actor.session_id,
                actor.actor_id,
                actor.authenticated_at,
                actor.expires_at,
                SessionStatus.ACTIVE if active else SessionStatus.REVOKED,
                revoked_at=None if active else NOW,
            )
        ]
    )
    memberships = InMemoryMembershipRepository(
        [
            Membership(
                "membership", actor.actor_id, SCOPE.organization_id, SCOPE.workspace_id, role, MembershipStatus.ACTIVE
            )
        ]
    )
    repo = Repository()
    return actor, ValidationEvidenceService(repo, AuthorizationService(memberships, sessions, clock=lambda: NOW)), repo


@pytest.mark.parametrize("role,active", [(Role.READ_ONLY, True), (Role.ANALYST, False)])
def test_denied_before_any_evidence_lookup(role: Role, active: bool) -> None:
    actor, service, repo = setup(role, active=active)
    with pytest.raises(ValidationEvidenceError):
        service.issues(actor, SCOPE)
    with pytest.raises(ValidationEvidenceError):
        service.overrides(actor, SCOPE, issue_ordinal=1)
    assert repo.calls == 0


def test_exact_scope_and_live_membership_are_required() -> None:
    actor, service, repo = setup()
    with pytest.raises(ValidationEvidenceError):
        service.issues(actor, replace(SCOPE, workspace_id=str(UUID(int=99))))
    assert repo.calls == 0


def test_bounded_issue_page_preserves_evidence_and_continuation() -> None:
    actor, service, repo = setup()
    repo.issue_page = IssuePage(SCOPE, VERSION, (issue(2), issue(3)), 3)
    page = service.issues(actor, SCOPE, after=1, limit=2)
    assert page == repo.issue_page
    assert page.items[0].issue.message == "Duplicate rows."
    assert page.next_after == 3


@pytest.mark.parametrize(
    "items,next_after",
    [((issue(2), issue(1)), None), ((issue(1), issue(1)), None), ((issue(1),), 9), ((issue(1), issue(2)), None)],
)
def test_invalid_repository_pages_fail_closed(
    items: tuple[ValidationIssueEvidence, ...], next_after: int | None
) -> None:
    actor, service, repo = setup()
    repo.issue_page = IssuePage(SCOPE, VERSION, items, next_after)
    with pytest.raises(ValidationEvidenceError, match="evidence"):
        service.issues(actor, SCOPE, limit=1)


@pytest.mark.parametrize(
    "page", [None, IssuePage(replace(SCOPE, organization_id=str(UUID(int=99))), VERSION, (), None)]
)
def test_missing_or_foreign_run_has_no_evidence(page: IssuePage | None) -> None:
    actor, service, repo = setup()
    repo.issue_page = page
    with pytest.raises(ValidationEvidenceError) as error:
        service.issues(actor, SCOPE)
    assert error.value.code == "validation_run_not_found"


def override() -> QualityWarningOverride:
    return QualityWarningOverride(
        str(UUID(int=5)),
        SCOPE.organization_id,
        SCOPE.workspace_id,
        VERSION,
        SCOPE.validation_run_id,
        1,
        "duplicate_rows",
        "quality/1",
        "actor",
        NOW - timedelta(days=2),
        NOW - timedelta(days=1),
        str(UUID(int=6)),
        "Source owner acknowledged these rows.",
    )


def test_history_preserves_expired_acknowledgement_and_supports_paging() -> None:
    actor, service, repo = setup()
    item = override()
    repo.history_page = OverridePage(SCOPE, VERSION, 1, (item,), item.override_id)
    page = service.overrides(actor, SCOPE, issue_ordinal=1, limit=1)
    assert page.items == (item,)
    assert not page.items[0].is_active_at(NOW)
    repo.history_page = OverridePage(SCOPE, VERSION, 1, (), None)
    assert service.overrides(actor, SCOPE, issue_ordinal=1, after=item.override_id).items == ()


@pytest.mark.parametrize(
    "change", [{"workspace_id": str(UUID(int=99))}, {"dataset_version_id": str(UUID(int=99))}, {"issue_ordinal": 2}]
)
def test_foreign_history_rows_are_rejected(change: dict[str, object]) -> None:
    actor, service, repo = setup()
    repo.history_page = OverridePage(SCOPE, VERSION, 1, (replace(override(), **change),), None)
    with pytest.raises(ValidationEvidenceError) as error:
        service.overrides(actor, SCOPE, issue_ordinal=1)
    assert error.value.code == "invalid_evidence_page"


@pytest.mark.parametrize("limit", [0, 101, True])
def test_page_limit_validation_precedes_repository_access(limit: int) -> None:
    actor, service, repo = setup()
    with pytest.raises(ValueError):
        service.issues(actor, SCOPE, limit=limit)
    with pytest.raises(ValueError):
        service.overrides(actor, SCOPE, issue_ordinal=1, limit=limit)
    assert repo.calls == 0


@pytest.mark.parametrize("after", [-1, 1001, True])
def test_invalid_issue_positions_never_query_storage(after: int) -> None:
    actor, service, repo = setup()
    with pytest.raises(ValueError):
        service.issues(actor, SCOPE, after=after)
    assert repo.calls == 0


def test_repeated_or_backwards_issue_continuation_fails() -> None:
    actor, service, _repo = setup()
    with pytest.raises(ValidationEvidenceError) as error:
        service.issues(actor, SCOPE, after=1)
    assert error.value.code == "invalid_evidence_page"


@pytest.mark.parametrize("page", [None, OverridePage(SCOPE, VERSION, 2, (), None)])
def test_missing_or_wrong_issue_history_fails(page: OverridePage | None) -> None:
    actor, service, repo = setup()
    repo.history_page = page
    with pytest.raises(ValidationEvidenceError) as error:
        service.overrides(actor, SCOPE, issue_ordinal=1)
    assert error.value.code == "validation_warning_not_found"


def test_history_cannot_repeat_a_previous_page_or_invent_continuation() -> None:
    actor, service, repo = setup()
    item = override()
    repo.history_page = OverridePage(SCOPE, VERSION, 1, (item,), None)
    with pytest.raises(ValidationEvidenceError):
        service.overrides(actor, SCOPE, issue_ordinal=1, after=item.override_id)
    repo.history_page = OverridePage(SCOPE, VERSION, 1, (item,), str(UUID(int=999)))
    with pytest.raises(ValidationEvidenceError):
        service.overrides(actor, SCOPE, issue_ordinal=1, limit=1)


@pytest.mark.parametrize("ordinal", [0, 1001, True])
def test_invalid_history_issue_ordinal_never_queries_storage(ordinal: int) -> None:
    actor, service, repo = setup()
    with pytest.raises(ValueError):
        service.overrides(actor, SCOPE, issue_ordinal=ordinal)
    assert repo.calls == 0


def test_malformed_history_position_never_queries_storage() -> None:
    actor, service, repo = setup()
    with pytest.raises(ValueError):
        service.overrides(actor, SCOPE, issue_ordinal=1, after="untrusted position")
    assert repo.calls == 0


def run_evidence() -> ValidationRunEvidence:
    return ValidationRunEvidence(
        SCOPE,
        VERSION,
        str(UUID(int=5)),
        "quality/1",
        "definitions/1",
        "a" * 64,
        "b" * 64,
        20,
        5,
        NOW,
        tuple(QualityDimensionScore(value, 90) for value in QualityDimension),
        tuple(CapabilityAssessment(value, AssessmentStatus.READY) for value in DatasetCapability),
    )


def test_validation_details_preserve_scope_and_require_authorization() -> None:
    actor, service, repo = setup()
    assert service.details(actor, SCOPE) == repo.run
    repo.run = replace(repo.run, scope=replace(SCOPE, validation_run_id=str(UUID(int=90))))
    with pytest.raises(ValidationEvidenceError, match="could not be read"):
        service.details(actor, SCOPE)
    actor, service, repo = setup(active=False)
    with pytest.raises(ValidationEvidenceError):
        service.details(actor, SCOPE)
    assert repo.calls == 0
    assert not service.can_acknowledge(actor, SCOPE)


@pytest.mark.parametrize(
    "changes",
    [
        {"dimensions": ()},
        {"capabilities": ()},
        {"artifact_sha256": "invalid"},
        {"row_count": 0},
        {"completed_at": NOW.replace(tzinfo=None)},
        {"definition_version": ""},
    ],
)
def test_validation_details_reject_incomplete_or_invalid_provenance(changes: dict) -> None:
    with pytest.raises(ValueError):
        replace(run_evidence(), **changes)
