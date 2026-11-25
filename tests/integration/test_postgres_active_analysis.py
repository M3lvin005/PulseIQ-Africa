"""Request-role exact-source reads against the disposable PostgreSQL fixture."""

import json
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from uuid import uuid4

import psycopg
import pytest
from asgi_helpers import request as asgi_request
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import (
    ACTOR_B,
    ACTOR_E,
    MEMBERSHIP_E,
    ORG_A,
    ORG_B,
    SESSION_B,
    SESSION_E,
    WORKSPACE_A,
    WORKSPACE_B,
    _configure_application_role,
    _configure_worker_role,
)
from test_postgres_identity_rls import (
    migrated_database as migrated_database,
)

from pulseiq.datasets.activation_postgres import PostgresActivationRepository
from pulseiq.datasets.activation_service import ActivateDataset, ActivationScope, DatasetActivationService
from pulseiq.datasets.active_analysis import ActiveAnalysisError, ValidatedAnalysisReader
from pulseiq.datasets.active_analysis_postgres import PostgresAnalysisContextReader
from pulseiq.datasets.contracts import DatasetCapability
from pulseiq.datasets.validation import DatasetValidationHandler
from pulseiq.datasets.validation_postgres import PostgresDatasetValidationRepository
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import (
    AuthenticatedActor,
    AuthorizationService,
    DatabaseScope,
    Permission,
    PostgresIdentityRepository,
)
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.ingestion import normalize_csv_to_parquet
from pulseiq.jobs import ImportJobClaim
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitService
from pulseiq.saved_analysis_api import create_saved_analysis_application, postgres_saved_analysis_services


