"""Atomic activation history/pointers and trusted source reads under forced RLS."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from psycopg import Connection, sql
from psycopg.rows import TupleRow

from pulseiq.audit import AuditEvent
from pulseiq.identity import AuthenticatedActor, AuthorizationPolicy, Permission, Role
from pulseiq.identity.authorization import ROLE_PERMISSIONS
from pulseiq.postgres import PostgresRequestRepository

from .activation import ActivationEligibility
from .activation_service import (
    ActivationDecision,
    ActivationError,
    ActivationScope,
    ActivationSource,
    ActivationTransaction,
)
from .contracts import (
    AssessmentStatus,
    CapabilityAssessment,
    DatasetAssessment,
    DatasetCapability,
    IssueSeverity,
    QualityDimension,
    QualityDimensionScore,
    ValidationIssue,
)
from .quality_overrides import QualityWarningOverride
from .quality_overrides_postgres import PostgresQualityWarningOverrideRepository
from .upload_contracts import DatasetVersionStatus
from .validation import ValidationRun, ValidationVerdict

_DECISION_COLUMNS = """activation_id::text,organization_id::text,workspace_id::text,dataset_id::text,revision,
    validation_run_id::text,dataset_version_id::text,mapping_version_id::text,
    encode(artifact_sha256,'hex'),encode(schema_fingerprint,'hex'),validation_policy_version,definition_version,
    activation_policy_version,capabilities,warning_ordinals,acknowledged_ordinals,actor_id::text,activated_at,
    reason,request_id::text,'sha256:'||encode(command_sha256,'hex'),audit_event_id::text"""


class PostgresActivationRepository(PostgresRequestRepository):
    @contextmanager
    def transaction(self, actor: AuthenticatedActor, scope: ActivationScope) -> Iterator[ActivationTransaction]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        if actor.actor_id != self._scope.actor_id:
            raise ActivationError("activation_access_denied")
        with self._transaction() as connection:
            yield _ActivationTransaction(self, connection, actor, scope)


class _ActivationTransaction:
    def __init__(
        self,
        repository: PostgresActivationRepository,
        connection: Connection[TupleRow],
        actor: AuthenticatedActor,
        scope: ActivationScope,
    ) -> None:
        self._repository = repository
        self._connection = connection
        self._actor = actor
        self._scope = scope
        self._permission: Permission | None = None
        self._locked = False

    def authorize(self, permission: Permission, *, at: datetime) -> None:
        actor, scope = self._actor, self._scope
        if not actor.is_active_at(at):
            raise ActivationError("session_inactive")
        session = self._connection.execute(
            """SELECT authenticated_at,expires_at FROM pulseiq.sessions
               WHERE session_id=%s AND actor_id=%s AND status='active'
                 AND authenticated_at<=%s AND expires_at>%s AND authenticated_at<=clock_timestamp()
                 AND expires_at>clock_timestamp() AND %s::timestamptz>clock_timestamp() FOR SHARE""",
            (actor.session_id, actor.actor_id, at, at, actor.expires_at),
            prepare=True,
        ).fetchone()
        member = self._connection.execute(
            """SELECT role FROM pulseiq.memberships WHERE actor_id=%s AND organization_id=%s
               AND workspace_id=%s AND status='active' FOR SHARE""",
            (actor.actor_id, scope.organization_id, scope.workspace_id),
            prepare=True,
        ).fetchone()
        if (
            session is None
            # Signed browser credentials encode whole Unix seconds.
            or int(session[0].timestamp()) != int(actor.authenticated_at.timestamp())
            or int(session[1].timestamp()) != int(actor.expires_at.timestamp())
            or member is None
            or permission not in (Permission.DATASET_VIEW, Permission.DATASET_MANAGE)
        ):
            raise ActivationError("activation_access_denied")
        role = Role(member[0])
        if permission not in ROLE_PERMISSIONS[role] or (
            role in AuthorizationPolicy().mfa_required_roles and "mfa" not in actor.authentication_methods
        ):
            raise ActivationError("activation_access_denied")
        self._permission = permission

    def _require_access(self) -> None:
        if self._permission is None:
            raise ActivationError("activation_access_denied")

    def find_request(self, request_id: str) -> ActivationDecision | None:
        self._require_access()
        if self._locked:
            raise ActivationError("activation_lock_order_invalid")
        self._connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,118))",
            (f"{self._scope.organization_id}:{self._scope.workspace_id}:{request_id}",),
        )
        row = self._connection.execute(
            sql.SQL(
                "SELECT {} FROM pulseiq.dataset_activations "
                "WHERE organization_id=%s AND workspace_id=%s AND request_id=%s"
            ).format(sql.SQL(_DECISION_COLUMNS)),
            (self._scope.organization_id, self._scope.workspace_id, request_id),
            prepare=True,
        ).fetchone()
        return _decision(row) if row else None

    def current(self) -> ActivationDecision | None:
        self._require_access()
        scope = self._scope
        if not self._locked:
            self._connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,119))",
                (f"{scope.organization_id}:{scope.workspace_id}:{scope.dataset_id}",),
            )
            self._locked = True
        row = self._connection.execute(
            sql.SQL(
                "SELECT {} FROM pulseiq.dataset_activations WHERE activation_id=("
                "SELECT activation_id FROM pulseiq.dataset_active_pointers "
                "WHERE organization_id=%s AND workspace_id=%s AND dataset_id=%s)"
            ).format(sql.SQL(_DECISION_COLUMNS)),
            (scope.organization_id, scope.workspace_id, scope.dataset_id),
            prepare=True,
        ).fetchone()
        return _decision(row) if row else None

    def source(self, validation_run_id: str) -> ActivationSource | None:
        self._require_access()
        scope = self._scope
        row = self._connection.execute(
            """SELECT version.status,run.dataset_version_id::text,run.mapping_version_id::text,
                      run.validation_policy_version,run.definition_version,encode(run.artifact_sha256,'hex'),
                      encode(run.schema_fingerprint,'hex'),run.verdict,run.row_count,run.column_count,
                      run.composite_score,run.completed_at,run.block_count,run.warn_count,run.info_count
               FROM pulseiq.validation_runs run JOIN pulseiq.dataset_versions version
                 ON version.dataset_version_id=run.dataset_version_id
               WHERE run.validation_run_id=%s AND run.organization_id=%s AND run.workspace_id=%s
                 AND version.dataset_id=%s AND version.organization_id=run.organization_id
                 AND version.workspace_id=run.workspace_id FOR SHARE OF version""",
            (validation_run_id, scope.organization_id, scope.workspace_id, scope.dataset_id),
            prepare=True,
        ).fetchone()
        if row is None:
            return None
        dimensions = self._connection.execute(
            "SELECT dimension,score FROM pulseiq.validation_dimension_scores "
            "WHERE validation_run_id=%s ORDER BY dimension",
            (validation_run_id,),
            prepare=True,
        ).fetchall()
        capabilities = self._connection.execute(
            "SELECT capability,status FROM pulseiq.validation_capability_results "
            "WHERE validation_run_id=%s ORDER BY capability",
            (validation_run_id,),
            prepare=True,
        ).fetchall()
        issues = self._connection.execute(
            """SELECT issue.issue_ordinal,issue.rule_id,issue.rule_version,issue.severity,issue.dimension,
                      issue.message,issue.recovery,issue.normalized_column,issue.affected_count,issue.override_allowed,
                      ARRAY(SELECT capability FROM pulseiq.validation_issue_capabilities affected
                            WHERE affected.validation_run_id=issue.validation_run_id
                              AND affected.issue_ordinal=issue.issue_ordinal ORDER BY capability),
                      ARRAY(SELECT masked_hash FROM pulseiq.validation_issue_examples example
                            WHERE example.validation_run_id=issue.validation_run_id
                              AND example.issue_ordinal=issue.issue_ordinal ORDER BY example_ordinal)
               FROM pulseiq.validation_issues issue WHERE validation_run_id=%s ORDER BY issue_ordinal""",
            (validation_run_id,),
            prepare=True,
        ).fetchall()
        if (
            tuple(item[0] for item in issues) != tuple(range(1, len(issues) + 1))
            or any(item[2] != row[4] for item in issues)
            or tuple(sum(item[3] == severity for item in issues) for severity in ("block", "warn", "info"))
            != tuple(row[12:15])
        ):
            raise ActivationError("activation_evidence_incomplete")
        findings = tuple(
            ValidationIssue(
                code=item[1],
                severity=IssueSeverity(item[3]),
                dimension=QualityDimension(item[4]),
                message=item[5],
                recovery=item[6],
                column=item[7],
                count=item[8],
                override_allowed=item[9],
                affected_capabilities=tuple(DatasetCapability(value) for value in item[10]),
                masked_examples=tuple(item[11]),
            )
            for item in issues
        )
        assessment = DatasetAssessment(
            rows=row[8],
            columns=row[9],
            composite_score=float(row[10]),
            dimensions=tuple(QualityDimensionScore(QualityDimension(item[0]), float(item[1])) for item in dimensions),
            issues=findings,
            definition_version=row[4],
            capabilities=tuple(
                CapabilityAssessment(
                    DatasetCapability(item[0]),
                    AssessmentStatus(item[1]),
                    tuple(
                        sorted(
                            {
                                issue.code
                                for issue in findings
                                if issue.severity is IssueSeverity.BLOCK
                                and DatasetCapability(item[0]) in issue.affected_capabilities
                            }
                        )
                    ),
                )
                for item in capabilities
            ),
        )
        verdict = ValidationVerdict(row[7])
        return ActivationSource(
            scope.dataset_id,
            ValidationRun(
                validation_run_id=validation_run_id,
                organization_id=scope.organization_id,
                workspace_id=scope.workspace_id,
                dataset_version_id=row[1],
                mapping_version_id=row[2],
                validation_policy_version=row[3],
                artifact_sha256=row[5],
                schema_fingerprint=row[6],
                verdict=verdict,
                dataset_status=DatasetVersionStatus.READY
                if verdict is ValidationVerdict.PASSED
                else DatasetVersionStatus.FAILED,
                assessment=assessment,
                completed_at=row[11],
            ),
            DatasetVersionStatus(row[0]),
        )

    def overrides(self, validation_run_id: str) -> tuple[QualityWarningOverride, ...]:
        self._require_access()
        rows = self._connection.execute(
            """SELECT acknowledgement.override_id::text,acknowledgement.organization_id::text,
                      acknowledgement.workspace_id::text,run.dataset_version_id::text,
                      acknowledgement.validation_run_id::text,acknowledgement.issue_ordinal,issue.rule_id,issue.rule_version,
                      acknowledgement.overridden_by::text,acknowledgement.overridden_at,acknowledgement.expires_at,
                      acknowledgement.request_id::text,acknowledgement.reason
               FROM pulseiq.validation_issue_overrides acknowledgement
               JOIN pulseiq.validation_runs run USING(validation_run_id)
               JOIN pulseiq.validation_issues issue USING(validation_run_id,issue_ordinal)
               WHERE run.validation_run_id=%s AND run.organization_id=%s AND run.workspace_id=%s""",
            (validation_run_id, self._scope.organization_id, self._scope.workspace_id),
            prepare=True,
        ).fetchall()
        return tuple(PostgresQualityWarningOverrideRepository._override(row) for row in rows)

    def append(self, decision: ActivationDecision, audit: AuditEvent, *, expected_revision: int) -> None:
        self.authorize(Permission.DATASET_MANAGE, at=decision.activated_at)
        if (
            decision.scope != self._scope
            or decision.actor_id != self._actor.actor_id
            or decision.revision != expected_revision + 1
            or not self._locked
        ):
            raise ActivationError("activation_access_denied")
        current = self.current()
        if (current.revision if current else 0) != expected_revision:
            raise ActivationError("activation_revision_conflict")
        self._repository._insert_audit(self._connection, audit)
        scope = self._scope
        self._connection.execute(
            """INSERT INTO pulseiq.dataset_activations(
                activation_id,organization_id,workspace_id,dataset_id,revision,validation_run_id,dataset_version_id,
                mapping_version_id,artifact_sha256,schema_fingerprint,validation_policy_version,definition_version,
                activation_policy_version,capabilities,warning_ordinals,acknowledged_ordinals,actor_id,activated_at,
                reason,request_id,command_sha256,audit_event_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,decode(%s,'hex'),decode(%s,'hex'),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,decode(%s,'hex'),%s)""",
            (
                decision.activation_id,
                scope.organization_id,
                scope.workspace_id,
                scope.dataset_id,
                decision.revision,
                decision.validation_run_id,
                decision.dataset_version_id,
                decision.mapping_version_id,
                decision.artifact_sha256,
                decision.schema_fingerprint,
                decision.validation_policy_version,
                decision.definition_version,
                decision.eligibility.policy_version,
                [item.value for item in decision.eligibility.capabilities],
                list(decision.eligibility.warning_issue_ordinals),
                list(decision.eligibility.acknowledged_warning_ordinals),
                decision.actor_id,
                decision.activated_at,
                decision.reason,
                decision.request_id,
                decision.command_sha256.removeprefix("sha256:"),
                decision.audit_event_id,
            ),
            prepare=True,
        )
        if current is None:
            self._connection.execute(
                "INSERT INTO pulseiq.dataset_active_pointers"
                "(organization_id,workspace_id,dataset_id,revision,activation_id) VALUES(%s,%s,%s,%s,%s)",
                (
                    scope.organization_id,
                    scope.workspace_id,
                    scope.dataset_id,
                    decision.revision,
                    decision.activation_id,
                ),
                prepare=True,
            )
        else:
            changed = self._connection.execute(
                """UPDATE pulseiq.dataset_active_pointers SET revision=%s,activation_id=%s
                   WHERE organization_id=%s AND workspace_id=%s AND dataset_id=%s AND revision=%s""",
                (
                    decision.revision,
                    decision.activation_id,
                    scope.organization_id,
                    scope.workspace_id,
                    scope.dataset_id,
                    expected_revision,
                ),
                prepare=True,
            )
            if changed.rowcount != 1:
                raise ActivationError("activation_revision_conflict")


def _decision(row: TupleRow) -> ActivationDecision:
    eligibility = ActivationEligibility(
        row[5],
        tuple(DatasetCapability(item) for item in row[13]),
        (),
        (),
        tuple(row[14]),
        tuple(row[15]),
        row[17],
        row[12],
    )
    return ActivationDecision(
        row[0],
        ActivationScope(row[1], row[2], row[3]),
        row[4],
        row[5],
        row[6],
        row[7],
        row[8],
        row[9],
        row[10],
        row[11],
        eligibility,
        row[16],
        row[17],
        row[18],
        row[19],
        row[20],
        row[21],
    )
