"""Actor-only directory reads and exact-tenant validation-run reads under RLS."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from pulseiq.identity import Membership, MembershipStatus, Role, SessionRecord, SessionStatus
from pulseiq.postgres import PostgresRequestRepository
from pulseiq.workspaces import ValidationRunEntry, ValidationRunPage, WorkspaceEntry, WorkspacePage


class PostgresWorkspaceDirectory:
    def __init__(self, pool: ConnectionPool[Connection[TupleRow]], *, actor_id: str) -> None:
        UUID(actor_id)
        self._pool, self._actor = pool, actor_id

    @contextmanager
    def _transaction(self) -> Iterator[Connection[TupleRow]]:
        with self._pool.connection() as connection, connection.transaction():
            for name, value in (("actor_id", self._actor), ("organization_id", ""), ("workspace_id", "")):
                connection.execute("SELECT set_config(%s, %s, true)", (f"pulseiq.{name}", value), prepare=True)
            yield connection

    def find_active_session(self, *, session_id: str, actor_id: str, active_at: datetime) -> SessionRecord | None:
        if actor_id != self._actor:
            return None
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT session_id::text, actor_id::text, authenticated_at, expires_at, revision "
                "FROM pulseiq.sessions WHERE session_id = %s AND actor_id = %s AND status = 'active' "
                "AND authenticated_at <= %s AND expires_at > %s",
                (session_id, actor_id, active_at, active_at),
                prepare=True,
            ).fetchone()
        return SessionRecord(row[0], row[1], row[2], row[3], SessionStatus.ACTIVE, row[4]) if row else None

    def list_workspaces(self, *, actor_id: str, after: str | None, limit: int) -> WorkspacePage:
        if actor_id != self._actor or not 1 <= limit <= 50:
            raise ValueError("Invalid directory scope or bounds.")
        if after is not None:
            UUID(after)
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT membership.membership_id::text, membership.organization_id::text,
                       membership.workspace_id::text, membership.role, membership.revision,
                       membership.activated_at, organization.display_name, workspace.display_name
                FROM pulseiq.memberships AS membership
                JOIN pulseiq.organizations AS organization USING (organization_id)
                JOIN pulseiq.workspaces AS workspace USING (organization_id, workspace_id)
                WHERE membership.actor_id = %s AND membership.status = 'active'
                  AND (%s::uuid IS NULL OR membership.membership_id > %s::uuid)
                ORDER BY membership.membership_id LIMIT %s
                """,
                (actor_id, after, after, limit + 1),
                prepare=True,
            ).fetchall()
        entries = tuple(
            WorkspaceEntry(
                Membership(
                    row[0], actor_id, row[1], row[2], Role(row[3]), MembershipStatus.ACTIVE, int(row[4]), row[5]
                ),
                row[6],
                row[7],
            )
            for row in rows[:limit]
        )
        return WorkspacePage(entries, entries[-1].membership.membership_id if len(rows) > limit else None)


class PostgresValidationRunDirectory(PostgresRequestRepository):
    def list_runs(self, *, after: str | None, limit: int) -> ValidationRunPage:
        if not 1 <= limit <= 50:
            raise ValueError("Invalid run page bounds.")
        position: tuple[datetime | None, str | None] = (None, None)
        if after is not None:
            stamp, identifier = after.split("|", 1)
            moment = datetime.fromisoformat(stamp)
            if moment.tzinfo is None:
                raise ValueError("Run cursor time must be aware.")
            position = (moment, str(UUID(identifier)))
        with self._transaction() as connection:
            names = connection.execute(
                "SELECT organization.display_name, workspace.display_name FROM pulseiq.workspaces AS workspace "
                "JOIN pulseiq.organizations AS organization USING (organization_id) "
                "WHERE workspace.organization_id = %s AND workspace.workspace_id = %s",
                (self._scope.organization_id, self._scope.workspace_id),
                prepare=True,
            ).fetchone()
            if names is None:
                raise ValueError("Workspace unavailable.")
            rows = connection.execute(
                """
                SELECT validation_run_id::text, dataset_version_id::text, completed_at, row_count,
                       composite_score, block_count, warn_count,
                       (SELECT dataset_id::text FROM pulseiq.dataset_versions version
                        WHERE version.dataset_version_id=validation_runs.dataset_version_id)
                FROM pulseiq.validation_runs WHERE organization_id = %s AND workspace_id = %s
                  AND (%s::timestamptz IS NULL OR (completed_at, validation_run_id) < (%s::timestamptz, %s::uuid))
                ORDER BY completed_at DESC, validation_run_id DESC LIMIT %s
                """,
                (
                    self._scope.organization_id,
                    self._scope.workspace_id,
                    position[0],
                    position[0],
                    position[1],
                    limit + 1,
                ),
                prepare=True,
            ).fetchall()
        entries = tuple(
            ValidationRunEntry(row[0], row[1], row[2], int(row[3]), float(row[4]), row[5], row[6], row[7])
            for row in rows[:limit]
        )
        next_after = (
            f"{entries[-1].completed_at.isoformat()}|{entries[-1].validation_run_id}" if len(rows) > limit else None
        )
        return ValidationRunPage(names[0], names[1], entries, next_after)
