"""Immutable aggregate reports: one exact snapshot, rendered and retained once."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from .audit import AuditEvent
from .datasets.activation_service import ActivationScope
from .datasets.contracts import DatasetCapability
from .http_security import create_csp_nonce
from .identity import AuthenticatedActor, AuthorizationRequest, AuthorizationService, Permission, ResourceScope
from .saved_analysis import SavedAnalysisService, snapshot_json
from .saved_analysis_view import saved_analysis_html


class SavedReportError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("The saved report request could not be completed.")


@dataclass(frozen=True, slots=True)
class SavedReport:
    report_id: str
    scope: ActivationScope
    activation_id: str
    activation_revision: int
    actor_id: str
    created_at: datetime
    request_id: str
    command_sha256: str
    audit_event_id: str
    snapshot_json: str
    snapshot_sha256: str
    document_html: str
    document_sha256: str
    document_nonce: str


class SavedReportRepository(Protocol):
    def replay(self, scope: ActivationScope, actor_id: str, request_id: str, digest: str) -> SavedReport | None: ...
    def get(self, scope: ActivationScope, report_id: str) -> SavedReport | None: ...
    def list(self, scope: ActivationScope, *, after: str | None, limit: int) -> tuple[SavedReport, ...]: ...
    def list_workspace(self, scope: ActivationScope, *, after: str | None, limit: int) -> tuple[SavedReport, ...]: ...
    def commit(self, report: SavedReport, audit: AuditEvent, *, actor: AuthenticatedActor) -> SavedReport: ...


def report_command_digest(actor: str, scope: ActivationScope, capability: str, activation: str, revision: int) -> str:
    value = [actor, scope.organization_id, scope.workspace_id, scope.dataset_id, capability, activation, revision]
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def report_artifact_digest(report: SavedReport) -> str:
    return _sha(report.snapshot_sha256 + ":" + report.document_sha256)


class SavedReportService:
    def __init__(
        self,
        repository: SavedReportRepository,
        analysis: SavedAnalysisService,
        authorization: AuthorizationService,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._repository, self._analysis = repository, analysis
        self._authorization, self._clock = authorization, clock

    def check_access(self, actor: AuthenticatedActor, scope: ActivationScope) -> None:
        self._authorize(actor, scope, Permission.REPORT_VIEW)

    def preview(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        *,
        capability: DatasetCapability,
        activation_id: str,
        activation_revision: int,
    ) -> None:
        self._authorize(actor, scope, Permission.REPORT_GENERATE)
        self._analysis.snapshot(
            actor,
            scope,
            capability=capability,
            permission=Permission.REPORT_GENERATE,
            expected_activation=activation_id,
            expected_revision=activation_revision,
        )

    def _authorize(self, actor: AuthenticatedActor, scope: ActivationScope, permission: Permission) -> None:
        decision = self._authorization.authorize(
            AuthorizationRequest(
                actor,
                permission,
                ResourceScope(scope.organization_id, scope.workspace_id, "saved_report", scope.dataset_id),
            )
        )
        if not decision.allowed:
            raise SavedReportError(decision.reason_code)

    def list(
        self, actor: AuthenticatedActor, scope: ActivationScope, *, after: str | None = None, limit: int = 25
    ) -> tuple[SavedReport, ...]:
        self._authorize(actor, scope, Permission.REPORT_VIEW)
        if not 1 <= limit <= 50:
            raise ValueError("Invalid history page size.")
        if after is not None:
            _uuid(after)
        values = self._repository.list(scope, after=after, limit=limit)
        if len(values) > limit or any(value.scope != scope for value in values):
            raise SavedReportError("report_history_invalid")
        self._authorize(actor, scope, Permission.REPORT_VIEW)
        return values

    def get(self, actor: AuthenticatedActor, scope: ActivationScope, report_id: str) -> SavedReport:
        self._authorize(actor, scope, Permission.REPORT_VIEW)
        _uuid(report_id)
        report = self._repository.get(scope, report_id)
        if report is None:
            raise SavedReportError("report_not_found")
        if report.scope != scope or report.report_id != report_id:
            raise SavedReportError("report_history_invalid")
        if _sha(report.snapshot_json) != report.snapshot_sha256 or _sha(report.document_html) != report.document_sha256:
            raise SavedReportError("report_integrity_failed")
        self._authorize(actor, scope, Permission.REPORT_VIEW)
        return report

    def list_workspace(
        self, actor: AuthenticatedActor, scope: ActivationScope, *, after: str | None = None, limit: int = 25
    ) -> tuple[SavedReport, ...]:
        self._authorize(actor, scope, Permission.REPORT_VIEW)
        if not 1 <= limit <= 50:
            raise ValueError("Invalid history page size.")
        if after is not None:
            _uuid(after)
        values = self._repository.list_workspace(scope, after=after, limit=limit)
        if len(values) > limit or any(
            (v.scope.organization_id, v.scope.workspace_id) != (scope.organization_id, scope.workspace_id)
            for v in values
        ):
            raise SavedReportError("report_history_invalid")
        self._authorize(actor, scope, Permission.REPORT_VIEW)
        return values

    def save(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        *,
        capability: DatasetCapability,
        activation_id: str,
        activation_revision: int,
        request_id: str,
    ) -> SavedReport:
        self._authorize(actor, scope, Permission.REPORT_GENERATE)
        _uuid(activation_id)
        _uuid(request_id)
        if type(activation_revision) is not int or not 1 <= activation_revision < 2**63:
            raise ValueError("Invalid activation revision.")
        digest = report_command_digest(actor.actor_id, scope, capability.value, activation_id, activation_revision)
        previous = self._repository.replay(scope, actor.actor_id, request_id, digest)
        if previous is not None:
            if (
                previous.scope != scope
                or previous.actor_id != actor.actor_id
                or previous.request_id != request_id
                or previous.command_sha256 != digest
            ):
                raise SavedReportError("report_history_invalid")
            if (
                _sha(previous.snapshot_json) != previous.snapshot_sha256
                or _sha(previous.document_html) != previous.document_sha256
            ):
                raise SavedReportError("report_integrity_failed")
            self._authorize(actor, scope, Permission.REPORT_GENERATE)
            return previous
        snapshot = self._analysis.snapshot(
            actor,
            scope,
            capability=capability,
            permission=Permission.REPORT_GENERATE,
            expected_activation=activation_id,
            expected_revision=activation_revision,
        )
        lineage = snapshot.lineage
        if (
            lineage.organization_id,
            lineage.workspace_id,
            lineage.dataset_id,
            lineage.activation_id,
            lineage.activation_revision,
        ) != (scope.organization_id, scope.workspace_id, scope.dataset_id, activation_id, activation_revision):
            raise SavedReportError("report_source_mismatch")
        nonce = create_csp_nonce()
        serialized = snapshot_json(snapshot)
        document = saved_analysis_html(snapshot, api_base="", nonce=nonce, report=True)
        if len(serialized.encode()) > 262144 or len(document.encode()) > 524288:
            raise SavedReportError("report_size_limit")
        now = self._clock()
        if now.tzinfo is None or now < snapshot.generated_at:
            raise ValueError("Invalid report time.")
        report = SavedReport(
            str(uuid4()),
            scope,
            activation_id,
            activation_revision,
            actor.actor_id,
            now,
            request_id,
            digest,
            str(uuid4()),
            serialized,
            _sha(serialized),
            document,
            _sha(document),
            nonce,
        )
        audit = AuditEvent(
            report.audit_event_id,
            now,
            scope.organization_id,
            scope.workspace_id,
            actor.actor_id,
            "report.saved",
            "saved_report",
            report.report_id,
            request_id,
            "Retained the exact aggregate snapshot and standalone report.",
            "sha256:" + "0" * 64,
            "sha256:" + report_artifact_digest(report),
        )
        self._authorize(actor, scope, Permission.REPORT_GENERATE)
        return self._repository.commit(report, audit, actor=actor)


def _uuid(value: str) -> None:
    if str(UUID(value)) != value:
        raise ValueError("Canonical UUID required.")


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
