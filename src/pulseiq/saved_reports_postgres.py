"""Scoped report history and atomic append with current request authorization."""

from __future__ import annotations

from typing import Any

from psycopg import sql

from .audit import AuditEvent
from .datasets.activation_service import ActivationScope
from .identity import AuthenticatedActor
from .postgres import PostgresRequestRepository
from .saved_reports import SavedReport, SavedReportError

_COLUMNS = """report_id::text,activation_id::text,activation_revision,actor_id::text,created_at,
request_id::text,encode(command_sha256,'hex'),audit_event_id::text,snapshot_json,
encode(snapshot_sha256,'hex'),document_html,encode(document_sha256,'hex'),document_nonce"""


def _decode(scope: ActivationScope, row: tuple[Any, ...]) -> SavedReport:
    return SavedReport(row[0], scope, *row[1:])


class PostgresSavedReportRepository(PostgresRequestRepository):
    def replay(self, scope: ActivationScope, actor_id: str, request_id: str, digest: str) -> SavedReport | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            row = connection.execute(
                sql.SQL("""SELECT {} FROM pulseiq.saved_reports
                WHERE organization_id=%s AND workspace_id=%s AND request_id=%s""").format(sql.SQL(_COLUMNS)),
                (scope.organization_id, scope.workspace_id, request_id),
                prepare=True,
            ).fetchone()
        if row is None:
            return None
        if row[3] != actor_id or row[6] != digest:
            raise SavedReportError("report_request_conflict")
        value = _decode(scope, row)
        # Dataset identity participates in the signed command; a request key
        # cannot be reused under another dataset in the same workspace.
        if value.command_sha256 != digest:
            raise SavedReportError("report_request_conflict")
        return value

    def get(self, scope: ActivationScope, report_id: str) -> SavedReport | None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            row = connection.execute(
                sql.SQL("""SELECT {} FROM pulseiq.saved_reports WHERE organization_id=%s AND workspace_id=%s
                AND dataset_id=%s AND report_id=%s""").format(sql.SQL(_COLUMNS)),
                (scope.organization_id, scope.workspace_id, scope.dataset_id, report_id),
                prepare=True,
            ).fetchone()
        return _decode(scope, row) if row else None

    def list(self, scope: ActivationScope, *, after: str | None, limit: int) -> tuple[SavedReport, ...]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            rows = connection.execute(
                sql.SQL("""SELECT {} FROM pulseiq.saved_reports WHERE organization_id=%s AND workspace_id=%s
                AND dataset_id=%s AND (%s::uuid IS NULL OR (created_at,report_id)<(
                  SELECT created_at,report_id FROM pulseiq.saved_reports WHERE organization_id=%s AND workspace_id=%s
                  AND dataset_id=%s AND report_id=%s::uuid))
                  ORDER BY created_at DESC,report_id DESC LIMIT %s""").format(sql.SQL(_COLUMNS)),
                (
                    scope.organization_id,
                    scope.workspace_id,
                    scope.dataset_id,
                    after,
                    scope.organization_id,
                    scope.workspace_id,
                    scope.dataset_id,
                    after,
                    limit,
                ),
                prepare=True,
            ).fetchall()
        return tuple(_decode(scope, row) for row in rows)

    def commit(self, report: SavedReport, audit: AuditEvent, *, actor: AuthenticatedActor) -> SavedReport:
        scope = report.scope
        self._require_scope(scope.organization_id, scope.workspace_id)
        if actor.actor_id != self._scope.actor_id or report.actor_id != actor.actor_id:
            raise SavedReportError("permission_required")
        with self._transaction() as connection:
            session = connection.execute(
                """SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s AND actor_id=%s
                AND status='active' AND authenticated_at<=clock_timestamp() AND expires_at>clock_timestamp()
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
            if (
                session is None
                or member is None
                or member[0] not in ("analyst", "risk_reviewer")
                or "mfa" not in actor.authentication_methods
                or int(session[0].timestamp()) != int(actor.authenticated_at.timestamp())
                or int(session[1].timestamp()) != int(actor.expires_at.timestamp())
            ):
                raise SavedReportError("permission_required")
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,118))",
                (f"{scope.organization_id}:{scope.workspace_id}:{report.request_id}",),
            )
            old = connection.execute(
                sql.SQL("""SELECT {} FROM pulseiq.saved_reports
                WHERE organization_id=%s AND workspace_id=%s AND request_id=%s""").format(sql.SQL(_COLUMNS)),
                (scope.organization_id, scope.workspace_id, report.request_id),
            ).fetchone()
            if old is not None:
                previous = _decode(scope, old)
                if previous.actor_id != actor.actor_id or previous.command_sha256 != report.command_sha256:
                    raise SavedReportError("report_request_conflict")
                return previous
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,119))",
                (f"{scope.organization_id}:{scope.workspace_id}:{scope.dataset_id}",),
            )
            # The dataset advisory lock is shared with activation writes. A row
            # lock would additionally apply the steward-only UPDATE RLS policy
            # and hide the pointer from legitimate analyst report authors.
            pointer = connection.execute(
                """SELECT revision,activation_id::text FROM pulseiq.dataset_active_pointers
                WHERE organization_id=%s AND workspace_id=%s AND dataset_id=%s""",
                (scope.organization_id, scope.workspace_id, scope.dataset_id),
            ).fetchone()
            if pointer != (report.activation_revision, report.activation_id):
                raise SavedReportError("analysis_activation_changed")
            source = connection.execute(
                """SELECT v.status FROM pulseiq.dataset_activations a JOIN pulseiq.dataset_versions v
                ON v.dataset_version_id=a.dataset_version_id WHERE a.activation_id=%s FOR SHARE OF v""",
                (report.activation_id,),
            ).fetchone()
            if source is None or source[0] not in ("ready", "active"):
                raise SavedReportError("analysis_source_ineligible")
            self._insert_audit(connection, audit)
            connection.execute(
                """INSERT INTO pulseiq.saved_reports(report_id,organization_id,workspace_id,dataset_id,
                activation_id,activation_revision,actor_id,created_at,request_id,command_sha256,audit_event_id,
                snapshot_json,snapshot_sha256,document_html,document_sha256,document_nonce)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,decode(%s,'hex'),%s,%s,decode(%s,'hex'),%s,decode(%s,'hex'),%s)""",
                (
                    report.report_id,
                    scope.organization_id,
                    scope.workspace_id,
                    scope.dataset_id,
                    report.activation_id,
                    report.activation_revision,
                    report.actor_id,
                    report.created_at,
                    report.request_id,
                    report.command_sha256,
                    report.audit_event_id,
                    report.snapshot_json,
                    report.snapshot_sha256,
                    report.document_html,
                    report.document_sha256,
                    report.document_nonce,
                ),
                prepare=True,
            )
        return report

    def list_workspace(self, scope: ActivationScope, *, after: str | None, limit: int) -> tuple[SavedReport, ...]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            rows = connection.execute(
                sql.SQL("""SELECT dataset_id::text,{} FROM pulseiq.saved_reports
                WHERE organization_id=%s AND workspace_id=%s AND (%s::uuid IS NULL OR (created_at,report_id)<(
                  SELECT created_at,report_id FROM pulseiq.saved_reports WHERE organization_id=%s AND workspace_id=%s
                  AND report_id=%s::uuid)) ORDER BY created_at DESC,report_id DESC LIMIT %s""").format(
                    sql.SQL(_COLUMNS)
                ),
                (
                    scope.organization_id,
                    scope.workspace_id,
                    after,
                    scope.organization_id,
                    scope.workspace_id,
                    after,
                    limit,
                ),
                prepare=True,
            ).fetchall()
        return tuple(
            _decode(ActivationScope(scope.organization_id, scope.workspace_id, row[0]), row[1:]) for row in rows
        )
