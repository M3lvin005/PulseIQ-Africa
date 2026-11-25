"""Durable per-workspace scheduler with fenced leases and atomic import enqueue."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4, uuid5

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from .postgres import PostgresRequestRepository
from .recurring import ConnectionError, SourceDefinition, SourceSnapshot, reconcile, require_aware

_NAMESPACE = UUID("66a20413-b52d-48fc-a4c1-9edda4517f57")


def definition_hash(definition: SourceDefinition) -> bytes:
    return hashlib.sha256(json.dumps(asdict(definition), sort_keys=True).encode()).digest()


class QuarantineWriter(Protocol):
    def write(self, key: str, snapshot: SourceSnapshot) -> None: ...


@dataclass(frozen=True, slots=True)
class RefreshClaim:
    definition: SourceDefinition
    token: str
    previous: dict[str, str] | None
    columns: tuple[str, ...]
    checksum: bytes | None


class PostgresRecurringRepository(PostgresRequestRepository):
    def _authorize(self, connection: Connection[TupleRow], *, write: bool) -> None:
        row = connection.execute(
            """SELECT role FROM pulseiq.memberships WHERE actor_id=%s AND organization_id=%s
            AND workspace_id=%s AND status='active' FOR SHARE""",
            (self._scope.actor_id, self._scope.organization_id, self._scope.workspace_id),
        ).fetchone()
        if row is None or (write and row[0] != "data_steward"):
            raise ConnectionError("connection_access_denied")

    def register(self, definition: SourceDefinition, now: datetime) -> None:
        require_aware(now)
        self._require_scope(definition.organization_id, definition.workspace_id)
        if definition.actor_id != self._scope.actor_id:
            raise ConnectionError("connection_access_denied")
        with self._transaction() as connection:
            self._authorize(connection, write=True)
            previous = connection.execute(
                "SELECT definition_hash FROM pulseiq.recurring_sources WHERE connection_id=%s FOR UPDATE",
                (definition.connection_id,),
            ).fetchone()
            if previous is not None:
                if bytes(previous[0]) != definition_hash(definition):
                    raise ConnectionError("source_definition_changed_create_new_connection")
                return
            connection.execute(
                """INSERT INTO pulseiq.recurring_sources(connection_id,organization_id,workspace_id,actor_id,
                dataset_id,label,kind,definition_hash,interval_minutes,next_refresh_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    definition.connection_id,
                    definition.organization_id,
                    definition.workspace_id,
                    definition.actor_id,
                    definition.dataset_id,
                    definition.label,
                    definition.kind,
                    definition_hash(definition),
                    definition.interval_minutes,
                    now,
                ),
            )

    def claim(self, definition: SourceDefinition, now: datetime) -> RefreshClaim | None:
        require_aware(now)
        self._require_scope(definition.organization_id, definition.workspace_id)
        if definition.actor_id != self._scope.actor_id:
            raise ConnectionError("connection_access_denied")
        with self._transaction() as connection:
            self._authorize(connection, write=True)
            row = connection.execute(
                """SELECT row_hashes,last_columns,last_checksum,last_success_at FROM pulseiq.recurring_sources
                WHERE connection_id=%s AND definition_hash=%s AND enabled=true AND next_refresh_at<=%s
                AND (lease_until IS NULL OR lease_until<=%s) FOR UPDATE SKIP LOCKED""",
                (definition.connection_id, definition_hash(definition), now, now),
            ).fetchone()
            if row is None:
                return None
            token = str(uuid4())
            connection.execute(
                "UPDATE pulseiq.recurring_sources SET lease_token=%s,lease_until=%s WHERE connection_id=%s",
                (token, now + timedelta(minutes=5), definition.connection_id),
            )
            return RefreshClaim(
                definition,
                token,
                row[0] if row[3] is not None else None,
                tuple(row[1]),
                bytes(row[2]) if row[2] is not None else None,
            )

    def complete(self, claim: RefreshClaim, snapshot: SourceSnapshot, storage: QuarantineWriter, now: datetime) -> str:
        require_aware(now)
        definition = claim.definition
        if claim.columns and claim.columns != snapshot.columns:
            raise ConnectionError("source_schema_changed_review_required")
        changed = claim.checksum != bytes.fromhex(snapshot.checksum)
        version = str(uuid5(_NAMESPACE, claim.token))
        key = (
            f"quarantine/{definition.organization_id}/{definition.workspace_id}/"
            f"{definition.dataset_id}/{version}/original.csv"
        )
        # The network write is outside the transaction. A crash may leave a quarantine
        # object for expiry cleanup, but cannot publish a version or activate data.
        if changed:
            storage.write(key, snapshot)
        with self._transaction() as connection:
            self._authorize(connection, write=True)
            lease = connection.execute(
                """SELECT connection_id FROM pulseiq.recurring_sources WHERE connection_id=%s
                AND lease_token=%s AND lease_until>clock_timestamp() AND enabled=true FOR UPDATE""",
                (definition.connection_id, claim.token),
            ).fetchone()
            if lease is None:
                raise ConnectionError("source_lease_lost")
            if changed:
                connection.execute(
                    """INSERT INTO pulseiq.datasets(dataset_id,organization_id,workspace_id,created_by)
                    VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (definition.dataset_id, definition.organization_id, definition.workspace_id, definition.actor_id),
                )
                connection.execute(
                    """INSERT INTO pulseiq.dataset_versions(dataset_version_id,dataset_id,organization_id,workspace_id,
                    status,object_key,filename_binding,content_type,expected_bytes,expected_sha256,created_by,created_at,uploaded_at)
                    VALUES(%s,%s,%s,%s,'uploaded',%s,%s,'text/csv',%s,%s,%s,%s,%s)""",
                    (
                        version,
                        definition.dataset_id,
                        definition.organization_id,
                        definition.workspace_id,
                        key,
                        hashlib.sha256(claim.token.encode()).digest(),
                        len(snapshot.csv_bytes),
                        bytes.fromhex(snapshot.checksum),
                        definition.actor_id,
                        now,
                        now,
                    ),
                )
                connection.execute(
                    """INSERT INTO pulseiq.import_jobs(job_id,organization_id,workspace_id,dataset_version_id,job_type,
                    status,input_reference,idempotency_key,created_at)
                    VALUES(%s,%s,%s,%s,'dataset.scan','queued',%s,%s,%s)""",
                    (
                        str(uuid5(_NAMESPACE, "job:" + claim.token)),
                        definition.organization_id,
                        definition.workspace_id,
                        version,
                        Jsonb(
                            {
                                "dataset_version_id": version,
                                "object_key": key,
                                "expected_bytes": str(len(snapshot.csv_bytes)),
                                "expected_sha256": snapshot.checksum,
                            }
                        ),
                        f"dataset.scan:{version}:{snapshot.checksum}",
                        now,
                    ),
                )
            status = "import_queued" if changed else "unchanged"
            self._history(
                connection,
                definition.connection_id,
                status,
                now,
                summary=reconcile(claim.previous, snapshot),
                version=version if changed else None,
            )
            connection.execute(
                """UPDATE pulseiq.recurring_sources SET lease_token=NULL,lease_until=NULL,failures=0,last_error=NULL,
                last_checksum=%s,last_columns=%s,row_hashes=%s,last_success_at=%s,next_refresh_at=%s
                WHERE connection_id=%s""",
                (
                    bytes.fromhex(snapshot.checksum),
                    Jsonb(list(snapshot.columns)),
                    Jsonb(dict(snapshot.row_hashes)),
                    now,
                    now + timedelta(minutes=definition.interval_minutes),
                    definition.connection_id,
                ),
            )
            return status

    def fail(self, claim: RefreshClaim, error: ConnectionError, now: datetime) -> None:
        require_aware(now)
        with self._transaction() as connection:
            self._authorize(connection, write=True)
            row = connection.execute(
                "SELECT failures FROM pulseiq.recurring_sources WHERE connection_id=%s AND lease_token=%s FOR UPDATE",
                (claim.definition.connection_id, claim.token),
            ).fetchone()
            if row is None:
                return
            failures = min(5, int(row[0]) + 1)
            enabled = error.retryable and failures < 5
            self._history(connection, claim.definition.connection_id, "failed", now, error=error.code)
            connection.execute(
                """UPDATE pulseiq.recurring_sources SET lease_token=NULL,lease_until=NULL,failures=%s,last_error=%s,
                enabled=%s,next_refresh_at=%s WHERE connection_id=%s""",
                (
                    failures,
                    error.code,
                    enabled,
                    now + timedelta(minutes=min(240, 5 * 2 ** (failures - 1))),
                    claim.definition.connection_id,
                ),
            )

    def control(self, connection_id: str, action: str, now: datetime) -> None:
        require_aware(now)
        if action not in {"retry", "pause", "resume"}:
            raise ConnectionError("invalid_connection_action")
        with self._transaction() as connection:
            self._authorize(connection, write=True)
            row = connection.execute(
                """UPDATE pulseiq.recurring_sources SET enabled=%s,failures=0,next_refresh_at=%s,
                last_checksum=CASE WHEN %s THEN NULL ELSE last_checksum END,
                lease_token=NULL,lease_until=NULL WHERE connection_id=%s AND actor_id=%s RETURNING connection_id""",
                (action != "pause", now, action == "retry", connection_id, self._scope.actor_id),
            ).fetchone()
            if row is None:
                raise ConnectionError("connection_not_found")
            self._history(
                connection,
                connection_id,
                {"retry": "recovery_requested", "pause": "paused", "resume": "resumed"}[action],
                now,
            )

    def status(self, now: datetime) -> dict[str, Any]:
        require_aware(now)
        with self._transaction() as connection:
            self._authorize(connection, write=False)
            sources = connection.execute(
                """SELECT connection_id::text,label,kind,enabled,next_refresh_at,last_success_at,failures,last_error,
                lease_until,actor_id::text,interval_minutes,
                (SELECT v.status FROM pulseiq.recurring_runs r JOIN pulseiq.dataset_versions v
                 ON v.dataset_version_id=r.dataset_version_id WHERE r.connection_id=s.connection_id
                 ORDER BY r.occurred_at DESC,r.run_id DESC LIMIT 1)
                FROM pulseiq.recurring_sources s
                ORDER BY label,connection_id LIMIT 200"""
            ).fetchall()
            runs = connection.execute(
                """SELECT r.run_id::text,r.connection_id::text,r.occurred_at,r.status,r.dataset_version_id::text,
                r.summary,r.error_code,v.status
                FROM pulseiq.recurring_runs r LEFT JOIN pulseiq.dataset_versions v
                ON v.dataset_version_id=r.dataset_version_id
                ORDER BY r.occurred_at DESC,r.run_id DESC LIMIT 200"""
            ).fetchall()
            result: dict[str, Any] = {
                "sources": [
                    dict(
                        zip(
                            (
                                "connection_id",
                                "label",
                                "kind",
                                "enabled",
                                "next_refresh_at",
                                "last_success_at",
                                "failures",
                                "error_code",
                                "lease_until",
                                "actor_id",
                                "interval_minutes",
                                "import_status",
                            ),
                            row,
                            strict=True,
                        )
                    )
                    for row in sources
                ],
                "history": [
                    dict(
                        zip(
                            (
                                "run_id",
                                "connection_id",
                                "occurred_at",
                                "status",
                                "dataset_version_id",
                                "summary",
                                "error_code",
                                "import_status",
                            ),
                            row,
                            strict=True,
                        )
                    )
                    for row in runs
                ],
                "observed_at": now,
            }
            for source in result["sources"]:
                last = source["last_success_at"]
                source["stale"] = bool(
                    source["enabled"]
                    and (
                        now > last + timedelta(minutes=2 * source["interval_minutes"])
                        if last is not None
                        else now > source["next_refresh_at"] + timedelta(minutes=source["interval_minutes"])
                    )
                )
            return result

    def _history(
        self,
        connection: Connection[TupleRow],
        connection_id: str,
        status: str,
        now: datetime,
        *,
        summary: dict[str, int | bool] | None = None,
        version: str | None = None,
        error: str | None = None,
    ) -> None:
        connection.execute(
            """INSERT INTO pulseiq.recurring_runs(run_id,organization_id,workspace_id,connection_id,occurred_at,status,
            dataset_version_id,summary,error_code) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                str(uuid4()),
                self._scope.organization_id,
                self._scope.workspace_id,
                connection_id,
                now,
                status,
                version,
                Jsonb(summary or {}),
                error,
            ),
        )
