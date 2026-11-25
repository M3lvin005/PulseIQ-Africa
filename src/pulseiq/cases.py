"""Authorized saved cases anchored to immutable validation evidence.

Anonymous investigation downloads are never implicitly promoted into verified
team history. This separate workflow creates its evidence from stored runs.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

import pandas as pd

from .audit import AuditEvent
from .datasets.evidence import EvidenceScope, ValidationEvidenceService
from .identity import AuthenticatedActor, AuthorizationRequest, AuthorizationService, Permission, ResourceScope
from .identity.authorization import ROLE_PERMISSIONS
from .identity.ports import MembershipReader
from .privacy import assess_tabular_privacy


class CaseError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("Saved case operation could not be completed.")


class CaseAction(StrEnum):
    CREATED = "created"
    NOTE = "note"
    ASSIGN = "assign"
    START = "start"
    RESOLVE = "resolve"
    REOPEN = "reopen"


class CaseStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"


class CaseDisposition(StrEnum):
    FOLLOW_UP_COMPLETED = "follow_up_completed"
    DATA_CORRECTION_REQUESTED = "data_correction_requested"
    NO_ACTION_REQUIRED = "no_action_required"


@dataclass(frozen=True, slots=True)
class CaseScope:
    organization_id: str
    workspace_id: str

    def __post_init__(self) -> None:
        UUID(self.organization_id)
        UUID(self.workspace_id)


@dataclass(frozen=True, slots=True)
class CaseEvent:
    revision: int
    action: CaseAction
    actor_id: str
    occurred_at: datetime
    reason: str
    owner_actor_id: str
    due_date: date | None
    status: CaseStatus
    disposition: CaseDisposition | None
    request_id: str
    command_sha256: str
    audit_event_id: str


@dataclass(frozen=True, slots=True)
class SavedCase:
    case_id: str
    scope: CaseScope
    validation_run_id: str
    issue_ordinal: int
    created_by: str
    created_at: datetime
    evidence_json: str
    evidence_sha256: str
    events: tuple[CaseEvent, ...]

    @property
    def current(self) -> CaseEvent:
        return self.events[-1]


@dataclass(frozen=True, slots=True)
class CreateSavedCase:
    actor: AuthenticatedActor
    scope: CaseScope
    validation_run_id: str
    issue_ordinal: int
    reason: str
    request_id: str
    owner_actor_id: str | None = None
    due_date: date | None = None


@dataclass(frozen=True, slots=True)
class ChangeSavedCase:
    actor: AuthenticatedActor
    scope: CaseScope
    case_id: str
    expected_revision: int
    action: CaseAction
    reason: str
    request_id: str
    owner_actor_id: str | None = None
    due_date: date | None = None
    disposition: CaseDisposition | None = None


class CaseRepository(Protocol):
    def get(self, scope: CaseScope, case_id: str) -> SavedCase | None: ...

    def replay(self, scope: CaseScope, request_id: str, actor_id: str, command_sha256: str) -> SavedCase | None: ...

    def commit(
        self, case: SavedCase, audit: AuditEvent, *, actor: AuthenticatedActor, expected_revision: int
    ) -> SavedCase: ...


@dataclass(frozen=True, slots=True)
class CaseListEntry:
    scope: CaseScope
    case_id: str
    created_at: datetime
    validation_run_id: str
    issue_ordinal: int
    revision: int
    status: CaseStatus
    owner_actor_id: str
    owner_label: str
    due_date: date | None
    finding: str = "Validation finding"


@dataclass(frozen=True, slots=True)
class CaseAssignee:
    scope: CaseScope
    actor_id: str
    label: str
    role: str


@dataclass(frozen=True, slots=True)
class CaseFilters:
    """Workspace-local directory filters; due dates use the server's UTC day."""

    query: str = ""
    owner: str = "all"
    status: str = "all"
    due: str = "all"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.query, str)
            or len(self.query) > 120
            or any(ord(c) < 32 for c in self.query)
            or self.owner not in {"all", "mine"}
            or self.status not in {"all", "active", "open", "in_progress", "resolved"}
            or self.due not in {"all", "overdue", "today", "week", "undated"}
        ):
            raise CaseError("invalid_case_filter")


class CaseSearchRepository(Protocol):
    def search_cases(
        self, scope: CaseScope, *, filters: CaseFilters, actor_id: str, today: date, after: str | None, limit: int
    ) -> tuple[CaseListEntry, ...]: ...


class CaseDirectoryRepository(Protocol):
    def list_cases(self, scope: CaseScope, *, after: str | None, limit: int) -> tuple[CaseListEntry, ...]: ...
    def assignees(self, scope: CaseScope, *, after: str | None, limit: int) -> tuple[CaseAssignee, ...]: ...
    def labels(self, scope: CaseScope, actor_ids: tuple[str, ...]) -> dict[str, str]: ...


