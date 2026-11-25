"""Actual request-role saved intake, replay and queued mapping transactions."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import (
    ACTOR_E,
    MEMBERSHIP_E,
    ORG_A,
    SESSION_E,
    WORKSPACE_A,
    _configure_application_role,
    _configure_worker_role,
)
from test_postgres_identity_rls import migrated_database as migrated_database

from pulseiq.datasets.activation_postgres import PostgresActivationRepository
from pulseiq.datasets.activation_service import ActivateDataset, ActivationScope, DatasetActivationService
from pulseiq.datasets.active_analysis import ActiveAnalysisService
from pulseiq.datasets.active_analysis_postgres import PostgresAnalysisContextReader
from pulseiq.datasets.artifacts_postgres import PostgresNormalizedArtifactRepository
from pulseiq.datasets.contracts import DatasetCapability
from pulseiq.datasets.malware import MalwareScanResult, MalwareScanStatus
from pulseiq.datasets.mapping import ConfirmedFieldMapping, ConfirmSchemaMapping
from pulseiq.datasets.normalization import DatasetNormalizationHandler, DatasetScanPipelineHandler
from pulseiq.datasets.scanning import DatasetScanHandler
from pulseiq.datasets.upload_contracts import (
    BeginDatasetUpload,
    CompleteDatasetUpload,
    PresignedUpload,
    StoredObjectMetadata,
)
from pulseiq.datasets.validation import DatasetValidationHandler
from pulseiq.datasets.validation_postgres import PostgresDatasetValidationRepository
from pulseiq.identity import AuthenticatedActor, AuthorizationService, PostgresIdentityRepository
from pulseiq.ingestion import GovernedConcept, normalize_csv_to_parquet
from pulseiq.intake import IntakeError, IntakeScope
from pulseiq.intake_postgres import PostgresIntakeOperations
from pulseiq.jobs import ImportJobRunner, PostgresImportJobRepository
from pulseiq.postgres import DatabaseScope


class Store:
    def __init__(self):
        self.requests = []
        self.objects = {}
        self.fail = False
        self.payloads = {}

    def create_upload(self, request):
        if self.fail:
            raise RuntimeError("Signing unavailable")
        self.requests.append(request)
        return PresignedUpload(
            "https://quarantine.s3.eu-west-1.amazonaws.com/",
            MappingProxyType({"key": request.object_key}),
            request.expires_at,
        )

    def inspect(self, key):
        return self.objects.get(key)

    def read_chunks(self, key):
        yield self.payloads[key]

    def promote_clean(self, *, source_key, destination_key, checksum_sha256):
        self.payloads[destination_key] = self.payloads[source_key]

    def store_normalized(self, *, object_key, payload, checksum_sha256, metadata):
        self.payloads[object_key] = payload

    def read_normalized(self, *, object_key, expected_sha256):
        return self.payloads[object_key]


class CleanScanner:
    def scan(self, chunks):
        assert b"".join(chunks)
        return MalwareScanResult(MalwareScanStatus.CLEAN)


def test_saved_intake_atomic_reservation_replay_completion_mapping_and_revocation(migrated_database):
    now = datetime.now(UTC)
    store = Store()
    with psycopg.connect(migrated_database, autocommit=True) as admin:
        session = admin.execute(
            "SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s", (SESSION_E,)
        ).fetchone()
    actor = AuthenticatedActor(ACTOR_E, SESSION_E, session[0], session[1], ("mfa",))
    scope = IntakeScope(ORG_A, WORKSPACE_A)
    tick = [now]
    source = b"Transaction ID,Customer ID\n0001,C1\n0002,C2\n"
    artifact = normalize_csv_to_parquet(source)
    command = BeginDatasetUpload(
        actor,
        ORG_A,
        WORKSPACE_A,
        str(uuid4()),
        "transactions.csv",
        "text/csv",
        len(source),
        artifact.source_sha256,
        str(uuid4()),
    )
    with ConnectionPool(migrated_database, min_size=1, max_size=1, configure=_configure_application_role) as pool:
        service = PostgresIntakeOperations(
            pool,
            DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A),
            signer=store,
            filename_binding_key=b"f" * 32,
            clock=lambda: tick[0],
        )
        first = service.begin(command)
        assert first == service.begin(command)
        version = first["dataset_version_id"]
        with pytest.raises(IntakeError, match="could not"):
            service.begin(replace(command, content_length=len(source) + 1))
        request = store.requests[-1]
        assert service.status(actor, scope, None)["versions"][0]["dataset_version_id"] == version
        assert service.status(actor, scope, version)["status"] == "upload_pending"
        store.objects[request.object_key] = StoredObjectMetadata(
            request.object_key, "text/csv", len(source), artifact.source_sha256
        )
        complete = CompleteDatasetUpload(actor, ORG_A, WORKSPACE_A, version, str(uuid4()))
        assert (
            service.complete(complete)
            == service.complete(complete)
            == {"dataset_version_id": version, "status": "uploaded"}
        )
        assert service.status(actor, scope, version)["jobs"][0]["type"] == "dataset.scan"
        assert service.status(actor, scope, version)["jobs"][0]["status"] == "queued"
        # Real worker pipeline/repositories, with explicitly fake object/scanner
        # infrastructure. No seeded artifact can bypass actual normalization.
        store.payloads[request.object_key] = source
        tick[0] = datetime.now(UTC)
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            scan_job = admin.execute(
                "SELECT job_id::text FROM pulseiq.import_jobs WHERE dataset_version_id=%s AND job_type='dataset.scan'",
                (version,),
            ).fetchone()[0]
        with ConnectionPool(migrated_database, min_size=1, max_size=2, configure=_configure_worker_role) as worker_pool:
            worker_jobs = PostgresImportJobRepository(worker_pool, execution_token_factory=lambda: str(uuid4()))
            pipeline = DatasetScanPipelineHandler(
                DatasetScanHandler(store, CleanScanner()),
                DatasetNormalizationHandler(
                    store, PostgresNormalizedArtifactRepository(worker_pool), clock=lambda: tick[0]
                ),
            )
            assert ImportJobRunner(worker_jobs, pipeline, clock=lambda: tick[0]).run(scan_job).outcome == "succeeded"
        assert service.status(actor, scope, version)["status"] == "mapping_required"
        status = service.status(actor, scope, version)
        assert status["schema_fingerprint"] == artifact.schema_fingerprint and len(status["fields"]) == 2
        fields = (
            ConfirmedFieldMapping.identifier(
                source_column="Transaction ID",
                normalized_column="transaction_id",
                concept=GovernedConcept.TRANSACTION_ID,
            ),
            ConfirmedFieldMapping.identifier(
                source_column="Customer ID", normalized_column="customer_id", concept=GovernedConcept.CUSTOMER_ID
            ),
        )
        mapping = ConfirmSchemaMapping(
            actor,
            ORG_A,
            WORKSPACE_A,
            version,
            artifact.schema_fingerprint,
            fields,
            str(uuid4()),
            "Confirmed the two lexical identifier fields.",
        )
        confirmed = service.confirm(mapping)
        assert confirmed["status"] == "validating"
        assert service.confirm(mapping) == confirmed
        with pytest.raises(IntakeError):
            service.confirm(replace(mapping, reason="Changed the original request intent."))
        assert service.complete(complete)["status"] == "validating"
        tick[0] = datetime.now(UTC)
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            validation_job = admin.execute(
                "SELECT job_id::text FROM pulseiq.import_jobs "
                "WHERE dataset_version_id=%s AND job_type='dataset.validate'",
                (version,),
            ).fetchone()[0]
        with ConnectionPool(migrated_database, min_size=1, max_size=2, configure=_configure_worker_role) as worker_pool:
            handler = DatasetValidationHandler(
                store, PostgresDatasetValidationRepository(worker_pool), clock=lambda: tick[0]
            )
            jobs = PostgresImportJobRepository(worker_pool, execution_token_factory=lambda: str(uuid4()))
            assert ImportJobRunner(jobs, handler, clock=lambda: tick[0]).run(validation_job).outcome == "succeeded"
        ready = service.status(actor, scope, version)
        assert ready["status"] == "ready" and ready["validation_run_id"] == validation_job
        tick[0] = datetime.now(UTC)
        db_scope = DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A)
        identity = PostgresIdentityRepository(pool, db_scope)
        authorization = AuthorizationService(identity, identity, clock=lambda: tick[0])
        activation = DatasetActivationService(
            PostgresActivationRepository(pool, db_scope), authorization, clock=lambda: tick[0]
        )
        active_scope = ActivationScope(ORG_A, WORKSPACE_A, command.dataset_id)
        capability = DatasetCapability.CUSTOMER_ANALYTICS
        preview = activation.preview(actor, active_scope, validation_run_id=validation_job, capabilities=(capability,))
        run = preview.source.run
        selected = activation.activate(
            ActivateDataset(
                actor,
                active_scope,
                validation_job,
                version,
                confirmed["mapping_version_id"],
                run.artifact_sha256,
                run.schema_fingerprint,
                (capability,),
                preview.expected_revision,
                str(uuid4()),
                "Selected the validated customer analysis source.",
            )
        )
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute("UPDATE pulseiq.memberships SET role='analyst' WHERE membership_id=%s", (MEMBERSHIP_E,))
        loaded = ActiveAnalysisService(
            activation, PostgresAnalysisContextReader(pool, db_scope), store, authorization, clock=lambda: tick[0]
        ).load(actor, active_scope, capability=capability)
        assert loaded.active.decision.activation_id == selected.decision.activation_id
        assert loaded.dataframe.to_dict("list") == {"customer_id": ["C1", "C2"], "transaction_id": ["0001", "0002"]}
        # Restore the curator role before checking the resumed intake page.
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute("UPDATE pulseiq.memberships SET role='data_steward' WHERE membership_id=%s", (MEMBERSHIP_E,))
        assert service.complete(complete)["status"] == "ready"
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            assert admin.execute(
                "SELECT count(*) FROM pulseiq.dataset_versions WHERE dataset_version_id=%s", (version,)
            ).fetchone() == (1,)
            assert admin.execute(
                "SELECT count(*) FROM pulseiq.import_jobs WHERE dataset_version_id=%s AND job_type='dataset.validate'",
                (version,),
            ).fetchone() == (1,)
            assert admin.execute(
                "SELECT count(*) FROM pulseiq.audit_events WHERE request_id=%s", (command.request_id,)
            ).fetchone() == (1,)
            admin.execute(
                "UPDATE pulseiq.memberships SET status='revoked',revoked_at=clock_timestamp() WHERE membership_id=%s",
                (MEMBERSHIP_E,),
            )
        with pytest.raises(IntakeError):
            service.status(actor, scope, version)


def test_saved_intake_quarantine_commits_and_signing_failure_rolls_back_parent(migrated_database):
    now = datetime.now(UTC)
    store = Store()
    with psycopg.connect(migrated_database, autocommit=True) as admin:
        row = admin.execute(
            "SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s", (SESSION_E,)
        ).fetchone()
    actor = AuthenticatedActor(ACTOR_E, SESSION_E, row[0], row[1], ("mfa",))
    command = BeginDatasetUpload(
        actor, ORG_A, WORKSPACE_A, str(uuid4()), "dataset.csv", "text/csv", 100, "a" * 64, str(uuid4())
    )
    with ConnectionPool(migrated_database, min_size=1, max_size=1, configure=_configure_application_role) as pool:
        service = PostgresIntakeOperations(
            pool,
            DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A),
            signer=store,
            filename_binding_key=b"f" * 32,
            clock=lambda: now,
        )
        first = service.begin(command)
        request = store.requests[-1]
        store.objects[request.object_key] = StoredObjectMetadata(request.object_key, "text/csv", 101, "a" * 64)
        assert (
            service.complete(
                CompleteDatasetUpload(actor, ORG_A, WORKSPACE_A, first["dataset_version_id"], str(uuid4()))
            )["status"]
            == "quarantined"
        )
        assert (
            service.status(actor, IntakeScope(ORG_A, WORKSPACE_A), first["dataset_version_id"])["status"]
            == "quarantined"
        )
        failed = replace(command, dataset_id=str(uuid4()), request_id=str(uuid4()))
        store.fail = True
        with pytest.raises(RuntimeError):
            service.begin(failed)
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            assert admin.execute(
                "SELECT count(*) FROM pulseiq.datasets WHERE dataset_id=%s", (failed.dataset_id,)
            ).fetchone() == (0,)
        store.fail = False
        later = PostgresIntakeOperations(
            pool,
            DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A),
            signer=store,
            filename_binding_key=b"f" * 32,
            clock=lambda: now + timedelta(minutes=11),
        )
        pending = service.begin(failed)
        with pytest.raises(IntakeError):
            later.begin(failed)
        assert pending["status"] == "upload_pending"
