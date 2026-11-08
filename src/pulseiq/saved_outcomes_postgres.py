"""Append-only outcome persistence with current authorization and atomic audit."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from .audit import AuditEvent
from .cases import CaseScope, case_json
from .datasets.activation_postgres import PostgresActivationRepository
from .datasets.activation_service import ActivationScope
from .datasets.active_analysis import ValidatedAnalysisReader
from .datasets.contracts import DatasetCapability
from .identity import AuthenticatedActor, Permission
from .postgres import DatabaseScope, PostgresRequestRepository
from .saved_outcomes import OutcomeError, OutcomeSource, SavedOutcome


class PostgresOutcomeSourceReader(PostgresRequestRepository):
    """Resolve source metadata under RLS before reading verified mapped bytes."""

    def __init__(
        self,
        pool: ConnectionPool[Connection[TupleRow]],
        scope: DatabaseScope,
        reader: ValidatedAnalysisReader,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        super().__init__(pool, scope)
        self._reader, self._clock = reader, clock

    def read(self, actor: AuthenticatedActor, scope: CaseScope, validation_run_id: str) -> OutcomeSource:
        self._require_scope(scope.organization_id, scope.workspace_id)
        if actor.actor_id != self._scope.actor_id:
            raise OutcomeError("outcome_access_denied")
        with self._transaction() as connection:
            row = connection.execute(
                """SELECT version.dataset_id::text FROM pulseiq.validation_runs run
                   JOIN pulseiq.dataset_versions version USING(dataset_version_id)
                   WHERE run.organization_id=%s AND run.workspace_id=%s AND run.validation_run_id=%s""",
                (scope.organization_id, scope.workspace_id, validation_run_id),
                prepare=True,
            ).fetchone()
        if row is None:
            raise OutcomeError("outcome_source_unavailable")
        active_scope = ActivationScope(scope.organization_id, scope.workspace_id, row[0])
        repository = PostgresActivationRepository(self._pool, self._scope)
        with repository.transaction(actor, active_scope) as transaction:
            transaction.authorize(Permission.DATASET_VIEW, at=self._clock())
            source = transaction.source(validation_run_id)
        if source is None:
            raise OutcomeError("outcome_source_unavailable")
        result = self._reader.read(
            actor,
            active_scope,
            source.run,
            capability=DatasetCapability.REPAYMENT_ANALYTICS,
            permission=Permission.PORTFOLIO_ANALYZE,
        )
        return OutcomeSource(
            scope,
            result.run.validation_run_id,
            result.run.dataset_version_id,
            result.run.mapping_version_id,
            result.run.artifact_sha256,
            result.run.completed_at,
            result.dataframe,
        )


def _decode(payload: str) -> SavedOutcome:
    value = json.loads(payload)
    value["scope"] = CaseScope(**value["scope"])
    value["captured_at"] = datetime.fromisoformat(value["captured_at"])
    value["observed_on"] = date.fromisoformat(value["observed_on"])
    return SavedOutcome(**value)


class PostgresSavedOutcomeRepository(PostgresRequestRepository):
    def replay(self, scope: CaseScope, request_id: str, actor_id: str, digest: str) -> SavedOutcome | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            row = connection.execute(
                """SELECT payload_json FROM pulseiq.saved_outcomes
                   WHERE organization_id=%s AND workspace_id=%s AND request_id=%s""",
                (scope.organization_id, scope.workspace_id, request_id),
                prepare=True,
            ).fetchone()
        if row is None:
            return None
        value = _decode(row[0])
        if value.actor_id != actor_id or value.command_sha256 != digest:
            raise OutcomeError("outcome_request_conflict")
        return value

    def list(self, scope: CaseScope, case_id: str) -> tuple[SavedOutcome, ...]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            rows = connection.execute(
                """SELECT payload_json FROM pulseiq.saved_outcomes WHERE organization_id=%s
                   AND workspace_id=%s AND case_id=%s ORDER BY captured_at,observation_id LIMIT 101""",
                (scope.organization_id, scope.workspace_id, case_id),
                prepare=True,
            ).fetchall()
        return tuple(_decode(row[0]) for row in rows)

    def commit(self, value: SavedOutcome, audit: AuditEvent, *, actor: AuthenticatedActor) -> SavedOutcome:
        scope = value.scope
        self._require_scope(scope.organization_id, scope.workspace_id)
        if actor.actor_id != self._scope.actor_id or value.actor_id != actor.actor_id:
            raise OutcomeError("outcome_access_denied")
        with self._transaction() as connection:
            session = connection.execute(
                """SELECT authenticated_at,expires_at FROM pulseiq.sessions
                   WHERE session_id=%s AND actor_id=%s AND status='active'
                   AND authenticated_at<=clock_timestamp() AND expires_at>clock_timestamp()
                   AND %s::timestamptz>clock_timestamp() FOR SHARE""",
                (actor.session_id, actor.actor_id, actor.expires_at),
                prepare=True,
            ).fetchone()
            member = connection.execute(
                """SELECT role FROM pulseiq.memberships WHERE actor_id=%s AND organization_id=%s
                   AND workspace_id=%s AND status='active' FOR SHARE""",
                (actor.actor_id, scope.organization_id, scope.workspace_id),
                prepare=True,
            ).fetchone()
            # Both case.act and portfolio.analyze: data stewards cannot inspect
            # outcome records merely because they can curate validation issues.
            if (
                session is None
                or member is None
                or member[0] not in ("analyst", "risk_reviewer")
                or "mfa" not in actor.authentication_methods
                or int(session[0].timestamp()) != int(actor.authenticated_at.timestamp())
                or int(session[1].timestamp()) != int(actor.expires_at.timestamp())
            ):
                raise OutcomeError("outcome_access_denied")
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,118))",
                (f"{scope.organization_id}:{scope.workspace_id}:{value.request_id}",),
            )
            old = connection.execute(
                """SELECT payload_json FROM pulseiq.saved_outcomes
                WHERE organization_id=%s AND workspace_id=%s AND request_id=%s""",
                (scope.organization_id, scope.workspace_id, value.request_id),
            ).fetchone()
            if old is not None:
                previous = _decode(old[0])
                if previous.actor_id != actor.actor_id or previous.command_sha256 != value.command_sha256:
                    raise OutcomeError("outcome_request_conflict")
                return previous
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,117))", (value.case_id,))
            # Hold source statuses until commit so a concurrent quarantine cannot
            # invalidate a source between the trusted read and the append.
            source_ids = sorted({value.baseline_run_id, value.follow_up_run_id})
            sources = connection.execute(
                """SELECT run.validation_run_id::text,version.status FROM pulseiq.validation_runs run
                   JOIN pulseiq.dataset_versions version USING(dataset_version_id)
                   WHERE run.organization_id=%s AND run.workspace_id=%s
                     AND run.validation_run_id=ANY(%s::uuid[])
                   ORDER BY version.dataset_version_id FOR SHARE OF version""",
                (scope.organization_id, scope.workspace_id, source_ids),
                prepare=True,
            ).fetchall()
            if len(sources) != len(source_ids) or any(row[1] not in ("ready", "active") for row in sources):
                raise OutcomeError("outcome_source_unavailable")
            self._insert_audit(connection, audit)
            connection.execute(
                """INSERT INTO pulseiq.saved_outcomes(observation_id,organization_id,workspace_id,case_id,
                   action_revision,actor_id,captured_at,observed_on,minimum_follow_up_days,baseline_run_id,
                   follow_up_run_id,request_id,command_sha256,audit_event_id,payload_json)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,decode(%s,'hex'),%s,%s)""",
                (
                    value.observation_id,
                    scope.organization_id,
                    scope.workspace_id,
                    value.case_id,
                    value.action_revision,
                    value.actor_id,
                    value.captured_at,
                    value.observed_on,
                    value.minimum_follow_up_days,
                    value.baseline_run_id,
                    value.follow_up_run_id,
                    value.request_id,
                    value.command_sha256,
                    value.audit_event_id,
                    case_json(asdict(value)),
                ),
                prepare=True,
            )
        return value