def test_request_context_reads_exact_mapping_and_isolates_reused_pool(migrated_database: str) -> None:
    now = datetime.now(UTC)
    dataset, version, mapping, run_id = (str(uuid4()) for _ in range(4))
    scope = ActivationScope(ORG_A, WORKSPACE_A, dataset)
    payload = b"Customer ID,Region\n0001,West\n0002,East\n"
    artifact = normalize_csv_to_parquet(payload)
    object_key = f"normalized/{ORG_A}/{WORKSPACE_A}/{dataset}/{version}/data.parquet"
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO pulseiq.datasets(dataset_id,organization_id,workspace_id,created_by) VALUES(%s,%s,%s,%s)",
            (dataset, ORG_A, WORKSPACE_A, ACTOR_E),
        )
        connection.execute(
            """INSERT INTO pulseiq.dataset_versions(
                dataset_version_id,dataset_id,organization_id,workspace_id,status,object_key,
                filename_binding,content_type,expected_bytes,expected_sha256,created_by)
                VALUES(%s,%s,%s,%s,'validating',%s,decode(repeat('ab',32),'hex'),'text/csv',%s,%s,%s)""",
            (
                version,
                dataset,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{dataset}/{version}/original.csv",
                len(payload),
                bytes.fromhex(artifact.source_sha256),
                ACTOR_E,
            ),
        )
        connection.execute(
            """INSERT INTO pulseiq.dataset_artifacts(
                dataset_version_id,organization_id,workspace_id,object_key,source_sha256,artifact_sha256,
                schema_fingerprint,row_count,column_count,normalization_version,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'1',%s)""",
            (
                version,
                ORG_A,
                WORKSPACE_A,
                object_key,
                bytes.fromhex(artifact.source_sha256),
                bytes.fromhex(artifact.parquet_sha256),
                bytes.fromhex(artifact.schema_fingerprint),
                artifact.rows,
                artifact.columns,
                now,
            ),
        )
        connection.execute(
            """INSERT INTO pulseiq.dataset_artifact_fields(
                dataset_version_id,position,source_column,normalized_column,physical_type,nullable)
                VALUES(%s,1,'Customer ID','customer_id','string',false),
                      (%s,2,'Region','region','string',false)""",
            (version, version),
        )
        connection.execute(
            """INSERT INTO pulseiq.schema_mapping_versions(
                mapping_version_id,organization_id,workspace_id,dataset_id,dataset_version_id,
                schema_fingerprint,confirmed_by,confirmed_at,request_id,reason)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'Confirmed exact customer identifier semantics.')""",
            (
                mapping,
                ORG_A,
                WORKSPACE_A,
                dataset,
                version,
                bytes.fromhex(artifact.schema_fingerprint),
                ACTOR_E,
                now,
                str(uuid4()),
            ),
        )
        connection.execute(
            """INSERT INTO pulseiq.schema_mapping_fields(
                mapping_version_id,dataset_version_id,source_column,normalized_column,governed_concept,
                target_type,nullable,unit_semantics,currency_mode,period_semantics,amount_direction,time_semantics)
                VALUES(%s,%s,'Customer ID','customer_id','customer_id','string',false,'identifier',
                       'not_applicable','not_applicable','not_applicable','not_applicable')""",
            (mapping, version),
        )

    class ExactStorage:
        reads = 0

        def read_normalized(self, *, object_key: str, expected_sha256: str) -> bytes:
            assert object_key.endswith(f"/{dataset}/{version}/data.parquet")
            assert expected_sha256 == artifact.parquet_sha256
            self.reads += 1
            return artifact.payload

    storage = ExactStorage()
    with ConnectionPool(conninfo=migrated_database, min_size=1, max_size=1, configure=_configure_worker_role) as pool:
        repository = PostgresDatasetValidationRepository(pool)
        handler = DatasetValidationHandler(storage, repository, clock=lambda: now)
        handler.execute(
            ImportJobClaim(
                job_id=run_id,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                dataset_version_id=version,
                job_type="dataset.validate",
                input_reference=MappingProxyType(
                    {
                        "dataset_version_id": version,
                        "mapping_version_id": mapping,
                        "schema_fingerprint": artifact.schema_fingerprint,
                    }
                ),
                attempts=1,
                execution_token=str(uuid4()),
                leased_until=now + timedelta(minutes=5),
            )
        )
        expected = repository.get_context(
            dataset_version_id=version, mapping_version_id=mapping, organization_id=ORG_A, workspace_id=WORKSPACE_A
        )
        assert expected is not None and expected.status.value == "ready"

    with psycopg.connect(migrated_database) as connection:
        session = connection.execute(
            "SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s", (SESSION_E,)
        ).fetchone()
        session_b = connection.execute(
            "SELECT authenticated_at,expires_at FROM pulseiq.sessions WHERE session_id=%s", (SESSION_B,)
        ).fetchone()
    actor = AuthenticatedActor(ACTOR_E, SESSION_E, session[0], session[1], ("mfa",))
    actor_b = AuthenticatedActor(ACTOR_B, SESSION_B, session_b[0], session_b[1], ("mfa",))
    database_scope = DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A)
    # One physical connection deliberately alternates tenant contexts; no leaked
    # transaction-local setting may make the B reader inherit the A source.
    with ConnectionPool(
        conninfo=migrated_database, min_size=1, max_size=1, configure=_configure_application_role
    ) as pool:
        contexts = PostgresAnalysisContextReader(pool, database_scope)
        assert contexts.get_context(actor, scope, dataset_version_id=version, mapping_version_id=mapping) == expected
        assert contexts.get_context(actor, scope, dataset_version_id=version, mapping_version_id=str(uuid4())) is None
        assert contexts.get_context(actor, scope, dataset_version_id=str(uuid4()), mapping_version_id=mapping) is None
        with pytest.raises(ActiveAnalysisError):
            contexts.get_context(actor_b, scope, dataset_version_id=version, mapping_version_id=mapping)
        with pytest.raises(ActiveAnalysisError):
            contexts.get_context(
                actor,
                ActivationScope(ORG_A, WORKSPACE_A, str(uuid4())),
                dataset_version_id=version,
                mapping_version_id=mapping,
            )
        foreign = PostgresAnalysisContextReader(pool, DatabaseScope(ACTOR_B, ORG_B, WORKSPACE_B))
        assert (
            foreign.get_context(
                actor_b,
                ActivationScope(ORG_B, WORKSPACE_B, dataset),
                dataset_version_id=version,
                mapping_version_id=mapping,
            )
            is None
        )
        assert contexts.get_context(actor, scope, dataset_version_id=version, mapping_version_id=mapping) == expected
        with pool.connection() as connection, connection.transaction():
            settings = connection.execute(
                "SELECT current_setting('pulseiq.actor_id',true),current_setting('pulseiq.organization_id',true)"
            ).fetchone()
            assert all(value in (None, "") for value in settings)

        identity = PostgresIdentityRepository(pool, database_scope)
        authorization = AuthorizationService(identity, identity, clock=lambda: now)
        reader = ValidatedAnalysisReader(contexts, storage, authorization, clock=lambda: now)
        with PostgresActivationRepository(pool, database_scope).transaction(actor, scope) as transaction:
            transaction.authorize(Permission.DATASET_VIEW, at=now)
            source = transaction.source(run_id)
        assert source is not None
        with pytest.raises(ActiveAnalysisError):
            # Dataset curation grants do not silently imply analytical access.
            reader.read(actor, scope, source.run, capability=DatasetCapability.CUSTOMER_ANALYTICS)
        activation = DatasetActivationService(
            PostgresActivationRepository(pool, database_scope), authorization, clock=lambda: now
        )
        command = ActivateDataset(
            actor,
            scope,
            run_id,
            version,
            mapping,
            artifact.parquet_sha256,
            artifact.schema_fingerprint,
            (DatasetCapability.CUSTOMER_ANALYTICS,),
            0,
            str(uuid4()),
            "Reviewed the customer source before analysis.",
        )
        selected = activation.activate(command).decision
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute("UPDATE pulseiq.memberships SET role='analyst' WHERE membership_id=%s", (MEMBERSHIP_E,))
        result = reader.read(actor, scope, source.run, capability=DatasetCapability.CUSTOMER_ANALYTICS)
        assert result.dataframe.to_dict("list") == {"customer_id": ["0001", "0002"]}
        assert result.run.artifact_sha256 == artifact.parquet_sha256
        assert result.mapping.mapping_version_id == mapping
        # Exercise the actual HTTP composition over real request-role repositories
        # and exact object bytes, not a browser-supplied frame or fake snapshot.
        origin = "https://app.pulseiq.africa"
        codec = BrowserSessionCodec(
            BrowserSessionKey("integration", b"a" * 32, b"b" * 32),
            policy=BrowserSessionPolicy(frozenset({origin})),
        )
        base = f"/api/v1/organizations/{ORG_A}/workspaces/{WORKSPACE_A}/datasets/{dataset}/analysis"
        cookie = codec.issue(actor, now=now).set_cookie.split(";", 1)[0]
        app = create_saved_analysis_application(
            services=postgres_saved_analysis_services(pool, storage, clock=lambda: now),
            sessions=codec,
            limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"c" * 32, clock=lambda: now),
            security=HttpSecurityPolicy(origin, frozenset({origin})),
            clock=lambda: now,
        )

        def request(suffix: str):
            return asgi_request(app, base + suffix, cookie=cookie)

        query = "?capability=customer_analytics"
        status, headers, snapshot = request("/snapshot" + query)
        assert status == 200 and headers["cache-control"] == "no-store, private"
        assert snapshot["lineage"]["activation_id"] == selected.activation_id
        assert snapshot["lineage"]["dataset_version_id"] == version
        assert snapshot["lineage"]["mapping_version_id"] == mapping
        assert snapshot["lineage"]["validation_run_id"] == run_id
        assert snapshot["lineage"]["artifact_sha256"] == artifact.parquet_sha256
        customer_metric = next(item for item in snapshot["metrics"] if item["metric_id"] == "unique_customers")
        assert customer_metric["value"] == 2
        assert "dataframe" not in snapshot and '"0001"' not in json.dumps(snapshot)
        status, _, review = request("/review" + query)
        assert status == 200 and selected.activation_id in review and ">0001<" not in review
        report_query = query + f"&activation={selected.activation_id}&revision=1"
        status, headers, report = request("/report" + report_query)
        assert status == 200 and "attachment" in headers["content-disposition"]
        assert artifact.parquet_sha256 in report and ">0001<" not in report
        assert request("/report" + report_query + "&format=json")[0] == 200
        assert request("/snapshot?capability=transaction_analytics")[0] == 422

        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.memberships SET role='data_steward' WHERE membership_id=%s", (MEMBERSHIP_E,)
            )
        # A replacement decision, even on identical bytes, must not satisfy the
        # original report selection. There is no fallback to the current pointer.
        from dataclasses import replace

        replacement = activation.activate(replace(command, expected_revision=1, request_id=str(uuid4())))
        assert replacement.decision.revision == 2
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute("UPDATE pulseiq.memberships SET role='analyst' WHERE membership_id=%s", (MEMBERSHIP_E,))
        assert request("/report" + report_query)[0] == 409
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.dataset_versions SET status='quarantined',failure_code='test_quarantine' "
                "WHERE dataset_version_id=%s",
                (version,),
            )
        reads_before_denial = storage.reads
        assert request("/snapshot" + query)[0] == 422
        assert storage.reads == reads_before_denial
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.dataset_versions SET status='ready' WHERE dataset_version_id=%s", (version,)
            )
        reads = storage.reads
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.memberships SET status='revoked',revoked_at=clock_timestamp() WHERE membership_id=%s",
                (MEMBERSHIP_E,),
            )
        with pytest.raises(ActiveAnalysisError):
            reader.read(actor, scope, source.run, capability=DatasetCapability.CUSTOMER_ANALYTICS)
        assert request("/snapshot" + query)[0] == 403
        assert storage.reads == reads
