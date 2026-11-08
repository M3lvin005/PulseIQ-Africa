"""Authorized workspace discovery and persisted validation-run navigation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pulseiq.identity import (
    AuthenticatedActor,
    AuthorizationPolicy,
    AuthorizationRequest,
    AuthorizationService,
    Membership,
    MembershipStatus,
    Permission,
    ResourceScope,
)
from pulseiq.identity.authorization import ROLE_PERMISSIONS
from pulseiq.identity.ports import SessionStatusReader


class WorkspaceAccessError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__("Workspace access could not be completed.")
        self.code = code


@dataclass(frozen=True, slots=True)
class WorkspaceEntry:
    membership: Membership
    organization_name: str
    workspace_name: str


@dataclass(frozen=True, slots=True)
class WorkspacePage:
    entries: tuple[WorkspaceEntry, ...]
    next_after: str | None


@dataclass(frozen=True, slots=True)
class ValidationRunEntry:
    validation_run_id: str
    dataset_version_id: str
    completed_at: datetime
    row_count: int
    composite_score: float
    blocking_issue_count: int
    warning_issue_count: int
    dataset_id: str | None = None


@dataclass(frozen=True, slots=True)
class ValidationRunPage:
    organization_name: str
    workspace_name: str
    entries: tuple[ValidationRunEntry, ...]
    next_after: str | None


class WorkspaceDirectoryRepository(SessionStatusReader, Protocol):
    def list_workspaces(self, *, actor_id: str, after: str | None, limit: int) -> WorkspacePage: ...


class ValidationRunDirectoryRepository(Protocol):
    def list_runs(self, *, after: str | None, limit: int) -> ValidationRunPage: ...


class WorkspaceDirectoryService:
    def __init__(
        self,
        repository: WorkspaceDirectoryRepository,
        *,
        clock: Callable[[], datetime],
        policy: AuthorizationPolicy | None = None,
    ) -> None:
        self._repository, self._clock = repository, clock
        self._policy = policy or AuthorizationPolicy()

    def require_session(self, actor: AuthenticatedActor) -> None:
        now = self._clock()
        if (
            not actor.is_active_at(now)
            or self._repository.find_active_session(
                session_id=actor.session_id,
                actor_id=actor.actor_id,
                active_at=now,
            )
            is None
        ):
            raise WorkspaceAccessError("session_inactive")

    def list(self, actor: AuthenticatedActor, *, after: str | None = None, limit: int = 25) -> WorkspacePage:
        self.require_session(actor)
        if not 1 <= limit <= 50:
            raise ValueError("Invalid workspace page size.")
        page = self._repository.list_workspaces(actor_id=actor.actor_id, after=after, limit=limit)
        if len(page.entries) > limit or any(entry.membership.actor_id != actor.actor_id for entry in page.entries):
            raise WorkspaceAccessError("directory_scope_invalid")
        visible = tuple(entry for entry in page.entries if self.can(actor, entry.membership, Permission.WORKSPACE_VIEW))
        return WorkspacePage(visible, page.next_after)

    def can(self, actor: AuthenticatedActor, membership: Membership, permission: Permission) -> bool:
        return (
            membership.actor_id == actor.actor_id
            and membership.status is MembershipStatus.ACTIVE
            and (membership.role not in self._policy.mfa_required_roles or "mfa" in actor.authentication_methods)
            and permission in ROLE_PERMISSIONS[membership.role]
        )


class ValidationRunDirectoryService:
    def __init__(
        self,
        repository: ValidationRunDirectoryRepository,
        authorization: AuthorizationService,
        *,
        organization_id: str,
        workspace_id: str,
    ) -> None:
        self._repository, self._authorization = repository, authorization
        self._organization, self._workspace = organization_id, workspace_id

    def can_activate(self, actor: AuthenticatedActor, dataset_id: str) -> bool:
        UUID(dataset_id)
        return self._authorization.authorize(
            AuthorizationRequest(
                actor,
                Permission.DATASET_MANAGE,
                ResourceScope(self._organization, self._workspace, "dataset", dataset_id),
            )
        ).allowed

    def can_analyze(self, actor: AuthenticatedActor, dataset_id: str) -> bool:
        UUID(dataset_id)
        return self._authorization.authorize(
            AuthorizationRequest(
                actor,
                Permission.PORTFOLIO_ANALYZE,
                ResourceScope(self._organization, self._workspace, "dataset", dataset_id),
            )
        ).allowed

    def list(self, actor: AuthenticatedActor, *, after: str | None = None, limit: int = 25) -> ValidationRunPage:
        if not 1 <= limit <= 50:
            raise ValueError("Invalid run page size.")
        decision = self._authorization.authorize(
            AuthorizationRequest(
                actor,
                Permission.DATASET_VIEW,
                ResourceScope(self._organization, self._workspace, "workspace", self._workspace),
            )
        )
        if not decision.allowed:
            raise WorkspaceAccessError(decision.reason_code)
        return self._repository.list_runs(after=after, limit=limit)
