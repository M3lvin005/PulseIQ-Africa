"""Saved case lifecycle, independence and current-permission acceptance."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from pulseiq.audit import AuditEvent
from pulseiq.cases import (
    CaseAction,
    CaseDisposition,
    CaseError,
    CaseScope,
    CaseStatus,
    ChangeSavedCase,
    CreateSavedCase,
    SavedCase,
    SavedCaseService,
)
from pulseiq.datasets import (
    AssessmentStatus,
    CapabilityAssessment,
    DatasetCapability,
    EvidenceScope,
    IssuePage,
    IssueSeverity,
    QualityDimension,
    QualityDimensionScore,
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

NOW = datetime(2026, 11, 3, 12, tzinfo=UTC)
SCOPE = CaseScope(str(UUID(int=1)), str(UUID(int=2)))
RUN = str(UUID(int=3))


class Evidence:
    def get_run(self, scope: EvidenceScope) -> ValidationRunEvidence:
        return ValidationRunEvidence(
            scope,
            str(UUID(int=4)),
            str(UUID(int=5)),
            "policy/1",
            "quality/1",
            "a" * 64,
            "b" * 64,
            10,
            2,
            NOW - timedelta(minutes=1),
            tuple(QualityDimensionScore(dimension, 100) for dimension in QualityDimension),
            tuple(CapabilityAssessment(capability, AssessmentStatus.READY, ()) for capability in DatasetCapability),
        )

    def list_issues(self, scope: EvidenceScope, *, after: int, limit: int) -> IssuePage:
        item = ValidationIssueEvidence(
            1,
            "quality/1",
            ValidationIssue(
                "duplicate_rows",
                IssueSeverity.WARN,
                QualityDimension.UNIQUENESS,
                "Duplicate rows.",
                "Review the source.",
                (),
            ),
        )
        return IssuePage(scope, str(UUID(int=4)), (item,) if after == 0 else (), None)

    def list_overrides(self, *args: object, **kwargs: object) -> None:
        return None


class Store:
    def __init__(self) -> None:
        self.cases: dict[str, SavedCase] = {}
        self.requests: dict[str, SavedCase] = {}
        self.audit: list[AuditEvent] = []
        self.fail_audit = False

    def get(self, scope: CaseScope, case_id: str) -> SavedCase | None:
        case = self.cases.get(case_id)
        return case if case is not None and case.scope == scope else None

    def replay(self, scope: CaseScope, request_id: str, actor_id: str, command_sha256: str) -> SavedCase | None:
        case = self.requests.get(request_id)
        if case is None or case.scope != scope:
            return None
        if case.current.actor_id != actor_id or case.current.command_sha256 != command_sha256:
            raise CaseError("case_request_conflict")
        return case

    def commit(
        self, case: SavedCase, audit: AuditEvent, *, actor: AuthenticatedActor, expected_revision: int
    ) -> SavedCase:
        current = self.get(case.scope, case.case_id)
        if (current.current.revision if current else 0) != expected_revision:
            raise CaseError("case_revision_conflict")
        if self.fail_audit:
            raise RuntimeError("Audit sink failed")
        self.cases[case.case_id] = case
        self.requests[case.current.request_id] = case
        self.audit.append(audit)
        return case


class Harness:
    def __init__(self) -> None:
        self.store = Store()
        self.actors: dict[Role, AuthenticatedActor] = {}
        memberships = []
        sessions = []
        for index, role in enumerate(Role, start=10):
            actor = AuthenticatedActor(
                str(UUID(int=index)),
                str(UUID(int=index + 100)),
                NOW - timedelta(minutes=5),
                NOW + timedelta(hours=1),
                ("federated", "mfa"),
            )
            self.actors[role] = actor
            memberships.append(
                Membership(
                    str(UUID(int=index + 200)),
                    actor.actor_id,
                    SCOPE.organization_id,
                    SCOPE.workspace_id,
                    role,
                    MembershipStatus.ACTIVE,
                )
            )
            sessions.append(
                SessionRecord(
                    actor.session_id, actor.actor_id, actor.authenticated_at, actor.expires_at, SessionStatus.ACTIVE
                )
            )
        self.members = InMemoryMembershipRepository(memberships)
        self.sessions = InMemorySessionRepository(sessions)
        self.auth = AuthorizationService(self.members, self.sessions, clock=lambda: NOW)
        self.service = SavedCaseService(
            self.store, self.auth, self.members, ValidationEvidenceService(Evidence(), self.auth), clock=lambda: NOW
        )

    def create(self) -> SavedCase:
        return self.service.create(
            CreateSavedCase(
                self.actors[Role.ANALYST],
                SCOPE,
                RUN,
                1,
                "Review the duplicate rows with the source owner.",
                str(uuid4()),
            )
        )

    def change(self, case: SavedCase, action: CaseAction, role: Role, **kwargs: object) -> SavedCase:
        command = ChangeSavedCase(
            self.actors[role],
            SCOPE,
            case.case_id,
            case.current.revision,
            action,
            "Recorded the follow-up action with source context.",
            str(uuid4()),
        )
        return self.service.change(replace(command, **kwargs))  # type: ignore[arg-type]


def test_saved_case_assign_start_independent_resolve_and_reopen_preserves_evidence() -> None:
    harness = Harness()
    case = harness.create()
    assigned = harness.change(
        case, CaseAction.ASSIGN, Role.RISK_REVIEWER, owner_actor_id=harness.actors[Role.DATA_STEWARD].actor_id
    )
    started = harness.change(assigned, CaseAction.START, Role.DATA_STEWARD)
    resolved = harness.change(
        started, CaseAction.RESOLVE, Role.APPROVER, disposition=CaseDisposition.DATA_CORRECTION_REQUESTED
    )
    assert resolved.current.status is CaseStatus.RESOLVED
    assert resolved.evidence_json == case.evidence_json
    assert resolved.events[:3] == started.events
    reopened = harness.change(resolved, CaseAction.REOPEN, Role.ANALYST)
    assert reopened.current.status is CaseStatus.OPEN
    assert reopened.current.disposition is None
    assert len(harness.store.audit) == 5
    assert harness.service.get(harness.actors[Role.AUDITOR], SCOPE, case.case_id) == reopened


def test_request_replay_is_bound_to_actor_body_and_original_response_revision() -> None:
    harness = Harness()
    command = CreateSavedCase(
        harness.actors[Role.ANALYST], SCOPE, RUN, 1, "Inspect immutable source evidence.", str(uuid4())
    )
    case = harness.service.create(command)
    started = harness.change(case, CaseAction.START, Role.ANALYST)
    assert harness.service.create(command) == case
    assert harness.store.cases[case.case_id] == started
    with pytest.raises(CaseError) as conflict:
        harness.service.create(replace(command, reason="Different reason under the same request key."))
    assert conflict.value.code == "case_request_conflict"
    assert len(harness.store.audit) == 2


def test_creator_and_working_reviewer_cannot_resolve_and_notes_do_not_clear_findings() -> None:
    harness = Harness()
    case = harness.service.create(
        CreateSavedCase(
            harness.actors[Role.RISK_REVIEWER],
            SCOPE,
            RUN,
            1,
            "Investigate the immutable warning evidence.",
            str(uuid4()),
        )
    )
    started = harness.change(case, CaseAction.START, Role.RISK_REVIEWER)
    with pytest.raises(CaseError) as denied:
        harness.change(started, CaseAction.RESOLVE, Role.RISK_REVIEWER, disposition=CaseDisposition.NO_ACTION_REQUIRED)
    assert denied.value.code == "independent_case_review_required"
    note = harness.change(started, CaseAction.NOTE, Role.DATA_STEWARD)
    assert note.current.status is CaseStatus.IN_PROGRESS
    assert note.evidence_sha256 == case.evidence_sha256


@pytest.mark.parametrize("role", [Role.ADMIN, Role.APPROVER, Role.AUDITOR, Role.READ_ONLY])
def test_create_requires_specific_permission_even_for_admins(role: Role) -> None:
    harness = Harness()
    with pytest.raises(CaseError) as denied:
        harness.service.create(
            CreateSavedCase(harness.actors[role], SCOPE, RUN, 1, "Attempt unauthorized case creation.", str(uuid4()))
        )
    assert denied.value.code == "case_access_denied"
    assert not harness.store.cases


def test_revision_conflict_restricted_notes_invalid_owner_and_audit_failure_leave_state_unchanged() -> None:
    harness = Harness()
    case = harness.create()
    command = ChangeSavedCase(
        harness.actors[Role.ANALYST],
        SCOPE,
        case.case_id,
        9,
        CaseAction.NOTE,
        "A concurrent update must not overwrite another reviewer.",
        str(uuid4()),
    )
    with pytest.raises(CaseError) as stale:
        harness.service.change(command)
    assert stale.value.code == "case_revision_conflict"
    with pytest.raises(CaseError) as private:
        harness.service.change(replace(command, expected_revision=1, reason="Contact person@example.com for evidence."))
    assert private.value.code == "restricted_case_reason"
    with pytest.raises(CaseError) as owner:
        harness.change(
            case, CaseAction.ASSIGN, Role.RISK_REVIEWER, owner_actor_id=harness.actors[Role.READ_ONLY].actor_id
        )
    assert owner.value.code == "case_owner_ineligible"
    harness.store.fail_audit = True
    with pytest.raises(RuntimeError, match="Audit sink"):
        harness.change(case, CaseAction.START, Role.ANALYST)
    assert harness.store.cases[case.case_id] == case
    assert len(harness.store.audit) == 1


@pytest.mark.parametrize(
    "change,code",
    [
        ({"reason": "short"}, "invalid_case_reason"),
        ({"action": CaseAction.CREATED}, "invalid_case_action"),
        ({"owner_actor_id": str(UUID(int=99))}, "invalid_case_assignment"),
        ({"disposition": CaseDisposition.NO_ACTION_REQUIRED}, "invalid_case_disposition"),
        ({"expected_revision": True}, "invalid_case_action"),
        ({"action": CaseAction.REOPEN}, "invalid_case_transition"),
    ],
)
def test_malformed_or_inapplicable_actions_are_rejected(change: dict[str, object], code: str) -> None:
    harness = Harness()
    case = harness.create()
    command = ChangeSavedCase(
        harness.actors[Role.ANALYST],
        SCOPE,
        case.case_id,
        1,
        CaseAction.NOTE,
        "Keep the evidence unchanged during this review.",
        str(uuid4()),
    )
    with pytest.raises(CaseError) as error:
        harness.service.change(replace(command, **change))  # type: ignore[arg-type]
    assert error.value.code == code
    assert harness.store.cases[case.case_id] == case


def test_revoked_session_cannot_read_or_replay_a_previously_created_case() -> None:
    harness = Harness()
    command = CreateSavedCase(
        harness.actors[Role.ANALYST], SCOPE, RUN, 1, "Inspect immutable source evidence.", str(uuid4())
    )
    case = harness.service.create(command)
    actor = command.actor
    session = harness.sessions.find_active_session(session_id=actor.session_id, actor_id=actor.actor_id, active_at=NOW)
    assert session is not None
    harness.sessions.save_session_revocation(
        replace(session, status=SessionStatus.REVOKED, revision=2, revoked_at=NOW),
        replace(harness.store.audit[0], target_id=actor.session_id),
        expected_revision=1,
    )
    with pytest.raises(CaseError) as denied:
        harness.service.get(actor, SCOPE, case.case_id)
    assert denied.value.code == "case_access_denied"
    with pytest.raises(CaseError):
        harness.service.create(command)


def test_missing_issue_missing_case_and_wrong_owner_start_are_unavailable() -> None:
    harness = Harness()
    with pytest.raises(CaseError) as missing:
        harness.service.create(
            CreateSavedCase(
                harness.actors[Role.ANALYST], SCOPE, RUN, 2, "Investigate a nonexistent validation issue.", str(uuid4())
            )
        )
    assert missing.value.code == "case_issue_not_found"
    with pytest.raises(CaseError) as absent:
        harness.service.get(harness.actors[Role.ANALYST], SCOPE, str(uuid4()))
    assert absent.value.code == "case_not_found"
    case = harness.create()
    with pytest.raises(CaseError) as wrong:
        harness.change(case, CaseAction.START, Role.DATA_STEWARD)
    assert wrong.value.code == "case_owner_start_required"


def test_resolution_requires_started_work_and_disposition_and_resolved_work_requires_reopening() -> None:
    harness = Harness()
    case = harness.create()
    with pytest.raises(CaseError) as not_started:
        harness.change(case, CaseAction.RESOLVE, Role.APPROVER, disposition=CaseDisposition.NO_ACTION_REQUIRED)
    assert not_started.value.code == "case_resolution_incomplete"
    started = harness.change(case, CaseAction.START, Role.ANALYST)
    with pytest.raises(CaseError) as missing:
        harness.change(started, CaseAction.RESOLVE, Role.APPROVER)
    assert missing.value.code == "case_resolution_incomplete"
    resolved = harness.change(
        started, CaseAction.RESOLVE, Role.APPROVER, disposition=CaseDisposition.FOLLOW_UP_COMPLETED
    )
    with pytest.raises(CaseError) as closed:
        harness.change(resolved, CaseAction.NOTE, Role.ANALYST)
    assert closed.value.code == "invalid_case_transition"


def test_create_issue_bounds_owner_permission_and_timezone_are_checked() -> None:
    harness = Harness()
    base = CreateSavedCase(
        harness.actors[Role.ANALYST], SCOPE, RUN, 1, "Inspect source validation evidence.", str(uuid4())
    )
    with pytest.raises(CaseError) as bounds:
        harness.service.create(replace(base, issue_ordinal=0))
    assert bounds.value.code == "invalid_case_issue"
    with pytest.raises(CaseError) as assignment:
        harness.service.create(replace(base, owner_actor_id=harness.actors[Role.DATA_STEWARD].actor_id))
    assert assignment.value.code == "case_access_denied"
    harness.service._clock = lambda: NOW.replace(tzinfo=None)
    with pytest.raises(CaseError) as invalid_time:
        harness.service.create(base)
    assert invalid_time.value.code == "invalid_case_time"
