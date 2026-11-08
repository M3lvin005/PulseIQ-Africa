"""Authorized activation commands executed in one repository transaction.

The transaction port must lock the dataset pointer and recheck current access.
No in-memory implementation of this port is advertised as durable storage.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from pulseiq.audit import AuditEvent
from pulseiq.identity import AuthenticatedActor, AuthorizationRequest, AuthorizationService, Permission, ResourceScope

from .activation import ActivationEligibility, evaluate_activation
from .contracts import DatasetCapability
from .quality_overrides import QualityWarningOverride
from .upload_contracts import DatasetVersionStatus
from .validation import ValidationRun


class ActivationError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("Dataset activation could not be completed.")


@dataclass(frozen=True, slots=True)
class ActivationScope:
    organization_id: str
    workspace_id: str
    dataset_id: str

    def __post_init__(self) -> None:
        for value in (self.organization_id, self.workspace_id, self.dataset_id):
            if str(UUID(value)) != value:
                raise ValueError("Activation scope must use canonical UUIDs.")


@dataclass(frozen=True, slots=True)
class ActivationSource:
    dataset_id: str
    run: ValidationRun
    current_status: DatasetVersionStatus


@dataclass(frozen=True, slots=True)
class ActivateDataset:
    actor: AuthenticatedActor
    scope: ActivationScope
    validation_run_id: str
    dataset_version_id: str
    mapping_version_id: str
    artifact_sha256: str
    schema_fingerprint: str
    capabilities: tuple[DatasetCapability, ...]
    expected_revision: int
    request_id: str
    reason: str

    def __post_init__(self) -> None:
        for value in (self.validation_run_id, self.dataset_version_id, self.mapping_version_id, self.request_id):
            if str(UUID(value)) != value:
                raise ValueError("Activation identifiers must use canonical UUIDs.")
        if any(
            re.fullmatch(r"[0-9a-f]{64}", value) is None for value in (self.artifact_sha256, self.schema_fingerprint)
        ):
            raise ValueError("Activation lineage must use SHA-256 hex digests.")
        if type(self.expected_revision) is not int or not 0 <= self.expected_revision < 2**63 - 1:
            raise ValueError("Activation revision must be a bounded non-negative integer.")
        if (
            not self.capabilities
            or len(set(self.capabilities)) != len(self.capabilities)
            or any(
                not isinstance(item, DatasetCapability) or item is DatasetCapability.QUALITY_REVIEW
                for item in self.capabilities
            )
        ):
            raise ValueError("Select distinct analytical capabilities.")
        if (
            self.reason != self.reason.strip()
            or not 10 <= len(self.reason) <= 1000
            or any(ord(character) < 32 or ord(character) == 127 for character in self.reason)
        ):
            raise ValueError("Record a single-line activation reason of 10-1,000 characters.")

    @property
    def command_sha256(self) -> str:
        # Session IDs are deliberately excluded: the same verified actor may retry
        # a lost response after signing in again. Role/access are checked anew.
        return _hash(
            {
                "command_version": "activate-dataset/1",
                "actor_id": self.actor.actor_id,
                "scope": asdict(self.scope),
                "validation_run_id": self.validation_run_id,
                "dataset_version_id": self.dataset_version_id,
                "mapping_version_id": self.mapping_version_id,
                "artifact_sha256": self.artifact_sha256,
                "schema_fingerprint": self.schema_fingerprint,
                "capabilities": sorted(item.value for item in self.capabilities),
                "expected_revision": self.expected_revision,
                "reason": self.reason,
            }
        )


@dataclass(frozen=True, slots=True)
class ActivationDecision:
    activation_id: str
    scope: ActivationScope
    revision: int
    validation_run_id: str
    dataset_version_id: str
    mapping_version_id: str
    artifact_sha256: str
    schema_fingerprint: str
    validation_policy_version: str
    definition_version: str
    eligibility: ActivationEligibility
    actor_id: str
    activated_at: datetime
    reason: str
    request_id: str
    command_sha256: str
    audit_event_id: str


@dataclass(frozen=True, slots=True)
class ActivationResult:
    decision: ActivationDecision
    replayed: bool


@dataclass(frozen=True, slots=True)
class ActiveDataset:
    decision: ActivationDecision
    source: ActivationSource
    eligibility: ActivationEligibility


@dataclass(frozen=True, slots=True)
class ActivationPreview:
    """Read-only steward review of a source and the current pointer revision."""

    source: ActivationSource
    current: ActivationDecision | None
    selection: ActivationEligibility
    capability_options: tuple[ActivationEligibility, ...]

    @property
    def expected_revision(self) -> int:
        return self.current.revision if self.current else 0


class ActivationTransaction(Protocol):
    """All methods share one transaction and dataset lock until context exit.

    authorize must lock/recheck authoritative membership and server session at
    the supplied instant. append must compare the prior pointer revision, insert
    immutable decision/audit and replace the pointer atomically, or raise/rollback.
    Request lookup is workspace-wide and must serialize the request key until
    transaction exit, so reusing a key for another dataset fails. Adapters must
    use one consistent lock order and enforce request uniqueness at insertion.
    """

    def authorize(self, permission: Permission, *, at: datetime) -> None: ...
    def find_request(self, request_id: str) -> ActivationDecision | None: ...
    def current(self) -> ActivationDecision | None: ...
    def source(self, validation_run_id: str) -> ActivationSource | None: ...
    def overrides(self, validation_run_id: str) -> tuple[QualityWarningOverride, ...]: ...
    def append(self, decision: ActivationDecision, audit: AuditEvent, *, expected_revision: int) -> None: ...


class ActivationRepository(Protocol):
    def transaction(
        self, actor: AuthenticatedActor, scope: ActivationScope
    ) -> AbstractContextManager[ActivationTransaction]: ...


class DatasetActivationService:
    def __init__(
        self,
        repository: ActivationRepository,
        authorization: AuthorizationService,
        *,
        clock: Callable[[], datetime],
        id_factory: Callable[[], str] = lambda: str(uuid4()),
    ) -> None:
        self._repository = repository
        self._authorization = authorization
        self._clock = clock
        self._id_factory = id_factory

    def preview(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        *,
        validation_run_id: str,
        capabilities: tuple[DatasetCapability, ...],
    ) -> ActivationPreview:
        """Explain eligibility without recording a decision or reserving a revision.

        Preview grants no later write authority: activate rechecks everything,
        including the returned pointer revision, in its own transaction.
        """
        self._authorize(actor, scope, Permission.DATASET_MANAGE)
        if str(UUID(validation_run_id)) != validation_run_id:
            raise ValueError("Validation run must use a canonical UUID.")
        with self._repository.transaction(actor, scope) as transaction:
            transaction.authorize(Permission.DATASET_MANAGE, at=self._now(actor))
            current = transaction.current()
            self._check_scope(current, scope)
            source = self._source(transaction, scope, validation_run_id)
            overrides = transaction.overrides(validation_run_id)
            now = self._now(actor)
            transaction.authorize(Permission.DATASET_MANAGE, at=now)
            selection = evaluate_activation(
                source.run,
                current_status=source.current_status,
                capabilities=capabilities,
                evaluated_at=now,
                overrides=overrides,
            )
            options = tuple(
                evaluate_activation(
                    source.run,
                    current_status=source.current_status,
                    capabilities=(capability,),
                    evaluated_at=now,
                    overrides=overrides,
                )
                for capability in DatasetCapability
                if capability is not DatasetCapability.QUALITY_REVIEW
            )
            return ActivationPreview(source, current, selection, options)

    def check_access(self, actor: AuthenticatedActor, scope: ActivationScope) -> None:
        """Revalidate steward access before issuing fresh browser request state."""
        self._authorize(actor, scope, Permission.DATASET_MANAGE)
        with self._repository.transaction(actor, scope) as transaction:
            transaction.authorize(Permission.DATASET_MANAGE, at=self._now(actor))

    def activate(self, command: ActivateDataset) -> ActivationResult:
        self._authorize(command.actor, command.scope, Permission.DATASET_MANAGE)
        with self._repository.transaction(command.actor, command.scope) as transaction:
            now = self._now(command.actor)
            transaction.authorize(Permission.DATASET_MANAGE, at=now)
            prior = transaction.find_request(command.request_id)
            if prior is not None:
                if (
                    prior.scope != command.scope
                    or prior.actor_id != command.actor.actor_id
                    or prior.command_sha256 != command.command_sha256
                ):
                    raise ActivationError("activation_request_conflict")
                return ActivationResult(prior, replayed=True)
            current = transaction.current()
            self._check_scope(current, command.scope)
            if (current.revision if current else 0) != command.expected_revision:
                raise ActivationError("activation_revision_conflict")
            source = self._source(transaction, command.scope, command.validation_run_id)
            run = source.run
            if (run.dataset_version_id, run.mapping_version_id, run.artifact_sha256, run.schema_fingerprint) != (
                command.dataset_version_id,
                command.mapping_version_id,
                command.artifact_sha256,
                command.schema_fingerprint,
            ):
                raise ActivationError("activation_lineage_conflict")
            overrides = transaction.overrides(run.validation_run_id)
            now = self._now(command.actor)
            transaction.authorize(Permission.DATASET_MANAGE, at=now)
            eligibility = evaluate_activation(
                run,
                current_status=source.current_status,
                capabilities=command.capabilities,
                evaluated_at=now,
                overrides=overrides,
            )
            if not eligibility.eligible:
                raise ActivationError("activation_source_ineligible")
            activation_id, audit_id = self._id_factory(), self._id_factory()
            UUID(activation_id)
            UUID(audit_id)
            decision = ActivationDecision(
                activation_id=activation_id,
                scope=command.scope,
                revision=command.expected_revision + 1,
                validation_run_id=run.validation_run_id,
                dataset_version_id=run.dataset_version_id,
                mapping_version_id=run.mapping_version_id,
                artifact_sha256=run.artifact_sha256,
                schema_fingerprint=run.schema_fingerprint,
                validation_policy_version=run.validation_policy_version,
                definition_version=run.assessment.definition_version,
                eligibility=eligibility,
                actor_id=command.actor.actor_id,
                activated_at=now,
                reason=command.reason,
                request_id=command.request_id,
                command_sha256=command.command_sha256,
                audit_event_id=audit_id,
            )
            audit = AuditEvent(
                event_id=audit_id,
                occurred_at=now,
                organization_id=command.scope.organization_id,
                workspace_id=command.scope.workspace_id,
                actor_id=command.actor.actor_id,
                action="dataset.activated",
                target_type="dataset_activation",
                target_id=activation_id,
                request_id=command.request_id,
                reason=command.reason,
                before_hash=_hash(asdict(current) if current else {"revision": 0}),
                after_hash=_hash(asdict(decision)),
            )
            transaction.append(decision, audit, expected_revision=command.expected_revision)
            return ActivationResult(decision, replayed=False)

    def active(
        self, actor: AuthenticatedActor, scope: ActivationScope, *, capability: DatasetCapability
    ) -> ActiveDataset:
        """Resolve exact lineage; consumers still need their operation permission."""
        self._authorize(actor, scope, Permission.DATASET_VIEW)
        with self._repository.transaction(actor, scope) as transaction:
            now = self._now(actor)
            transaction.authorize(Permission.DATASET_VIEW, at=now)
            decision = transaction.current()
            self._check_scope(decision, scope)
            if decision is None:
                raise ActivationError("active_dataset_not_found")
            if capability not in decision.eligibility.capabilities:
                raise ActivationError("capability_not_activated")
            source = self._source(transaction, scope, decision.validation_run_id)
            run = source.run
            if (
                run.dataset_version_id,
                run.mapping_version_id,
                run.artifact_sha256,
                run.schema_fingerprint,
                run.validation_policy_version,
                run.assessment.definition_version,
            ) != (
                decision.dataset_version_id,
                decision.mapping_version_id,
                decision.artifact_sha256,
                decision.schema_fingerprint,
                decision.validation_policy_version,
                decision.definition_version,
            ):
                raise ActivationError("active_lineage_conflict")
            overrides = transaction.overrides(run.validation_run_id)
            now = self._now(actor)
            transaction.authorize(Permission.DATASET_VIEW, at=now)
            eligibility = evaluate_activation(
                run,
                current_status=source.current_status,
                capabilities=decision.eligibility.capabilities,
                evaluated_at=now,
                overrides=overrides,
            )
            if not eligibility.eligible or eligibility.policy_version != decision.eligibility.policy_version:
                raise ActivationError("active_dataset_ineligible")
            return ActiveDataset(decision, source, eligibility)

    def _authorize(self, actor: AuthenticatedActor, scope: ActivationScope, permission: Permission) -> None:
        decision = self._authorization.authorize(
            AuthorizationRequest(
                actor=actor,
                permission=permission,
                scope=ResourceScope(
                    organization_id=scope.organization_id,
                    workspace_id=scope.workspace_id,
                    resource_type="dataset",
                    resource_id=scope.dataset_id,
                ),
            )
        )
        if not decision.allowed:
            raise ActivationError(decision.reason_code)

    def _now(self, actor: AuthenticatedActor) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Activation clock must be timezone-aware.")
        if not actor.is_active_at(now):
            raise ActivationError("session_inactive")
        return now

    @staticmethod
    def _check_scope(decision: ActivationDecision | None, scope: ActivationScope) -> None:
        if decision is not None and decision.scope != scope:
            raise ActivationError("activation_scope_conflict")

    @staticmethod
    def _source(transaction: ActivationTransaction, scope: ActivationScope, run_id: str) -> ActivationSource:
        source = transaction.source(run_id)
        if (
            source is None
            or source.dataset_id != scope.dataset_id
            or source.run.organization_id != scope.organization_id
            or source.run.workspace_id != scope.workspace_id
            or source.run.validation_run_id != run_id
        ):
            raise ActivationError("activation_source_not_found")
        return source


def _hash(value: object) -> str:
    def encode(item: object) -> str:
        if isinstance(item, datetime):
            return item.astimezone(UTC).isoformat()
        raise TypeError("Unsupported activation digest value.")

    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                value, default=encode, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
            ).encode()
        ).hexdigest()
    )
