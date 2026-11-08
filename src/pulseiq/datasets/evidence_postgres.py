"""Exact-tenant keyset reads of persisted validation evidence under forced RLS."""

from __future__ import annotations

from uuid import UUID

from pulseiq.postgres import PostgresRequestRepository

from .contracts import (
    AssessmentStatus,
    CapabilityAssessment,
    DatasetCapability,
    IssueSeverity,
    QualityDimension,
    QualityDimensionScore,
    ValidationIssue,
)
from .evidence import EvidenceScope, IssuePage, OverridePage, ValidationIssueEvidence, ValidationRunEvidence
from .quality_overrides_postgres import PostgresQualityWarningOverrideRepository


class PostgresValidationEvidenceRepository(PostgresRequestRepository):
    def get_run(self, scope: EvidenceScope) -> ValidationRunEvidence | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            run = connection.execute(
                """
                SELECT dataset_version_id::text, mapping_version_id::text, validation_policy_version,
                       definition_version, encode(artifact_sha256, 'hex'), encode(schema_fingerprint, 'hex'),
                       row_count, column_count, completed_at
                FROM pulseiq.validation_runs
                WHERE validation_run_id = %s AND organization_id = %s AND workspace_id = %s
                """,
                (scope.validation_run_id, scope.organization_id, scope.workspace_id),
                prepare=True,
            ).fetchone()
            if run is None:
                return None
            dimensions = connection.execute(
                "SELECT dimension, score FROM pulseiq.validation_dimension_scores "
                "WHERE validation_run_id = %s ORDER BY dimension",
                (scope.validation_run_id,),
                prepare=True,
            ).fetchall()
            capabilities = connection.execute(
                """
                SELECT result.capability, result.status,
                       ARRAY(SELECT DISTINCT issue.rule_id
                             FROM pulseiq.validation_issues AS issue
                             JOIN pulseiq.validation_issue_capabilities AS affected
                               USING (validation_run_id, issue_ordinal)
                             WHERE issue.validation_run_id = result.validation_run_id
                               AND affected.capability = result.capability AND issue.severity = 'block'
                             ORDER BY issue.rule_id)
                FROM pulseiq.validation_capability_results AS result
                WHERE result.validation_run_id = %s ORDER BY result.capability
                """,
                (scope.validation_run_id,),
                prepare=True,
            ).fetchall()
        return ValidationRunEvidence(
            scope,
            str(run[0]),
            str(run[1]),
            str(run[2]),
            str(run[3]),
            str(run[4]),
            str(run[5]),
            int(run[6]),
            int(run[7]),
            run[8],
            tuple(QualityDimensionScore(QualityDimension(row[0]), float(row[1])) for row in dimensions),
            tuple(
                CapabilityAssessment(DatasetCapability(row[0]), AssessmentStatus(row[1]), tuple(row[2]))
                for row in capabilities
            ),
        )

    def list_issues(self, scope: EvidenceScope, *, after: int, limit: int) -> IssuePage | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        self._bounds(limit)
        if type(after) is not int or not 0 <= after <= 1000:
            raise ValueError("Invalid issue continuation position.")
        with self._transaction() as connection:
            run = connection.execute(
                """
                SELECT dataset_version_id::text FROM pulseiq.validation_runs
                WHERE validation_run_id = %s AND organization_id = %s AND workspace_id = %s
                """,
                (scope.validation_run_id, scope.organization_id, scope.workspace_id),
                prepare=True,
            ).fetchone()
            if run is None:
                return None
            rows = connection.execute(
                """
                SELECT issue.issue_ordinal, issue.rule_id, issue.rule_version, issue.severity,
                       issue.dimension, issue.message, issue.recovery, issue.normalized_column,
                       issue.affected_count, issue.override_allowed,
                       ARRAY(SELECT cap.capability FROM pulseiq.validation_issue_capabilities AS cap
                             WHERE cap.validation_run_id = issue.validation_run_id
                               AND cap.issue_ordinal = issue.issue_ordinal ORDER BY cap.capability),
                       ARRAY(SELECT masked_hash FROM pulseiq.validation_issue_examples AS example
                             WHERE example.validation_run_id = issue.validation_run_id
                               AND example.issue_ordinal = issue.issue_ordinal ORDER BY example_ordinal)
                FROM pulseiq.validation_issues AS issue
                JOIN pulseiq.validation_runs AS run USING (validation_run_id)
                WHERE run.validation_run_id = %s AND run.organization_id = %s AND run.workspace_id = %s
                  AND issue.issue_ordinal > %s
                ORDER BY issue.issue_ordinal LIMIT %s
                """,
                (scope.validation_run_id, scope.organization_id, scope.workspace_id, after, limit + 1),
                prepare=True,
            ).fetchall()
        items = tuple(
            ValidationIssueEvidence(
                issue_ordinal=int(row[0]),
                rule_version=str(row[2]),
                issue=ValidationIssue(
                    code=str(row[1]),
                    severity=IssueSeverity(row[3]),
                    dimension=QualityDimension(row[4]),
                    message=str(row[5]),
                    recovery=str(row[6]),
                    column=row[7],
                    count=row[8],
                    override_allowed=bool(row[9]),
                    affected_capabilities=tuple(DatasetCapability(value) for value in row[10]),
                    masked_examples=tuple(row[11]),
                ),
            )
            for row in rows[:limit]
        )
        return IssuePage(scope, str(run[0]), items, items[-1].issue_ordinal if len(rows) > limit else None)

    def list_overrides(
        self, scope: EvidenceScope, *, issue_ordinal: int, after: str | None, limit: int
    ) -> OverridePage | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        self._bounds(limit)
        if type(issue_ordinal) is not int or not 1 <= issue_ordinal <= 1000:
            raise ValueError("Invalid issue ordinal.")
        position = UUID(after) if after is not None else None
        with self._transaction() as connection:
            issue = connection.execute(
                """
                SELECT run.dataset_version_id::text FROM pulseiq.validation_runs AS run
                JOIN pulseiq.validation_issues AS issue USING (validation_run_id)
                WHERE run.validation_run_id = %s AND run.organization_id = %s AND run.workspace_id = %s
                  AND issue.issue_ordinal = %s
                """,
                (scope.validation_run_id, scope.organization_id, scope.workspace_id, issue_ordinal),
                prepare=True,
            ).fetchone()
            if issue is None:
                return None
            rows = connection.execute(
                """
                SELECT override.override_id::text, override.organization_id::text,
                       override.workspace_id::text, run.dataset_version_id::text,
                       override.validation_run_id::text, override.issue_ordinal,
                       issue.rule_id, issue.rule_version, override.overridden_by::text,
                       override.overridden_at, override.expires_at, override.request_id::text, override.reason
                FROM pulseiq.validation_issue_overrides AS override
                JOIN pulseiq.validation_runs AS run USING (validation_run_id)
                JOIN pulseiq.validation_issues AS issue USING (validation_run_id, issue_ordinal)
                WHERE run.validation_run_id = %s AND run.organization_id = %s AND run.workspace_id = %s
                  AND override.issue_ordinal = %s AND (%s::uuid IS NULL OR override.override_id > %s)
                ORDER BY override.override_id LIMIT %s
                """,
                (
                    scope.validation_run_id,
                    scope.organization_id,
                    scope.workspace_id,
                    issue_ordinal,
                    position,
                    position,
                    limit + 1,
                ),
                prepare=True,
            ).fetchall()
        items = tuple(PostgresQualityWarningOverrideRepository._override(row) for row in rows[:limit])
        return OverridePage(
            scope, str(issue[0]), issue_ordinal, items, items[-1].override_id if len(rows) > limit else None
        )

    @staticmethod
    def _bounds(limit: int) -> None:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Evidence page limit must be between 1 and 100.")
