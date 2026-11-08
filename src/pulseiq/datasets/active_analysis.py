"""Exact-version analytical reads for the optional retained workspace.

Frames are request-owned and never cached here. Unmapped source columns are
discarded before a frame crosses this boundary; lineage is returned separately.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import pandas as pd

from pulseiq.identity import AuthenticatedActor, AuthorizationRequest, AuthorizationService, Permission, ResourceScope
from pulseiq.jobs import JobExecutionError
from pulseiq.privacy import assess_tabular_privacy

from .activation import evaluate_activation
from .activation_service import ActivationScope, ActiveDataset, DatasetActivationService
from .contracts import DatasetCapability
from .mapping import SchemaMappingVersion
from .validation import (
    DatasetValidationStorage,
    DatasetValidationStorageError,
    ValidationContext,
    ValidationRun,
    read_normalized_frame,
    replay_confirmed_mapping,
)


class ActiveAnalysisError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("The selected saved dataset could not be opened for analysis.")


class AnalysisContextReader(Protocol):
    """Request-scoped reader; adapters must install actor/tenant RLS context."""

    def get_context(
        self, actor: AuthenticatedActor, scope: ActivationScope, *, dataset_version_id: str, mapping_version_id: str
    ) -> ValidationContext | None: ...


@dataclass(frozen=True, slots=True)
class ActiveAnalysis:
    active: ActiveDataset
    dataframe: pd.DataFrame
    mapping: SchemaMappingVersion


@dataclass(frozen=True, slots=True)
class ValidatedAnalysis:
    run: ValidationRun
    mapping: SchemaMappingVersion
    dataframe: pd.DataFrame


class ValidatedAnalysisReader:
    """Read an explicitly resolved immutable run, including historical sources.

    The run must come from an authorized repository, never client JSON. Historical
    reads do not imply that the run is the current analytical source.
    """

    def __init__(
        self,
        contexts: AnalysisContextReader,
        storage: DatasetValidationStorage,
        authorization: AuthorizationService,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._contexts = contexts
        self._storage = storage
        self._authorization = authorization
        self._clock = clock

    def read(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        run: ValidationRun,
        *,
        capability: DatasetCapability,
        permission: Permission = Permission.PORTFOLIO_ANALYZE,
    ) -> ValidatedAnalysis:
        if permission not in (Permission.PORTFOLIO_ANALYZE, Permission.MODEL_TRAIN, Permission.REPORT_GENERATE):
            raise ActiveAnalysisError("analysis_permission_invalid")
        self._authorize(actor, scope, permission)
        context = self._contexts.get_context(
            actor, scope, dataset_version_id=run.dataset_version_id, mapping_version_id=run.mapping_version_id
        )
        if (
            context is None
            or (
                context.organization_id,
                context.workspace_id,
                context.dataset_version_id,
                context.mapping.dataset_id,
                context.mapping.mapping_version_id,
                context.artifact_sha256,
                context.schema_fingerprint,
                context.existing_validation_run_id,
            )
            != (
                scope.organization_id,
                scope.workspace_id,
                run.dataset_version_id,
                scope.dataset_id,
                run.mapping_version_id,
                run.artifact_sha256,
                run.schema_fingerprint,
                run.validation_run_id,
            )
            or (run.organization_id, run.workspace_id) != (scope.organization_id, scope.workspace_id)
        ):
            raise ActiveAnalysisError("analysis_lineage_conflict")
        eligibility = evaluate_activation(
            run, current_status=context.status, capabilities=(capability,), evaluated_at=self._clock()
        )
        if not eligibility.eligible:
            raise ActiveAnalysisError("analysis_source_ineligible")
        if context.artifact_row_count != run.assessment.rows:
            raise ActiveAnalysisError("analysis_lineage_conflict")
        if context.artifact_row_count > 100_000 or context.artifact_column_count > 200:
            raise ActiveAnalysisError("analysis_artifact_limit")
        try:
            payload = self._storage.read_normalized(
                object_key=context.artifact_object_key, expected_sha256=context.artifact_sha256
            )
            if len(payload) > 32 * 1024 * 1024:
                raise ActiveAnalysisError("analysis_artifact_limit")
            if not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), context.artifact_sha256):
                raise ActiveAnalysisError("analysis_checksum_mismatch")
            physical = read_normalized_frame(payload, context)
            # Confirmation assigns business semantics; it is not permission to
            # expose contact/account identifiers under an innocuous governed name.
            if assess_tabular_privacy(physical).restricted:
                raise ActiveAnalysisError("analysis_privacy_restricted")
            frame = replay_confirmed_mapping(physical, context.mapping)
            if assess_tabular_privacy(frame).restricted:
                raise ActiveAnalysisError("analysis_privacy_restricted")
        except (DatasetValidationStorageError, JobExecutionError, KeyError, ValueError) as exc:
            if isinstance(exc, ActiveAnalysisError):
                raise
            raise ActiveAnalysisError("analysis_artifact_unavailable") from exc
        self._authorize(actor, scope, permission)
        current = self._contexts.get_context(
            actor, scope, dataset_version_id=run.dataset_version_id, mapping_version_id=run.mapping_version_id
        )
        if current != context:
            raise ActiveAnalysisError("analysis_lineage_changed")
        return ValidatedAnalysis(run, context.mapping, frame)

    def _authorize(self, actor: AuthenticatedActor, scope: ActivationScope, permission: Permission) -> None:
        result = self._authorization.authorize(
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
        if not result.allowed:
            raise ActiveAnalysisError(result.reason_code)


class ActiveAnalysisService:
    """Check current authorization and pointer both before and after object I/O.

    This is a point-in-time read, not a lease: callers must bind their output to
    the returned activation identity and must not replace it with another frame.
    """

    def __init__(
        self,
        activation: DatasetActivationService,
        contexts: AnalysisContextReader,
        storage: DatasetValidationStorage,
        authorization: AuthorizationService,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._activation = activation
        self._contexts = contexts
        self._storage = storage
        self._authorization = authorization
        self._reader = ValidatedAnalysisReader(contexts, storage, authorization, clock=clock)

    def load(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        *,
        capability: DatasetCapability,
        permission: Permission = Permission.PORTFOLIO_ANALYZE,
    ) -> ActiveAnalysis:
        if permission not in (Permission.PORTFOLIO_ANALYZE, Permission.MODEL_TRAIN, Permission.REPORT_GENERATE):
            raise ActiveAnalysisError("analysis_permission_invalid")
        self._authorize(actor, scope, permission)
        active = self._activation.active(actor, scope, capability=capability)
        decision = active.decision
        loaded = self._reader.read(actor, scope, active.source.run, capability=capability, permission=permission)
        self._authorize(actor, scope, permission)
        current = self._activation.active(actor, scope, capability=capability)
        if current.decision != decision:
            raise ActiveAnalysisError("analysis_activation_changed")
        return ActiveAnalysis(current, loaded.dataframe, loaded.mapping)

    def confirm(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        active: ActiveDataset,
        *,
        capability: DatasetCapability,
        permission: Permission = Permission.PORTFOLIO_ANALYZE,
    ) -> None:
        """Recheck access/source after bounded downstream calculation without rereading bytes."""
        if permission not in (Permission.PORTFOLIO_ANALYZE, Permission.MODEL_TRAIN, Permission.REPORT_GENERATE):
            raise ActiveAnalysisError("analysis_permission_invalid")
        self._authorize(actor, scope, permission)
        current = self._activation.active(actor, scope, capability=capability)
        if current.decision != active.decision:
            raise ActiveAnalysisError("analysis_activation_changed")

    def _authorize(self, actor: AuthenticatedActor, scope: ActivationScope, permission: Permission) -> None:
        result = self._authorization.authorize(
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
        if not result.allowed:
            raise ActiveAnalysisError(result.reason_code)
