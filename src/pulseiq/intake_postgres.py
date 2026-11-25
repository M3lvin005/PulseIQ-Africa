"""Request-role saved intake with atomic reservation and mapping replay."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4, uuid5

from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from .datasets.mapping import ConfirmSchemaMapping, SchemaMappingService
from .datasets.mapping_postgres import PostgresSchemaMappingRepository
from .datasets.postgres import PostgresDatasetUploadRepository
from .datasets.upload_contracts import (
    BeginDatasetUpload,
    CompleteDatasetUpload,
    DatasetVersionStatus,
    QuarantineUploadRequest,
)
from .datasets.upload_ports import QuarantineObjectStore
from .datasets.uploads import DatasetUploadError, DatasetUploadService
from .datasets.validation_postgres import read_validation_context
from .identity import (
    AuthenticatedActor,
    AuthorizationRequest,
    AuthorizationService,
    Permission,
    PostgresIdentityRepository,
    ResourceScope,
)
from .intake import IntakeError, IntakeScope
from .postgres import DatabaseScope, PostgresRequestRepository

_NAMESPACE = UUID("b451eec9-c0c9-42dc-936b-513cf485d36c")


class _BoundUploads(PostgresDatasetUploadRepository):
    def __init__(
        self, pool: ConnectionPool[Connection[TupleRow]], scope: DatabaseScope, connection: Connection[TupleRow]
    ) -> None:
        super().__init__(pool, scope)
        self._connection = connection

    @contextmanager
    def _transaction(self) -> Iterator[Connection[TupleRow]]:
        yield self._connection


class _BoundMapping(PostgresSchemaMappingRepository):
    def __init__(
        self, pool: ConnectionPool[Connection[TupleRow]], scope: DatabaseScope, connection: Connection[TupleRow]
    ) -> None:
        super().__init__(pool, scope)
        self._connection = connection

    @contextmanager
    def _transaction(self) -> Iterator[Connection[TupleRow]]:
        yield self._connection


class _BoundIdentity(PostgresIdentityRepository):
    def __init__(
        self, pool: ConnectionPool[Connection[TupleRow]], scope: DatabaseScope, connection: Connection[TupleRow]
    ) -> None:
        super().__init__(pool, scope)
        self._connection = connection

    @contextmanager
    def _transaction(self) -> Iterator[Connection[TupleRow]]:
        yield self._connection


class PostgresIntakeOperations(PostgresRequestRepository):
    """All mutation authorization and source writes share one locked transaction.

    Presigned upload forms are generated again only during the original ten-minute
    window. A retry never creates a second dataset version or validation job.
    """

    def __init__(
        self,
        pool: ConnectionPool[Connection[TupleRow]],
        scope: DatabaseScope,
        *,
        signer: QuarantineObjectStore,
        filename_binding_key: bytes,
        clock: Callable[[], datetime],
    ) -> None:
        super().__init__(pool, scope)
        if len(filename_binding_key) < 32:
            raise ValueError("Independent filename binding key is required.")
        self._signer, self._filename_key, self._clock = signer, filename_binding_key, clock

    def _authorize(
        self, connection: Connection[TupleRow], actor: AuthenticatedActor, permission: Permission
    ) -> AuthorizationService:
        if actor.actor_id != self._scope.actor_id:
            raise IntakeError("intake_access_denied")
        session = connection.execute(
            """SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s AND actor_id=%s
               AND status='active' AND authenticated_at<=clock_timestamp()
               AND expires_at>clock_timestamp() FOR SHARE""",
            (actor.session_id, actor.actor_id),
        ).fetchone()
        member = connection.execute(
            """SELECT membership_id FROM pulseiq.memberships WHERE actor_id=%s AND organization_id=%s
               AND workspace_id=%s AND status='active' FOR SHARE""",
            (actor.actor_id, self._scope.organization_id, self._scope.workspace_id),
        ).fetchone()
        if (
            session is None
            or member is None
            or int(session[0].timestamp()) != int(actor.authenticated_at.timestamp())
            or int(session[1].timestamp()) != int(actor.expires_at.timestamp())
        ):
            raise IntakeError("intake_access_denied")
        identity = _BoundIdentity(self._pool, self._scope, connection)
        authorization = AuthorizationService(identity, identity, clock=self._clock)
        decision = authorization.authorize(
            AuthorizationRequest(
                actor,
                permission,
                ResourceScope(
                    self._scope.organization_id, self._scope.workspace_id, "workspace", self._scope.workspace_id
                ),
            )
        )
        if not decision.allowed:
            raise IntakeError("intake_access_denied")
        return authorization

    def check_access(self, actor: AuthenticatedActor, scope: IntakeScope) -> None:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            self._authorize(connection, actor, Permission.DATASET_UPLOAD)

    def _lock(self, connection: Connection[TupleRow], request_id: str) -> None:
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,118))",
            (f"{self._scope.organization_id}:{self._scope.workspace_id}:{request_id}",),
        )

    def _identity(self, kind: str, request_id: str, actor_id: str) -> str:
        return str(
            uuid5(
                _NAMESPACE, f"{self._scope.organization_id}:{self._scope.workspace_id}:{actor_id}:{kind}:{request_id}"
            )
        )

    def _uploads(
        self, connection: Connection[TupleRow], authorization: AuthorizationService, version_id: str
    ) -> DatasetUploadService:
        return DatasetUploadService(
            _BoundUploads(self._pool, self._scope, connection),
            self._signer,
            authorization,
            filename_binding_key=self._filename_key,
            clock=self._clock,
            dataset_version_id_factory=lambda: version_id,
            audit_event_id_factory=lambda: str(uuid4()),
        )

    def begin(self, command: BeginDatasetUpload) -> dict[str, Any]:
        self._require_scope(command.organization_id, command.workspace_id)
        version_id = self._identity("upload", command.request_id, command.actor.actor_id)
        with self._transaction() as connection:
            auth = self._authorize(connection, command.actor, Permission.DATASET_UPLOAD)
            self._lock(connection, command.request_id)
            request = connection.execute(
                """SELECT target_id::text FROM pulseiq.audit_events WHERE organization_id=%s
                AND workspace_id=%s AND request_id=%s AND action='dataset.upload_reserved'""",
                (command.organization_id, command.workspace_id, command.request_id),
            ).fetchone()
            if request is not None and request[0] != version_id:
                raise IntakeError("intake_request_conflict")
            repository = _BoundUploads(self._pool, self._scope, connection)
            previous = repository.get_in_scope(
                dataset_version_id=version_id,
                organization_id=command.organization_id,
                workspace_id=command.workspace_id,
            )
            if previous is not None:
                binding = (
                    "hmac-sha256:"
                    + hmac.new(
                        self._filename_key, command.source_filename.strip().casefold().encode(), hashlib.sha256
                    ).hexdigest()
                )
                if (
                    previous.dataset_id,
                    previous.created_by,
                    previous.content_type,
                    previous.expected_bytes,
                    previous.expected_sha256,
                    previous.filename_binding,
                ) != (
                    command.dataset_id,
                    command.actor.actor_id,
                    command.content_type.casefold(),
                    command.content_length,
                    command.checksum_sha256.casefold(),
                    binding,
                ):
                    raise IntakeError("intake_request_conflict")
                if previous.status is not DatasetVersionStatus.UPLOAD_PENDING:
                    return {
                        "dataset_id": previous.dataset_id,
                        "dataset_version_id": version_id,
                        "status": previous.status.value,
                        "upload": None,
                    }
                expiry = previous.created_at + timedelta(minutes=10)
                if self._clock() >= expiry:
                    raise IntakeError("upload_reservation_expired")
                upload = self._signer.create_upload(
                    QuarantineUploadRequest(
                        previous.object_key,
                        previous.content_type,
                        previous.expected_bytes,
                        previous.expected_sha256,
                        expiry,
                    )
                )
            else:
                connection.execute(
                    """INSERT INTO pulseiq.datasets(dataset_id,organization_id,workspace_id,created_by)
                    VALUES(%s,%s,%s,%s) ON CONFLICT (dataset_id) DO NOTHING""",
                    (command.dataset_id, command.organization_id, command.workspace_id, command.actor.actor_id),
                )
                result = self._uploads(connection, auth, version_id).begin_upload(command)
                previous, upload = result.version, result.upload
            return {
                "dataset_id": previous.dataset_id,
                "dataset_version_id": version_id,
                "status": previous.status.value,
                "upload": {
                    "url": upload.url,
                    "fields": dict(upload.fields),
                    "expires_at": upload.expires_at.astimezone(UTC).isoformat(),
                },
            }

    def complete(self, command: CompleteDatasetUpload) -> dict[str, Any]:
        self._require_scope(command.organization_id, command.workspace_id)
        with self._transaction() as connection:
            auth = self._authorize(connection, command.actor, Permission.DATASET_UPLOAD)
            self._lock(connection, command.request_id)
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,119))", (command.dataset_version_id,))
            repository = _BoundUploads(self._pool, self._scope, connection)
            version = repository.get_in_scope(
                dataset_version_id=command.dataset_version_id,
                organization_id=command.organization_id,
                workspace_id=command.workspace_id,
            )
            if version is None:
                raise IntakeError("intake_version_unavailable")
            # Completion retries may arrive after the real worker has advanced.
            if version.status not in (DatasetVersionStatus.UPLOAD_PENDING, DatasetVersionStatus.UPLOADED):
                return {"dataset_version_id": version.dataset_version_id, "status": version.status.value}
            try:
                result = self._uploads(connection, auth, command.dataset_version_id).complete_upload(command)
            except DatasetUploadError as error:
                if error.code != "upload_metadata_mismatch":
                    raise
                # Quarantine is intentionally committed, never rolled back with
                # the expected metadata denial raised by the domain service.
                return {"dataset_version_id": version.dataset_version_id, "status": "quarantined"}
            return {"dataset_version_id": result.version.dataset_version_id, "status": result.version.status.value}

    def confirm(self, command: ConfirmSchemaMapping) -> dict[str, Any]:
        command = replace(command, fields=tuple(sorted(command.fields, key=lambda field: field.normalized_column)))
        self._require_scope(command.organization_id, command.workspace_id)
        with self._transaction() as connection:
            auth = self._authorize(connection, command.actor, Permission.DATASET_MANAGE)
            self._lock(connection, command.request_id)
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,119))", (command.dataset_version_id,))
            previous = connection.execute(
                """SELECT mapping_version_id::text,dataset_version_id::text,confirmed_by::text,
                reason,encode(schema_fingerprint,'hex') FROM pulseiq.schema_mapping_versions
                WHERE organization_id=%s AND workspace_id=%s AND request_id=%s""",
                (command.organization_id, command.workspace_id, command.request_id),
            ).fetchone()
            if previous is not None:
                context = read_validation_context(
                    connection,
                    dataset_version_id=previous[1],
                    mapping_version_id=previous[0],
                    organization_id=command.organization_id,
                    workspace_id=command.workspace_id,
                )
                if context is None or (
                    previous[1],
                    previous[2],
                    previous[3],
                    previous[4],
                    tuple(sorted(context.mapping.fields, key=lambda field: field.normalized_column)),
                ) != (
                    command.dataset_version_id,
                    command.actor.actor_id,
                    command.reason,
                    command.schema_fingerprint,
                    command.fields,
                ):
                    raise IntakeError("intake_request_conflict")
                return {
                    "dataset_version_id": previous[1],
                    "mapping_version_id": previous[0],
                    "status": context.status.value,
                }
            result = SchemaMappingService(
                _BoundMapping(self._pool, self._scope, connection),
                auth,
                clock=self._clock,
                mapping_version_id_factory=lambda: self._identity(
                    "mapping", command.request_id, command.actor.actor_id
                ),
                validation_job_id_factory=lambda: str(uuid4()),
                audit_event_id_factory=lambda: str(uuid4()),
            ).confirm(command)
            return {
                "dataset_version_id": result.mapping.dataset_version_id,
                "mapping_version_id": result.mapping.mapping_version_id,
                "status": result.dataset_status.value,
            }

    def status(self, actor: AuthenticatedActor, scope: IntakeScope, version_id: str | None) -> dict[str, Any]:
        self._require_scope(scope.organization_id, scope.workspace_id)
        with self._transaction() as connection:
            self._authorize(connection, actor, Permission.DATASET_UPLOAD)
            rows = connection.execute(
                """SELECT dataset_version_id::text,dataset_id::text,status,created_at,failure_code
                FROM pulseiq.dataset_versions WHERE organization_id=%s AND workspace_id=%s
                AND (%s::uuid IS NULL OR dataset_version_id=%s::uuid)
                ORDER BY created_at DESC,dataset_version_id DESC LIMIT 50""",
                (scope.organization_id, scope.workspace_id, version_id, version_id),
            ).fetchall()
            if version_id is not None and not rows:
                raise IntakeError("intake_version_unavailable")
            versions = [
                {
                    "dataset_version_id": row[0],
                    "dataset_id": row[1],
                    "status": row[2],
                    "created_at": row[3].astimezone(UTC).isoformat(),
                    "failure_code": row[4],
                }
                for row in rows
            ]
            if version_id is None:
                return {"versions": versions}
            context = _BoundMapping(self._pool, self._scope, connection).get_context(
                dataset_version_id=version_id, organization_id=scope.organization_id, workspace_id=scope.workspace_id
            )
            runs = connection.execute(
                """SELECT validation_run_id::text FROM pulseiq.validation_runs
                WHERE organization_id=%s AND workspace_id=%s AND dataset_version_id=%s
                ORDER BY completed_at DESC LIMIT 1""",
                (scope.organization_id, scope.workspace_id, version_id),
            ).fetchone()
            jobs = connection.execute(
                """SELECT job_type,status,attempts,error_code FROM pulseiq.import_jobs
                WHERE organization_id=%s AND workspace_id=%s AND dataset_version_id=%s
                ORDER BY created_at DESC LIMIT 10""",
                (scope.organization_id, scope.workspace_id, version_id),
            ).fetchall()
            return {
                **versions[0],
                "schema_fingerprint": context.schema_fingerprint if context else None,
                "fields": [
                    {"source_column": field.source_column, "normalized_column": field.normalized_column}
                    for field in context.fields
                ]
                if context
                else [],
                "validation_run_id": runs[0] if runs else None,
                "jobs": [{"type": job[0], "status": job[1], "attempts": job[2], "error_code": job[3]} for job in jobs],
            }
