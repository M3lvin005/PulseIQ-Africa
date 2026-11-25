"""Atomic append-only case persistence under exact-tenant RLS."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

from psycopg import Connection
from psycopg.rows import TupleRow

from .audit import AuditEvent
from .cases import (
    CaseAction,
    CaseAssignee,
    CaseDisposition,
    CaseError,
    CaseEvent,
    CaseFilters,
    CaseListEntry,
    CaseScope,
    CaseStatus,
    SavedCase,
)
from .identity import AuthenticatedActor
from .identity.authorization import ROLE_PERMISSIONS
from .identity.contracts import Permission, Role
from .postgres import PostgresRequestRepository


class PostgresCaseRepository(PostgresRequestRepository):
    def list_cases(self, scope: CaseScope, *, after: str | None, limit: int) -> tuple[CaseListEntry, ...]:
        return self.search_cases(
            scope,
            filters=CaseFilters(),
            actor_id="00000000-0000-0000-0000-000000000000",
            today=date(2000, 1, 1),
            after=after,
            limit=limit,
        )

    def search_cases(
        self, scope: CaseScope, *, filters: CaseFilters, actor_id: str, today: date, after: str | None, limit: int
    ) -> tuple[CaseListEntry, ...]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        before_time, before_id = None, None
        if after is not None:
            moment, identifier = after.split("|", 1)
            before_time, before_id = datetime.fromisoformat(moment), UUID(identifier)
            if before_time.tzinfo is None:
                raise ValueError("Invalid case directory position.")
        with self._transaction() as connection:
            rows = connection.execute(
                """SELECT c.case_id::text,c.created_at,c.validation_run_id::text,c.issue_ordinal,
                          e.revision,e.status,e.owner_actor_id::text,COALESCE(m.case_label,'Former member'),e.due_date,
                          substring(COALESCE(c.evidence_json::jsonb#>>'{issue,issue,message}',
                                             'Validation finding') for 200)
                   FROM pulseiq.saved_cases c JOIN LATERAL (
                       SELECT revision,status,owner_actor_id,due_date FROM pulseiq.case_events
                       WHERE case_id=c.case_id ORDER BY revision DESC LIMIT 1) e ON true
                   LEFT JOIN pulseiq.memberships m ON m.actor_id=e.owner_actor_id
                     AND m.organization_id=c.organization_id AND m.workspace_id=c.workspace_id AND m.status='active'
                   WHERE c.organization_id=%s AND c.workspace_id=%s
                     AND (%s='all' OR e.owner_actor_id=%s::uuid)
                     AND (%s='all' OR (%s='active' AND e.status<>'resolved') OR e.status=%s)
                     AND (%s='all' OR (e.status<>'resolved' AND (
                         (%s='overdue' AND e.due_date<%s::date) OR
                         (%s='today' AND e.due_date=%s::date) OR
                         (%s='week' AND e.due_date BETWEEN %s::date AND %s::date) OR
                         (%s='undated' AND e.due_date IS NULL))))
                     AND (%s='' OR position(lower(%s) in lower(concat_ws(' ',c.case_id::text,
                         COALESCE(m.case_label,'Former member'),
                         COALESCE(c.evidence_json::jsonb#>>'{issue,issue,message}','Validation finding'))))>0)
                     AND (%s::timestamptz IS NULL OR (c.created_at,c.case_id)<(%s::timestamptz,%s::uuid))
                   ORDER BY c.created_at DESC,c.case_id DESC LIMIT %s""",
                (
                    scope.organization_id,
                    scope.workspace_id,
                    filters.owner,
                    actor_id,
                    filters.status,
                    filters.status,
                    filters.status,
                    filters.due,
                    filters.due,
                    today,
                    filters.due,
                    today,
                    filters.due,
                    today,
                    today + timedelta(days=6),
                    filters.due,
                    filters.query,
                    filters.query,
                    before_time,
                    before_time,
                    before_id,
                    limit,
                ),
                prepare=True,
            ).fetchall()
        return tuple(
            CaseListEntry(
                scope, row[0], row[1], row[2], row[3], row[4], CaseStatus(row[5]), row[6], row[7], row[8], row[9]
            )
            for row in rows
        )

    def assignees(self, scope: CaseScope, *, after: str | None, limit: int) -> tuple[CaseAssignee, ...]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        position = UUID(after) if after is not None else None
        with self._transaction() as connection:
            rows = connection.execute(
                """SELECT actor_id::text,case_label,role FROM pulseiq.memberships
                   WHERE organization_id=%s AND workspace_id=%s AND status='active'
                     AND role IN ('data_steward','analyst','risk_reviewer')
                     AND (%s::uuid IS NULL OR actor_id>%s::uuid) ORDER BY actor_id LIMIT %s""",
                (scope.organization_id, scope.workspace_id, position, position, limit),
                prepare=True,
            ).fetchall()
        return tuple(CaseAssignee(scope, *row) for row in rows)

    def labels(self, scope: CaseScope, actor_ids: tuple[str, ...]) -> dict[str, str]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            rows = connection.execute(
                """SELECT actor_id::text,case_label FROM pulseiq.memberships
                   WHERE organization_id=%s AND workspace_id=%s AND status='active' AND actor_id=ANY(%s::uuid[])""",
                (scope.organization_id, scope.workspace_id, list(actor_ids)),
                prepare=True,
            ).fetchall()
        return {row[0]: row[1] for row in rows}

    def get(self, scope: CaseScope, case_id: str) -> SavedCase | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            return self._read(connection, scope, case_id)

    def replay(self, scope: CaseScope, request_id: str, actor_id: str, command_sha256: str) -> SavedCase | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        if actor_id != self._scope.actor_id:
            raise CaseError("case_access_denied")
        with self._transaction() as connection:
            return self._replay(connection, scope, request_id, actor_id, command_sha256)

    @staticmethod
    def _read(
        connection: Connection[TupleRow], scope: CaseScope, case_id: str, through_revision: int = 2000
    ) -> SavedCase | None:
        row = connection.execute(
            """SELECT validation_run_id::text, issue_ordinal, created_by::text, created_at,
                      evidence_json, encode(evidence_sha256,'hex')
               FROM pulseiq.saved_cases WHERE case_id=%s AND organization_id=%s AND workspace_id=%s""",
            (case_id, scope.organization_id, scope.workspace_id),
            prepare=True,
        ).fetchone()
        if row is None:
            return None
        records = connection.execute(
            """SELECT revision,action,actor_id::text,occurred_at,reason,owner_actor_id::text,due_date,
                      status,disposition,request_id::text,encode(command_sha256,'hex'),audit_event_id::text
               FROM pulseiq.case_events WHERE case_id=%s AND organization_id=%s AND workspace_id=%s
                 AND revision<=%s ORDER BY revision LIMIT 2000""",
            (case_id, scope.organization_id, scope.workspace_id, through_revision),
            prepare=True,
        ).fetchall()
        events = tuple(
            CaseEvent(
                record[0],
                CaseAction(record[1]),
                record[2],
                record[3],
                record[4],
                record[5],
                record[6],
                CaseStatus(record[7]),
                CaseDisposition(record[8]) if record[8] is not None else None,
                record[9],
                record[10],
                record[11],
            )
            for record in records
        )
        if not events or tuple(item.revision for item in events) != tuple(range(1, len(events) + 1)):
            raise CaseError("invalid_case_history")
        return SavedCase(case_id, scope, row[0], row[1], row[2], row[3], row[4], row[5], events)

    @classmethod
    def _replay(
        cls, connection: Connection[TupleRow], scope: CaseScope, request_id: str, actor_id: str, digest: str
    ) -> SavedCase | None:
        event = connection.execute(
            """SELECT case_id::text,revision,actor_id::text,encode(command_sha256,'hex')
               FROM pulseiq.case_events WHERE organization_id=%s AND workspace_id=%s AND request_id=%s""",
            (scope.organization_id, scope.workspace_id, request_id),
            prepare=True,
        ).fetchone()
        if event is None:
            return None
        if event[2] != actor_id or event[3] != digest:
            raise CaseError("case_request_conflict")
        return cls._read(connection, scope, event[0], event[1])

    def commit(
        self, case: SavedCase, audit: AuditEvent, *, actor: AuthenticatedActor, expected_revision: int
    ) -> SavedCase:
        self._require_scope(case.scope.organization_id, case.scope.workspace_id)
        event = case.current
        if actor.actor_id != self._scope.actor_id or event.actor_id != actor.actor_id:
            raise CaseError("case_access_denied")
        with self._transaction() as connection:
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,116))",
                (f"{case.scope.organization_id}:{case.scope.workspace_id}:{event.request_id}",),
            )
            # Lock authoritative rows, so an already committed revocation/role
            # change wins and a concurrent change serializes with this commit.
            session = connection.execute(
                """SELECT 1 FROM pulseiq.sessions WHERE session_id=%s AND actor_id=%s AND status='active'
                   AND authenticated_at<=clock_timestamp() AND expires_at>clock_timestamp()
                   AND %s::timestamptz>clock_timestamp() FOR SHARE""",
                (actor.session_id, actor.actor_id, actor.expires_at),
                prepare=True,
            ).fetchone()
            membership = connection.execute(
                """SELECT role FROM pulseiq.memberships WHERE actor_id=%s AND organization_id=%s
                   AND workspace_id=%s AND status='active' FOR SHARE""",
                (actor.actor_id, case.scope.organization_id, case.scope.workspace_id),
                prepare=True,
            ).fetchone()
            permission = {
                CaseAction.CREATED: Permission.CASE_CREATE,
                CaseAction.ASSIGN: Permission.CASE_ASSIGN,
                CaseAction.RESOLVE: Permission.CASE_RESOLVE,
            }.get(event.action, Permission.CASE_ACT)
            if session is None or membership is None or permission not in ROLE_PERMISSIONS[Role(membership[0])]:
                raise CaseError("case_access_denied")
            previous = self._replay(connection, case.scope, event.request_id, actor.actor_id, event.command_sha256)
            if previous is not None:
                return previous
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,117))", (case.case_id,))
            current = self._read(connection, case.scope, case.case_id)
            if (current.current.revision if current is not None else 0) != expected_revision:
                raise CaseError("case_revision_conflict")
            owner = connection.execute(
                """SELECT role FROM pulseiq.memberships WHERE actor_id=%s AND organization_id=%s
                   AND workspace_id=%s AND status='active' FOR SHARE""",
                (event.owner_actor_id, case.scope.organization_id, case.scope.workspace_id),
                prepare=True,
            ).fetchone()
            if owner is None or Permission.CASE_ACT not in ROLE_PERMISSIONS[Role(owner[0])]:
                raise CaseError("case_owner_ineligible")
            if current is not None and (
                case.events[:-1] != current.events
                or case.evidence_json != current.evidence_json
                or case.evidence_sha256 != current.evidence_sha256
                or case.validation_run_id != current.validation_run_id
                or case.issue_ordinal != current.issue_ordinal
                or case.created_by != current.created_by
                or case.created_at != current.created_at
            ):
                raise CaseError("invalid_case_history")
            if event.revision != expected_revision + 1 or UUID(audit.event_id) != UUID(event.audit_event_id):
                raise CaseError("invalid_case_history")
            self._insert_audit(connection, audit)
            if current is None:
                connection.execute(
                    """INSERT INTO pulseiq.saved_cases(case_id,organization_id,workspace_id,validation_run_id,
                       issue_ordinal,created_by,created_at,evidence_json,evidence_sha256)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,decode(%s,'hex'))""",
                    (
                        case.case_id,
                        case.scope.organization_id,
                        case.scope.workspace_id,
                        case.validation_run_id,
                        case.issue_ordinal,
                        case.created_by,
                        case.created_at,
                        case.evidence_json,
                        case.evidence_sha256,
                    ),
                    prepare=True,
                )
            connection.execute(
                """INSERT INTO pulseiq.case_events(case_id,organization_id,workspace_id,revision,action,actor_id,
                   occurred_at,reason,owner_actor_id,due_date,status,disposition,request_id,command_sha256,audit_event_id)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,decode(%s,'hex'),%s)""",
                (
                    case.case_id,
                    case.scope.organization_id,
                    case.scope.workspace_id,
                    event.revision,
                    event.action.value,
                    event.actor_id,
                    event.occurred_at,
                    event.reason,
                    event.owner_actor_id,
                    event.due_date,
                    event.status.value,
                    event.disposition.value if event.disposition is not None else None,
                    event.request_id,
                    event.command_sha256,
                    event.audit_event_id,
                ),
                prepare=True,
            )
            return case