def case_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=lambda item: item.isoformat())


def _digest(value: object) -> str:
    return hashlib.sha256(case_json(value).encode()).hexdigest()


class SavedCaseService:
    def __init__(
        self,
        repository: CaseRepository,
        authorization: AuthorizationService,
        memberships: MembershipReader,
        evidence: ValidationEvidenceService,
        *,
        clock: Callable[[], datetime],
        directory: CaseDirectoryRepository | None = None,
        search_directory: CaseSearchRepository | None = None,
    ) -> None:
        self._repository = repository
        self._authorization = authorization
        self._memberships = memberships
        self._evidence = evidence
        self._clock = clock
        self._directory = directory
        self._search_directory = search_directory

    def can(self, actor: AuthenticatedActor, scope: CaseScope, permission: Permission) -> bool:
        return self._authorization.authorize(
            AuthorizationRequest(
                actor, permission, ResourceScope(scope.organization_id, scope.workspace_id, "saved_case", "workspace")
            )
        ).allowed

    def source_summary(
        self, actor: AuthenticatedActor, scope: CaseScope, run_id: str, ordinal: int
    ) -> dict[str, str | int]:
        self._authorize(actor, scope, Permission.CASE_CREATE)
        UUID(run_id)
        if type(ordinal) is not int or not 1 <= ordinal <= 1000:
            raise CaseError("invalid_case_issue")
        evidence_scope = EvidenceScope(scope.organization_id, scope.workspace_id, run_id)
        details = self._evidence.details(actor, evidence_scope)
        issues = self._evidence.issues(actor, evidence_scope, after=ordinal - 1, limit=1)
        if (
            not issues.items
            or issues.items[0].issue_ordinal != ordinal
            or issues.dataset_version_id != details.dataset_version_id
        ):
            raise CaseError("case_issue_not_found")
        return {"run": run_id, "issue": ordinal, "message": issues.items[0].issue.message}

    def actions(self, actor: AuthenticatedActor, case: SavedCase) -> tuple[CaseAction, ...]:
        self._authorize(actor, case.scope, Permission.CASE_VIEW)
        result: list[CaseAction] = []
        if case.current.status is CaseStatus.RESOLVED:
            return (CaseAction.REOPEN,) if self.can(actor, case.scope, Permission.CASE_ACT) else ()
        if self.can(actor, case.scope, Permission.CASE_ACT):
            result.append(CaseAction.NOTE)
            if case.current.status is CaseStatus.OPEN and case.current.owner_actor_id == actor.actor_id:
                result.append(CaseAction.START)
        if self.can(actor, case.scope, Permission.CASE_ASSIGN):
            result.append(CaseAction.ASSIGN)
        involved = {case.created_by, case.current.owner_actor_id}
        involved.update(
            event.actor_id
            for event in case.events
            if event.action in {CaseAction.NOTE, CaseAction.START, CaseAction.REOPEN}
        )
        if (
            case.current.status is CaseStatus.IN_PROGRESS
            and actor.actor_id not in involved
            and self.can(actor, case.scope, Permission.CASE_RESOLVE)
        ):
            result.append(CaseAction.RESOLVE)
        return tuple(result)

    def list_cases(
        self, actor: AuthenticatedActor, scope: CaseScope, *, after: str | None = None, limit: int = 25
    ) -> tuple[CaseListEntry, ...]:
        self._authorize(actor, scope, Permission.CASE_VIEW)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise CaseError("invalid_case_page")
        if self._directory is None:
            raise CaseError("case_service_unavailable")
        page = self._directory.list_cases(scope, after=after, limit=limit)
        if len(page) > limit or any(item.scope != scope for item in page):
            raise CaseError("invalid_case_page")
        return page

    def search_cases(
        self,
        actor: AuthenticatedActor,
        scope: CaseScope,
        *,
        filters: CaseFilters,
        after: str | None = None,
        limit: int = 25,
    ) -> tuple[CaseListEntry, ...]:
        self._authorize(actor, scope, Permission.CASE_VIEW)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise CaseError("invalid_case_page")
        if self._search_directory is None:
            raise CaseError("case_service_unavailable")
        page = self._search_directory.search_cases(
            scope,
            filters=filters,
            actor_id=actor.actor_id,
            today=self._now().astimezone(UTC).date(),
            after=after,
            limit=limit,
        )
        if len(page) > limit or any(item.scope != scope for item in page):
            raise CaseError("invalid_case_page")
        return page

    def assignees(
        self, actor: AuthenticatedActor, scope: CaseScope, *, after: str | None = None, limit: int = 25
    ) -> tuple[CaseAssignee, ...]:
        self._authorize(actor, scope, Permission.CASE_ASSIGN)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise CaseError("invalid_case_page")
        if self._directory is None:
            raise CaseError("case_service_unavailable")
        page = self._directory.assignees(scope, after=after, limit=limit)
        if len(page) > limit or any(item.scope != scope for item in page):
            raise CaseError("invalid_case_page")
        return page

    def labels(self, actor: AuthenticatedActor, case: SavedCase) -> dict[str, str]:
        self._authorize(actor, case.scope, Permission.CASE_VIEW)
        if self._directory is None:
            raise CaseError("case_service_unavailable")
        actor_ids = tuple(
            sorted(
                {
                    case.created_by,
                    case.current.owner_actor_id,
                    *(event.actor_id for event in case.events),
                    *(event.owner_actor_id for event in case.events),
                }
            )
        )
        labels = self._directory.labels(case.scope, actor_ids)
        if any(actor_id not in actor_ids for actor_id in labels):
            raise CaseError("invalid_case_page")
        return labels

    def _authorize(self, actor: AuthenticatedActor, scope: CaseScope, permission: Permission) -> None:
        if not self._authorization.authorize(
            AuthorizationRequest(
                actor, permission, ResourceScope(scope.organization_id, scope.workspace_id, "saved_case", "workspace")
            )
        ).allowed:
            raise CaseError("case_access_denied")

    def _owner(self, scope: CaseScope, actor_id: str) -> None:
        UUID(actor_id)
        member = self._memberships.find_active(
            actor_id=actor_id, organization_id=scope.organization_id, workspace_id=scope.workspace_id
        )
        if member is None or Permission.CASE_ACT not in ROLE_PERMISSIONS[member.role]:
            raise CaseError("case_owner_ineligible")

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise CaseError("invalid_case_time")
        return now

    def _replay(self, scope: CaseScope, request_id: str, actor_id: str, digest: str) -> SavedCase | None:
        case = self._repository.replay(scope, request_id, actor_id, digest)
        if case is not None and (
            case.scope != scope
            or case.current.request_id != request_id
            or case.current.actor_id != actor_id
            or case.current.command_sha256 != digest
        ):
            raise CaseError("invalid_case_history")
        return case

    @staticmethod
    def _reason(reason: str) -> str:
        if reason != reason.strip() or not 10 <= len(reason) <= 1000 or any(ord(char) < 32 for char in reason):
            raise CaseError("invalid_case_reason")
        if assess_tabular_privacy(pd.DataFrame({"note": [reason]})).restricted:
            raise CaseError("restricted_case_reason")
        return reason

    def get(self, actor: AuthenticatedActor, scope: CaseScope, case_id: str) -> SavedCase:
        self._authorize(actor, scope, Permission.CASE_VIEW)
        UUID(case_id)
        case = self._repository.get(scope, case_id)
        if case is None or case.scope != scope or case.case_id != case_id:
            raise CaseError("case_not_found")
        return case

    def create(self, command: CreateSavedCase) -> SavedCase:
        self._authorize(command.actor, command.scope, Permission.CASE_CREATE)
        self._reason(command.reason)
        UUID(command.request_id)
        UUID(command.validation_run_id)
        if type(command.issue_ordinal) is not int or not 1 <= command.issue_ordinal <= 1000:
            raise CaseError("invalid_case_issue")
        owner = command.owner_actor_id or command.actor.actor_id
        if owner != command.actor.actor_id:
            self._authorize(command.actor, command.scope, Permission.CASE_ASSIGN)
        digest = _digest({**asdict(command), "actor": command.actor.actor_id})
        previous = self._replay(command.scope, command.request_id, command.actor.actor_id, digest)
        if previous is not None:
            return previous
        self._owner(command.scope, owner)
        evidence_scope = EvidenceScope(
            command.scope.organization_id, command.scope.workspace_id, command.validation_run_id
        )
        details = self._evidence.details(command.actor, evidence_scope)
        issues = self._evidence.issues(command.actor, evidence_scope, after=command.issue_ordinal - 1, limit=1)
        if (
            not issues.items
            or issues.items[0].issue_ordinal != command.issue_ordinal
            or issues.dataset_version_id != details.dataset_version_id
        ):
            raise CaseError("case_issue_not_found")
        snapshot = case_json({"run": asdict(details), "issue": asdict(issues.items[0])})
        if len(snapshot.encode()) > 65536:
            raise CaseError("case_evidence_too_large")
        now = self._now()
        if now < details.completed_at:
            raise CaseError("invalid_case_time")
        event = CaseEvent(
            1,
            CaseAction.CREATED,
            command.actor.actor_id,
            now,
            command.reason,
            owner,
            command.due_date,
            CaseStatus.OPEN,
            None,
            command.request_id,
            digest,
            str(uuid4()),
        )
        case = SavedCase(
            str(uuid4()),
            command.scope,
            command.validation_run_id,
            command.issue_ordinal,
            command.actor.actor_id,
            now,
            snapshot,
            hashlib.sha256(snapshot.encode()).hexdigest(),
            (event,),
        )
        return self._commit(case, command.actor, expected_revision=0)

    def change(self, command: ChangeSavedCase) -> SavedCase:
        if not isinstance(command.action, CaseAction) or (
            command.disposition is not None and not isinstance(command.disposition, CaseDisposition)
        ):
            raise CaseError("invalid_case_action")
        permission = {CaseAction.ASSIGN: Permission.CASE_ASSIGN, CaseAction.RESOLVE: Permission.CASE_RESOLVE}.get(
            command.action, Permission.CASE_ACT
        )
        self._authorize(command.actor, command.scope, permission)
        self._reason(command.reason)
        UUID(command.request_id)
        UUID(command.case_id)
        if command.action is CaseAction.CREATED or type(command.expected_revision) is not int:
            raise CaseError("invalid_case_action")
        if command.action is not CaseAction.ASSIGN and (
            command.owner_actor_id is not None or command.due_date is not None
        ):
            raise CaseError("invalid_case_assignment")
        if command.action is not CaseAction.RESOLVE and command.disposition is not None:
            raise CaseError("invalid_case_disposition")
        digest = _digest({**asdict(command), "actor": command.actor.actor_id})
        replay = self._replay(command.scope, command.request_id, command.actor.actor_id, digest)
        if replay is not None:
            return replay
        case = self.get(command.actor, command.scope, command.case_id)
        current = case.current
        if current.revision != command.expected_revision:
            raise CaseError("case_revision_conflict")
        if current.revision >= 2000:
            raise CaseError("case_history_limit")
        if (current.status is CaseStatus.RESOLVED) != (command.action is CaseAction.REOPEN):
            raise CaseError("invalid_case_transition")
        owner, due, status = current.owner_actor_id, current.due_date, current.status
        if command.action is CaseAction.ASSIGN:
            if command.owner_actor_id is None:
                raise CaseError("case_owner_required")
            owner, due = command.owner_actor_id, command.due_date
        elif command.action is CaseAction.START:
            if current.status is not CaseStatus.OPEN or current.owner_actor_id != command.actor.actor_id:
                raise CaseError("case_owner_start_required")
            status = CaseStatus.IN_PROGRESS
        elif command.action is CaseAction.RESOLVE:
            participants = {case.created_by, current.owner_actor_id}
            participants.update(
                event.actor_id
                for event in case.events
                if event.action in {CaseAction.NOTE, CaseAction.START, CaseAction.REOPEN}
            )
            if command.actor.actor_id in participants:
                raise CaseError("independent_case_review_required")
            if current.status is not CaseStatus.IN_PROGRESS or command.disposition is None:
                raise CaseError("case_resolution_incomplete")
            status = CaseStatus.RESOLVED
        elif command.action is CaseAction.REOPEN:
            owner, due, status = command.actor.actor_id, None, CaseStatus.OPEN
        self._owner(command.scope, owner)
        now = self._now()
        if now < current.occurred_at:
            raise CaseError("invalid_case_time")
        event = CaseEvent(
            current.revision + 1,
            command.action,
            command.actor.actor_id,
            now,
            command.reason,
            owner,
            due,
            status,
            command.disposition,
            command.request_id,
            digest,
            str(uuid4()),
        )
        updated = SavedCase(
            case.case_id,
            case.scope,
            case.validation_run_id,
            case.issue_ordinal,
            case.created_by,
            case.created_at,
            case.evidence_json,
            case.evidence_sha256,
            (*case.events, event),
        )
        return self._commit(updated, command.actor, expected_revision=current.revision)

    def _commit(self, case: SavedCase, actor: AuthenticatedActor, *, expected_revision: int) -> SavedCase:
        event = case.current
        before = asdict(case)
        before["events"] = before["events"][:-1]
        audit = AuditEvent(
            event.audit_event_id,
            event.occurred_at,
            case.scope.organization_id,
            case.scope.workspace_id,
            actor.actor_id,
            f"case.{event.action.value}",
            "saved_case",
            case.case_id,
            event.request_id,
            "Saved case event committed with immutable validation evidence.",
            f"sha256:{_digest(before)}",
            f"sha256:{_digest(asdict(case))}",
        )
        return self._repository.commit(case, audit, actor=actor, expected_revision=expected_revision)
