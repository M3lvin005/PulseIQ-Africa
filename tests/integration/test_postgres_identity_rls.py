from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID

import psycopg
import pytest
from psycopg import Connection
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool
from redis import Redis

from pulseiq.datasets import (
    AmountDirection,
    BeginDatasetUpload,
    CompleteDatasetUpload,
    ConfirmedFieldMapping,
    ConfirmSchemaMapping,
    CurrencyMode,
    DatasetUploadError,
    DatasetUploadService,
    DatasetValidationHandler,
    EffectiveQualityStatus,
    EvidenceScope,
    GetEffectiveValidationQuality,
    InMemoryQuarantineUploadSigner,
    NormalizedArtifactField,
    NormalizedDatasetArtifact,
    OverrideQualityWarning,
    PeriodSemantics,
    PostgresDatasetUploadRepository,
    PostgresDatasetValidationRepository,
    PostgresNormalizedArtifactRepository,
    PostgresQualityWarningOverrideRepository,
    PostgresSchemaMappingRepository,
    PostgresValidationEvidenceRepository,
    QualityWarningOverrideError,
    QualityWarningOverrideService,
    SchemaMappingService,
    TargetType,
    TimeSemantics,
    UnitSemantics,
    ValidationEvidenceError,
    ValidationEvidenceService,
    ValidationQualityQueryService,
)
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import (
    AcceptWorkspaceInvitation,
    AuthenticatedActor,
    AuthorizationRequest,
    AuthorizationService,
    ChangeMembershipRole,
    DatabaseScope,
    IdentityAdministrationService,
    IdentityInvitationService,
    InviteWorkspaceMember,
    Permission,
    PostgresIdentityRepository,
    ResourceScope,
    RevokeSession,
    Role,
    SessionAdministrationService,
)
from pulseiq.identity.web import BrowserSessionCodec, BrowserSessionKey, BrowserSessionPolicy
from pulseiq.ingestion import GovernedConcept, normalize_csv_to_parquet
from pulseiq.jobs import (
    CeleryMessagePublisher,
    OutboxDispatcher,
    PostgresImportJobRepository,
    PostgresOutboxRepository,
    create_celery_app,
)
from pulseiq.quality_api import EvidenceCursorCodec, create_quality_application, postgres_quality_services
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitService

ADMIN_DSN = os.environ.get("PULSEIQ_TEST_DATABASE_URL")
REDIS_URL = os.environ.get("PULSEIQ_TEST_REDIS_URL")
MIGRATIONS_PATH = Path(__file__).parents[2] / "db" / "migrations"

ORG_A = "11111111-1111-4111-8111-111111111111"
ORG_B = "22222222-2222-4222-8222-222222222222"
WORKSPACE_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
WORKSPACE_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ACTOR_A = "aaaaaaaa-1111-4111-8111-111111111111"
ACTOR_B = "bbbbbbbb-2222-4222-8222-222222222222"
ACTOR_C = "cccccccc-2222-4222-8222-222222222222"
ACTOR_D = "dddddddd-2222-4222-8222-222222222222"
ACTOR_E = "eeeeeeee-2222-4222-8222-222222222222"
MEMBERSHIP_A = "aaaaaaaa-3333-4333-8333-333333333333"
MEMBERSHIP_B = "bbbbbbbb-4444-4444-8444-444444444444"
MEMBERSHIP_C = "cccccccc-4444-4444-8444-444444444444"
MEMBERSHIP_D = "dddddddd-4444-4444-8444-444444444444"
MEMBERSHIP_E = "eeeeeeee-4444-4444-8444-444444444444"
CROSS_TENANT_MEMBERSHIP = "cccccccc-5555-4555-8555-555555555555"
AUDIT_EVENT_A = "aaaaaaaa-6666-4666-8666-666666666666"
REQUEST_A = "aaaaaaaa-7777-4777-8777-777777777777"
SESSION_A = "aaaaaaaa-8888-4888-8888-888888888888"
SESSION_B = "bbbbbbbb-9999-4999-8999-999999999999"
SESSION_D = "dddddddd-9999-4999-8999-999999999999"
SESSION_E = "eeeeeeee-9999-4999-8999-999999999999"
INVITATION_A = "aaaaaaaa-aaaa-4aaa-8aaa-000000000001"
INVITATION_B = "bbbbbbbb-bbbb-4bbb-8bbb-000000000002"
INVITATION_D = "dddddddd-dddd-4ddd-8ddd-000000000003"
INVITATION_EXPIRED = "eeeeeeee-eeee-4eee-8eee-000000000004"
INVITATION_REISSUE = "ffffffff-ffff-4fff-8fff-000000000005"
AUDIT_EVENT_ROLE = "cccccccc-6666-4666-8666-666666666666"
AUDIT_EVENT_INVITE = "dddddddd-6666-4666-8666-666666666666"
AUDIT_EVENT_ACCEPT = "eeeeeeee-6666-4666-8666-666666666666"
REQUEST_ROLE = "cccccccc-7777-4777-8777-777777777777"
REQUEST_INVITE = "dddddddd-7777-4777-8777-777777777777"
REQUEST_ACCEPT = "eeeeeeee-7777-4777-8777-777777777777"
AUDIT_EVENT_REISSUE = "ffffffff-6666-4666-8666-666666666666"
REQUEST_REISSUE = "ffffffff-7777-4777-8777-777777777777"
DATASET_A = "11111111-aaaa-4aaa-8aaa-111111111111"
DATASET_B = "22222222-bbbb-4bbb-8bbb-222222222222"
DATASET_VERSION_A = "11111111-cccc-4ccc-8ccc-111111111111"
DATASET_VERSION_B = "22222222-dddd-4ddd-8ddd-222222222222"
IMPORT_JOB_A = "11111111-eeee-4eee-8eee-111111111111"
DATASET_VERSION_UPLOAD = "33333333-cccc-4ccc-8ccc-333333333333"
IMPORT_JOB_UPLOAD = "33333333-eeee-4eee-8eee-333333333333"
AUDIT_EVENT_UPLOAD_RESERVED = "33333333-6666-4666-8666-333333333333"
AUDIT_EVENT_UPLOAD_COMPLETED = "44444444-6666-4666-8666-444444444444"
REQUEST_UPLOAD_RESERVED = "33333333-7777-4777-8777-333333333333"
REQUEST_UPLOAD_COMPLETED = "44444444-7777-4777-8777-444444444444"
DATASET_VERSION_QUARANTINED = "55555555-cccc-4ccc-8ccc-555555555555"
AUDIT_EVENT_QUARANTINE_RESERVED = "55555555-6666-4666-8666-555555555555"
AUDIT_EVENT_QUARANTINED = "66666666-6666-4666-8666-666666666666"
REQUEST_QUARANTINE_RESERVED = "55555555-7777-4777-8777-555555555555"
REQUEST_QUARANTINED = "66666666-7777-4777-8777-666666666666"


def _disposable_database_url(dsn: str) -> str:
    """Refuse destructive schema/role tests outside an explicit local test DB."""
    parameters = conninfo_to_dict(dsn)
    host = parameters.get("host", "")
    if (
        host not in {"localhost", "127.0.0.1", "::1"}
        or parameters.get("hostaddr", host) not in {"localhost", "127.0.0.1", "::1"}
        or not re.fullmatch(r"pulseiq_test(?:_[a-z0-9_]+)?", parameters.get("dbname", ""))
        or "service" in parameters
    ):
        raise ValueError("Destructive integration tests require a local pulseiq_test database.")
    # An inherited PGHOSTADDR must not redirect an otherwise local-looking DSN.
    return make_conninfo(dsn, hostaddr="::1" if host == "::1" else "127.0.0.1", connect_timeout=5)


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://postgres@db.example/pulseiq_test",
        "postgresql://postgres@localhost/postgres",
        "dbname=pulseiq_test",
        "host=localhost hostaddr=192.0.2.1 dbname=pulseiq_test",
        "host=localhost dbname=pulseiq_test service=production",
        "host=localhost,db.example dbname=pulseiq_test",
    ],
)
def test_destructive_database_guard_rejects_unsafe_targets(dsn: str) -> None:
    with pytest.raises(ValueError, match="local pulseiq_test"):
        _disposable_database_url(dsn)


def test_destructive_database_guard_pins_loopback_and_explicit_database() -> None:
    target = conninfo_to_dict(_disposable_database_url("postgresql://postgres@localhost:55439/pulseiq_test"))
    assert target["hostaddr"] == "127.0.0.1"
    assert target["dbname"] == "pulseiq_test"
    assert target["port"] == "55439"


@pytest.fixture
def migrated_database() -> Iterator[str]:
    if ADMIN_DSN is None:
        pytest.skip("Set PULSEIQ_TEST_DATABASE_URL to run PostgreSQL integration tests.")

    admin_dsn = _disposable_database_url(ADMIN_DSN)
    migrations = tuple(path.read_text(encoding="utf-8") for path in sorted(MIGRATIONS_PATH.glob("*.sql")))
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute("DROP SCHEMA IF EXISTS pulseiq CASCADE")
        connection.execute("DROP ROLE IF EXISTS pulseiq_app")
        connection.execute("DROP ROLE IF EXISTS pulseiq_worker")
        connection.execute("DROP ROLE IF EXISTS pulseiq_auth")
        connection.execute("CREATE ROLE pulseiq_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS")
        connection.execute(
            "CREATE ROLE pulseiq_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS"
        )
        connection.execute("CREATE ROLE pulseiq_auth NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS")
        for migration in migrations:
            connection.execute(migration)
        connection.execute(
            "INSERT INTO pulseiq.organizations (organization_id) VALUES (%s), (%s)",
            (ORG_A, ORG_B),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.workspaces (workspace_id, organization_id)
            VALUES (%s, %s), (%s, %s)
            """,
            (WORKSPACE_A, ORG_A, WORKSPACE_B, ORG_B),
        )
        connection.execute(
            "INSERT INTO pulseiq.actors (actor_id) VALUES (%s), (%s), (%s), (%s), (%s)",
            (ACTOR_A, ACTOR_B, ACTOR_C, ACTOR_D, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.memberships (
                membership_id, actor_id, organization_id, workspace_id, role, status, activated_at
            ) VALUES
                (%s, %s, %s, %s, 'admin', 'active', clock_timestamp()),
                (%s, %s, %s, %s, 'read_only', 'active', clock_timestamp()),
                (%s, %s, %s, %s, 'admin', 'active', clock_timestamp()),
                (%s, %s, %s, %s, 'data_steward', 'active', clock_timestamp())
            """,
            (
                MEMBERSHIP_A,
                ACTOR_A,
                ORG_A,
                WORKSPACE_A,
                MEMBERSHIP_B,
                ACTOR_B,
                ORG_B,
                WORKSPACE_B,
                MEMBERSHIP_C,
                ACTOR_C,
                ORG_A,
                WORKSPACE_A,
                MEMBERSHIP_E,
                ACTOR_E,
                ORG_A,
                WORKSPACE_A,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.sessions (
                session_id, actor_id, authenticated_at, expires_at, status
            ) VALUES
                (%s, %s, clock_timestamp() - interval '5 minutes', clock_timestamp() + interval '10 minutes', 'active'),
                (%s, %s, clock_timestamp() - interval '5 minutes', clock_timestamp() + interval '10 minutes', 'active'),
                (%s, %s, clock_timestamp() - interval '5 minutes', clock_timestamp() + interval '10 minutes', 'active'),
                (%s, %s, clock_timestamp() - interval '5 minutes', clock_timestamp() + interval '10 minutes', 'active')
            """,
            (SESSION_A, ACTOR_A, SESSION_B, ACTOR_B, SESSION_D, ACTOR_D, SESSION_E, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.workspace_invitations (
                invitation_id, organization_id, workspace_id, email_binding,
                role, status, token_digest, issued_by, issued_at, expires_at
            ) VALUES
                (%s, %s, %s, decode(repeat('a1', 32), 'hex'), 'read_only', 'pending',
                    decode(repeat('b1', 32), 'hex'), %s, clock_timestamp(), clock_timestamp() + interval '1 hour'),
                (%s, %s, %s, decode(repeat('a2', 32), 'hex'), 'read_only', 'pending',
                    decode(repeat('b2', 32), 'hex'), %s, clock_timestamp(), clock_timestamp() + interval '1 hour')
            """,
            (INVITATION_A, ORG_A, WORKSPACE_A, ACTOR_A, INVITATION_B, ORG_B, WORKSPACE_B, ACTOR_B),
        )

    yield admin_dsn

    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute("DROP SCHEMA IF EXISTS pulseiq CASCADE")
        connection.execute("DROP ROLE IF EXISTS pulseiq_app")
        connection.execute("DROP ROLE IF EXISTS pulseiq_worker")
        connection.execute("DROP ROLE IF EXISTS pulseiq_auth")


def _set_application_context(
    connection: Connection[tuple[object, ...]],
    *,
    actor_id: str,
    organization_id: str,
    workspace_id: str,
) -> None:
    connection.execute("SET LOCAL ROLE pulseiq_app")
    connection.execute("SELECT set_config('pulseiq.actor_id', %s, true)", (actor_id,))
    connection.execute("SELECT set_config('pulseiq.organization_id', %s, true)", (organization_id,))
    connection.execute("SELECT set_config('pulseiq.workspace_id', %s, true)", (workspace_id,))


def _configure_application_role(connection: Connection[tuple[object, ...]]) -> None:
    connection.execute("SET ROLE pulseiq_app")
    connection.commit()


def test_postgres_workspace_directory_discovers_only_own_memberships_without_portfolio_access(
    migrated_database: str,
) -> None:
    from pulseiq.workspaces import WorkspaceDirectoryService
    from pulseiq.workspaces_postgres import PostgresValidationRunDirectory, PostgresWorkspaceDirectory

    now = datetime.now(UTC)
    additional = "ffffffff-4444-4444-8444-444444444444"
    with psycopg.connect(migrated_database, autocommit=True) as admin:
        admin.execute(
            "UPDATE pulseiq.organizations SET display_name = 'Business A' WHERE organization_id = %s", (ORG_A,)
        )
        admin.execute(
            "UPDATE pulseiq.organizations SET display_name = 'Business B' WHERE organization_id = %s", (ORG_B,)
        )
        admin.execute(
            "UPDATE pulseiq.workspaces SET display_name = 'Finance A' WHERE workspace_id = %s", (WORKSPACE_A,)
        )
        admin.execute(
            "UPDATE pulseiq.workspaces SET display_name = 'Finance B' WHERE workspace_id = %s", (WORKSPACE_B,)
        )
        admin.execute(
            "INSERT INTO pulseiq.memberships "
            "(membership_id, actor_id, organization_id, workspace_id, role, status, activated_at) "
            "VALUES (%s, %s, %s, %s, 'analyst', 'active', clock_timestamp())",
            (additional, ACTOR_E, ORG_B, WORKSPACE_B),
        )
        admin.execute(
            "INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by) "
            "VALUES (%s,%s,%s,%s),(%s,%s,%s,%s)",
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E, DATASET_B, ORG_B, WORKSPACE_B, ACTOR_B),
        )
    actor = AuthenticatedActor(ACTOR_E, SESSION_E, now - timedelta(minutes=1), now + timedelta(minutes=5), ("mfa",))
    with ConnectionPool(migrated_database, min_size=1, max_size=1, configure=_configure_application_role) as pool:
        repository = PostgresWorkspaceDirectory(pool, actor_id=ACTOR_E)
        service = WorkspaceDirectoryService(repository, clock=lambda: now)
        first = service.list(actor, limit=1)
        assert [(item.organization_name, item.workspace_name) for item in first.entries] == [
            ("Business A", "Finance A")
        ]
        assert first.next_after == MEMBERSHIP_E
        second = service.list(actor, after=first.next_after, limit=1)
        assert [(item.organization_name, item.workspace_name) for item in second.entries] == [
            ("Business B", "Finance B")
        ]
        assert second.next_after is None
        assert repository.find_active_session(session_id=SESSION_E, actor_id=ACTOR_A, active_at=now) is None
        with pytest.raises(ValueError):
            repository.list_workspaces(actor_id=ACTOR_A, after=None, limit=25)
        # Actor-only discovery cannot see other memberships in the same tenant
        # and cannot see any portfolio rows, including its own authorized tenants.
        with repository._transaction() as connection:
            assert connection.execute("SELECT count(*) FROM pulseiq.memberships").fetchone() == (2,)
            assert connection.execute("SELECT count(*) FROM pulseiq.datasets").fetchone() == (0,)
        other = PostgresWorkspaceDirectory(pool, actor_id=ACTOR_B)
        assert [
            item.workspace_name for item in other.list_workspaces(actor_id=ACTOR_B, after=None, limit=25).entries
        ] == ["Finance B"]
        empty = PostgresValidationRunDirectory(pool, DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A)).list_runs(
            after=None, limit=25
        )
        assert empty.workspace_name == "Finance A" and empty.entries == ()
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute(
                "UPDATE pulseiq.memberships SET status='revoked', revoked_at=clock_timestamp() WHERE membership_id=%s",
                (MEMBERSHIP_E,),
            )
        assert [item.workspace_name for item in service.list(actor).entries] == ["Finance B"]


def test_postgres_oidc_login_is_atomic_one_time_and_separate_from_tenant_role(migrated_database: str) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from urllib.parse import parse_qs
    from uuid import uuid4

    from pulseiq.identity import (
        OidcLoginError,
        OidcLoginService,
        OidcProviderPolicy,
        OidcVerifiedIdentity,
        PostgresOidcLoginRepository,
    )

    now = datetime.now(UTC).replace(microsecond=0)
    issuer = "https://identity.example.com/tenant"
    origin = "https://app.pulseiq.africa"
    policy = OidcProviderPolicy(
        issuer,
        "https://identity.example.com/authorize",
        "https://identity.example.com/token",
        "https://identity.example.com/jwks",
        "pulseiq-pilot",
        origin + "/auth/callback",
    )
    codec = BrowserSessionCodec(
        BrowserSessionKey("integration", b"s" * 32, b"c" * 32),
        policy=BrowserSessionPolicy(frozenset({origin})),
    )
    with psycopg.connect(migrated_database, autocommit=True) as admin:
        admin.execute(
            "INSERT INTO pulseiq.oidc_identity_bindings (issuer, subject, actor_id) VALUES (%s, %s, %s)",
            (issuer, "provisioned-subject", ACTOR_A),
        )

    def configure_auth(connection: Connection[tuple[object, ...]]) -> None:
        connection.execute("SET ROLE pulseiq_auth")
        connection.commit()

    class Verifier:
        subject = "provisioned-subject"
        barrier: Barrier | None = None

        def exchange_and_verify(self, **values: object) -> OidcVerifiedIdentity:
            if self.barrier is not None:
                self.barrier.wait(timeout=10)
            return OidcVerifiedIdentity(
                issuer,
                self.subject,
                ("pulseiq-pilot",),
                str(values["expected_nonce"]),
                now - timedelta(minutes=1),
                now + timedelta(minutes=20),
                ("pwd", "mfa"),
            )

    verifier = Verifier()
    with ConnectionPool(migrated_database, min_size=1, max_size=2, configure=configure_auth) as pool:
        repository = PostgresOidcLoginRepository(pool)
        service = OidcLoginService(policy, repository, verifier, codec, clock=lambda: now)
        start = service.start()
        state = parse_qs(urlparse(start.authorization_url).query)["state"][0]
        digest = "sha256:" + hashlib.sha256(state.encode()).hexdigest()
        assert repository.find_pending(state_digest=digest, active_at=now) is not None
        assert repository.find_pending(state_digest=digest, active_at=now + timedelta(minutes=11)) is None
        result = service.complete(state=state, authorization_code="synthetic-code", request_id=str(uuid4()))
        assert result.actor.actor_id == ACTOR_A
        assert repository.find_pending(state_digest=digest, active_at=now) is None
        with pytest.raises(OidcLoginError):
            service.complete(state=state, authorization_code="synthetic-code", request_id=str(uuid4()))

        # Unknown external identities never self-provision an actor or session.
        verifier.subject = "unknown-subject"
        unknown = service.start()
        unknown_state = parse_qs(urlparse(unknown.authorization_url).query)["state"][0]
        with pytest.raises(OidcLoginError):
            service.complete(state=unknown_state, authorization_code="synthetic-code", request_id=str(uuid4()))
        verifier.subject = "provisioned-subject"

        # Competing callbacks may both verify externally, but only one can commit.
        concurrent = service.start()
        concurrent_state = parse_qs(urlparse(concurrent.authorization_url).query)["state"][0]
        verifier.barrier = Barrier(2)

        def complete() -> str:
            try:
                service.complete(state=concurrent_state, authorization_code="synthetic-code", request_id=str(uuid4()))
                return "committed"
            except OidcLoginError:
                return "denied"

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.submit(complete), executor.submit(complete)
            assert sorted([first.result(timeout=20), second.result(timeout=20)]) == ["committed", "denied"]
        verifier.barrier = None

        # A failed event insert rolls back transaction consumption and session creation.
        failing = OidcLoginService(
            policy,
            repository,
            verifier,
            codec,
            clock=lambda: now,
            event_id_factory=lambda: result.authentication_event.event_id,
        )
        failed = failing.start()
        failed_state = parse_qs(urlparse(failed.authorization_url).query)["state"][0]
        with pytest.raises(psycopg.errors.UniqueViolation):
            failing.complete(state=failed_state, authorization_code="synthetic-code", request_id=str(uuid4()))
        failed_digest = "sha256:" + hashlib.sha256(failed_state.encode()).hexdigest()
        assert repository.find_pending(state_digest=failed_digest, active_at=now) is not None
        # Auth role cannot inspect portfolio state or provision/reassign identity mappings.
        with pool.connection() as connection:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute("SELECT * FROM pulseiq.dataset_versions")
            connection.rollback()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute("UPDATE pulseiq.oidc_identity_bindings SET active = false")
            connection.rollback()

    with psycopg.connect(migrated_database, autocommit=True) as admin:
        row = admin.execute(
            "SELECT status, nonce, code_verifier FROM pulseiq.oidc_login_transactions WHERE transaction_id = %s",
            (start.transaction_id,),
        ).fetchone()
        assert row == ("consumed", None, None)
        assert admin.execute(
            "SELECT count(*) FROM pulseiq.authentication_events WHERE transaction_id = %s",
            (concurrent.transaction_id,),
        ).fetchone() == (1,)
        assert admin.execute(
            "SELECT count(*) FROM pulseiq.authentication_events WHERE transaction_id = %s AND outcome = 'failed'",
            (unknown.transaction_id,),
        ).fetchone() == (1,)
        assert admin.execute(
            "SELECT count(*) FROM pulseiq.sessions WHERE actor_id = %s AND authenticated_at = %s", (ACTOR_A, now)
        ).fetchone() == (2,)
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            admin.execute("UPDATE pulseiq.authentication_events SET reason_code = 'changed'")

    with ConnectionPool(migrated_database, min_size=1, max_size=1, configure=_configure_application_role) as pool:
        with pool.connection() as connection:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute("SELECT * FROM pulseiq.oidc_login_transactions")
            connection.rollback()
        identity = PostgresIdentityRepository(pool, DatabaseScope(ACTOR_A, ORG_A, WORKSPACE_A))
        assert identity.find_active_session(session_id=result.actor.session_id, actor_id=ACTOR_A, active_at=now)


def _configure_worker_role(connection: Connection[tuple[object, ...]]) -> None:
    connection.execute("SET ROLE pulseiq_worker")
    connection.commit()


def test_application_role_reads_only_current_tenant_memberships(migrated_database: str) -> None:
    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        row_security_active = connection.execute("SELECT row_security_active('pulseiq.memberships')").fetchone()
        memberships = connection.execute(
            "SELECT membership_id::text FROM pulseiq.memberships ORDER BY membership_id"
        ).fetchall()

    assert row_security_active == (True,)
    assert memberships == [(MEMBERSHIP_A,), (MEMBERSHIP_C,), (MEMBERSHIP_E,)]


def test_application_role_cannot_insert_membership_into_another_tenant(migrated_database: str) -> None:
    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )

        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            connection.execute(
                """
                INSERT INTO pulseiq.memberships (
                    membership_id, actor_id, organization_id, workspace_id,
                    role, status, activated_at
                ) VALUES (%s, %s, %s, %s, 'read_only', 'active', clock_timestamp())
                """,
                (CROSS_TENANT_MEMBERSHIP, ACTOR_B, ORG_B, WORKSPACE_B),
            )


def test_audit_insert_is_chained_outboxed_and_append_only(migrated_database: str) -> None:
    state_hash = "sha256:" + "a" * 64
    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        hashes = connection.execute(
            """
            INSERT INTO pulseiq.audit_events (
                event_id, occurred_at, organization_id, workspace_id, actor_id,
                action, target_type, target_id, request_id, reason,
                before_hash, after_hash
            ) VALUES (
                %s, clock_timestamp(), %s, %s, %s,
                'membership.role_changed', 'membership', %s, %s,
                'Separate model training from approval.', %s, %s
            )
            RETURNING previous_event_hash, event_hash
            """,
            (AUDIT_EVENT_A, ORG_A, WORKSPACE_A, ACTOR_A, MEMBERSHIP_A, REQUEST_A, state_hash, state_hash),
        ).fetchone()

    assert hashes is not None
    assert len(hashes[0]) == 32
    assert len(hashes[1]) == 32
    assert hashes[0] != hashes[1]

    with psycopg.connect(migrated_database) as connection:
        outbox = connection.execute(
            "SELECT topic, aggregate_id::text, payload->>'action' FROM pulseiq.outbox_events"
        ).fetchall()
    assert outbox == [("audit.recorded", AUDIT_EVENT_A, "membership.role_changed")]

    with (
        psycopg.connect(migrated_database, autocommit=True) as connection,
        pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="append-only"),
    ):
        connection.execute(
            "UPDATE pulseiq.audit_events SET reason = 'tampered' WHERE event_id = %s",
            (AUDIT_EVENT_A,),
        )
    with (
        psycopg.connect(migrated_database, autocommit=True) as connection,
        pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="append-only"),
    ):
        connection.execute("DELETE FROM pulseiq.audit_events WHERE event_id = %s", (AUDIT_EVENT_A,))


def test_application_role_can_only_read_and_revoke_its_own_session(migrated_database: str) -> None:
    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        visible = connection.execute("SELECT session_id::text FROM pulseiq.sessions").fetchall()
        revoked = connection.execute(
            """
            UPDATE pulseiq.sessions
            SET status = 'revoked', revoked_at = clock_timestamp(), revision = revision + 1
            WHERE session_id = %s
            RETURNING status, revision
            """,
            (SESSION_A,),
        ).fetchone()
        cross_actor_update = connection.execute(
            """
            UPDATE pulseiq.sessions
            SET status = 'revoked', revoked_at = clock_timestamp(), revision = revision + 1
            WHERE session_id = %s
            """,
            (SESSION_B,),
        ).rowcount

    assert visible == [(SESSION_A,)]
    assert revoked == ("revoked", 2)
    assert cross_actor_update == 0


def test_application_role_can_only_read_and_accept_current_tenant_invitation(migrated_database: str) -> None:
    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        visible = connection.execute("SELECT invitation_id::text FROM pulseiq.workspace_invitations").fetchall()
        accepted = connection.execute(
            """
            UPDATE pulseiq.workspace_invitations
            SET status = 'accepted', accepted_by = %s,
                accepted_at = clock_timestamp(), revision = revision + 1
            WHERE invitation_id = %s
            RETURNING status, revision
            """,
            (ACTOR_A, INVITATION_A),
        ).fetchone()
        cross_tenant_update = connection.execute(
            """
            UPDATE pulseiq.workspace_invitations
            SET status = 'revoked', revision = revision + 1
            WHERE invitation_id = %s
            """,
            (INVITATION_B,),
        ).rowcount

    assert visible == [(INVITATION_A,)]
    assert accepted == ("accepted", 2)
    assert cross_tenant_update == 0


def test_postgres_adapter_revokes_session_with_atomic_audit_evidence(migrated_database: str) -> None:
    scope = DatabaseScope(actor_id=ACTOR_A, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_application_role,
    ) as pool:
        repository = PostgresIdentityRepository(pool, scope)
        session = repository.find_active_session(
            session_id=SESSION_A,
            actor_id=ACTOR_A,
            active_at=datetime.now(UTC),
        )
        assert session is not None
        actor = AuthenticatedActor(
            actor_id=ACTOR_A,
            session_id=SESSION_A,
            authenticated_at=session.authenticated_at,
            expires_at=session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        authorization = AuthorizationService(repository, repository, clock=lambda: datetime.now(UTC))
        request = AuthorizationRequest(
            actor=actor,
            permission=Permission.WORKSPACE_VIEW,
            scope=ResourceScope(
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                resource_type="workspace",
                resource_id=WORKSPACE_A,
            ),
        )
        assert authorization.authorize(request).allowed

        result = SessionAdministrationService(
            repository,
            clock=lambda: datetime.now(UTC),
            event_id_factory=lambda: AUDIT_EVENT_A,
        ).logout(
            RevokeSession(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                reason="User signed out.",
                request_id=REQUEST_A,
            )
        )

        assert result.session.revision == 2
        assert authorization.authorize(request).reason_code == "session_inactive"

    with psycopg.connect(migrated_database) as connection:
        recorded = connection.execute(
            "SELECT action, target_id::text FROM pulseiq.audit_events WHERE event_id = %s",
            (AUDIT_EVENT_A,),
        ).fetchone()
        outboxed = connection.execute(
            "SELECT topic FROM pulseiq.outbox_events WHERE aggregate_id = %s",
            (AUDIT_EVENT_A,),
        ).fetchone()
    assert recorded == ("session.revoked", SESSION_A)
    assert outboxed == ("audit.recorded",)


def test_postgres_adapter_changes_role_with_optimistic_revision_and_audit(migrated_database: str) -> None:
    scope = DatabaseScope(actor_id=ACTOR_A, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_application_role,
    ) as pool:
        repository = PostgresIdentityRepository(pool, scope)
        session = repository.find_active_session(
            session_id=SESSION_A,
            actor_id=ACTOR_A,
            active_at=datetime.now(UTC),
        )
        assert session is not None
        actor = AuthenticatedActor(
            actor_id=ACTOR_A,
            session_id=SESSION_A,
            authenticated_at=session.authenticated_at,
            expires_at=session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        authorization = AuthorizationService(repository, repository, clock=lambda: datetime.now(UTC))
        result = IdentityAdministrationService(
            repository,
            authorization,
            clock=lambda: datetime.now(UTC),
            event_id_factory=lambda: AUDIT_EVENT_ROLE,
        ).change_role(
            ChangeMembershipRole(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                membership_id=MEMBERSHIP_C,
                new_role=Role.APPROVER,
                reason="Separate model training from approval.",
                request_id=REQUEST_ROLE,
            )
        )

    assert result.membership.role is Role.APPROVER
    assert result.membership.revision == 2
    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            "SELECT role, revision FROM pulseiq.memberships WHERE membership_id = %s",
            (MEMBERSHIP_C,),
        ).fetchone()
        audit = connection.execute(
            "SELECT action, target_id::text FROM pulseiq.audit_events WHERE event_id = %s",
            (AUDIT_EVENT_ROLE,),
        ).fetchone()
    assert persisted == ("approver", 2)
    assert audit == ("membership.role_changed", MEMBERSHIP_C)


def test_postgres_adapter_accepts_invitation_with_membership_and_audit_atomically(migrated_database: str) -> None:
    issuer_scope = DatabaseScope(actor_id=ACTOR_A, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    recipient_scope = DatabaseScope(actor_id=ACTOR_D, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    email_binding_key = b"integration-email-binding-key-32-bytes"
    raw_token = "integration-one-time-invitation-token-0001"
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=3,
        configure=_configure_application_role,
    ) as pool:
        issuer_repository = PostgresIdentityRepository(pool, issuer_scope)
        issuer_session = issuer_repository.find_active_session(
            session_id=SESSION_A,
            actor_id=ACTOR_A,
            active_at=datetime.now(UTC),
        )
        assert issuer_session is not None
        issuer = AuthenticatedActor(
            actor_id=ACTOR_A,
            session_id=SESSION_A,
            authenticated_at=issuer_session.authenticated_at,
            expires_at=issuer_session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        issued = IdentityInvitationService(
            issuer_repository,
            AuthorizationService(issuer_repository, issuer_repository, clock=lambda: datetime.now(UTC)),
            email_binding_key=email_binding_key,
            clock=lambda: datetime.now(UTC),
            invitation_id_factory=lambda: INVITATION_D,
            event_id_factory=lambda: AUDIT_EVENT_INVITE,
            token_factory=lambda: raw_token,
        ).issue(
            InviteWorkspaceMember(
                actor=issuer,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                invitee_email="new.reviewer@example.com",
                role=Role.RISK_REVIEWER,
                expires_in=timedelta(hours=1),
                reason="Add the assigned risk reviewer.",
                request_id=REQUEST_INVITE,
            )
        )

        recipient_repository = PostgresIdentityRepository(pool, recipient_scope)
        recipient_session = recipient_repository.find_active_session(
            session_id=SESSION_D,
            actor_id=ACTOR_D,
            active_at=datetime.now(UTC),
        )
        assert recipient_session is not None
        recipient = AuthenticatedActor(
            actor_id=ACTOR_D,
            session_id=SESSION_D,
            authenticated_at=recipient_session.authenticated_at,
            expires_at=recipient_session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        accepted = IdentityInvitationService(
            recipient_repository,
            AuthorizationService(recipient_repository, recipient_repository, clock=lambda: datetime.now(UTC)),
            email_binding_key=email_binding_key,
            clock=lambda: datetime.now(UTC),
            invitation_id_factory=lambda: "unused",
            membership_id_factory=lambda: MEMBERSHIP_D,
            event_id_factory=lambda: AUDIT_EVENT_ACCEPT,
        ).accept(
            AcceptWorkspaceInvitation(
                actor=recipient,
                verified_email="NEW.REVIEWER@example.com",
                token=issued.token,
                request_id=REQUEST_ACCEPT,
            )
        )

    assert accepted.membership.membership_id == MEMBERSHIP_D
    assert accepted.membership.role is Role.RISK_REVIEWER
    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            "SELECT role, status FROM pulseiq.memberships WHERE membership_id = %s",
            (MEMBERSHIP_D,),
        ).fetchone()
        audit_actions = connection.execute(
            """
            SELECT action FROM pulseiq.audit_events
            WHERE event_id IN (%s, %s)
            ORDER BY occurred_at
            """,
            (AUDIT_EVENT_INVITE, AUDIT_EVENT_ACCEPT),
        ).fetchall()
    assert persisted == ("risk_reviewer", "active")
    assert audit_actions == [("membership.invitation_issued",), ("membership.invitation_accepted",)]


def test_postgres_adapter_allows_reissue_after_pending_invitation_expires(migrated_database: str) -> None:
    email_binding_key = b"integration-email-binding-key-32-bytes"
    email = "expired.recipient@example.com"
    email_binding = hmac.new(email_binding_key, email.encode(), hashlib.sha256).digest()
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.workspace_invitations (
                invitation_id, organization_id, workspace_id, email_binding,
                role, status, token_digest, issued_by, issued_at, expires_at
            ) VALUES (
                %s, %s, %s, %s, 'read_only', 'pending',
                decode(repeat('c1', 32), 'hex'), %s,
                clock_timestamp() - interval '2 hours', clock_timestamp() - interval '1 hour'
            )
            """,
            (INVITATION_EXPIRED, ORG_A, WORKSPACE_A, email_binding, ACTOR_A),
        )

    scope = DatabaseScope(actor_id=ACTOR_A, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_application_role,
    ) as pool:
        repository = PostgresIdentityRepository(pool, scope)
        session = repository.find_active_session(
            session_id=SESSION_A,
            actor_id=ACTOR_A,
            active_at=datetime.now(UTC),
        )
        assert session is not None
        actor = AuthenticatedActor(
            actor_id=ACTOR_A,
            session_id=SESSION_A,
            authenticated_at=session.authenticated_at,
            expires_at=session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        issued = IdentityInvitationService(
            repository,
            AuthorizationService(repository, repository, clock=lambda: datetime.now(UTC)),
            email_binding_key=email_binding_key,
            clock=lambda: datetime.now(UTC),
            invitation_id_factory=lambda: INVITATION_REISSUE,
            event_id_factory=lambda: AUDIT_EVENT_REISSUE,
            token_factory=lambda: "replacement-one-time-invitation-token-0001",
        ).issue(
            InviteWorkspaceMember(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                invitee_email=email,
                role=Role.READ_ONLY,
                expires_in=timedelta(hours=1),
                reason="Replace the expired invitation.",
                request_id=REQUEST_REISSUE,
            )
        )

    assert issued.invitation.invitation_id == INVITATION_REISSUE


def test_overlapping_pending_invitations_are_rejected_by_database_constraint(migrated_database: str) -> None:
    binding = bytes.fromhex("d1" * 32)
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.workspace_invitations (
                invitation_id, organization_id, workspace_id, email_binding,
                role, status, token_digest, issued_by, issued_at, expires_at
            ) VALUES (
                '12345678-1111-4111-8111-111111111111', %s, %s, %s,
                'read_only', 'pending', decode(repeat('d2', 32), 'hex'), %s,
                clock_timestamp(), clock_timestamp() + interval '1 hour'
            )
            """,
            (ORG_A, WORKSPACE_A, binding, ACTOR_A),
        )
        with pytest.raises(psycopg.errors.ExclusionViolation):
            connection.execute(
                """
                INSERT INTO pulseiq.workspace_invitations (
                    invitation_id, organization_id, workspace_id, email_binding,
                    role, status, token_digest, issued_by, issued_at, expires_at
                ) VALUES (
                    '12345678-2222-4222-8222-222222222222', %s, %s, %s,
                    'read_only', 'pending', decode(repeat('d3', 32), 'hex'), %s,
                    clock_timestamp() + interval '30 minutes', clock_timestamp() + interval '2 hours'
                )
                """,
                (ORG_A, WORKSPACE_A, binding, ACTOR_A),
            )


def test_authorization_lookup_index_is_planner_eligible(migrated_database: str) -> None:
    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        connection.execute("SET LOCAL enable_seqscan = off")
        row = connection.execute(
            """
            EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
            SELECT membership_id, role, revision, activated_at
            FROM pulseiq.memberships
            WHERE actor_id = %s AND organization_id = %s AND workspace_id = %s
              AND status = 'active'
            """,
            (ACTOR_A, ORG_A, WORKSPACE_A),
        ).fetchone()

    assert row is not None
    plan = json.dumps(row[0])
    assert "memberships_active_actor_scope_idx" in plan
    assert '"Actual Rows": 1' in plan


def test_dataset_versions_and_import_jobs_are_tenant_scoped_and_idempotent(migrated_database: str) -> None:
    checksum = bytes.fromhex("e1" * 32)
    filename_binding = bytes.fromhex("e2" * 32)
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s), (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_A, DATASET_B, ORG_B, WORKSPACE_B, ACTOR_B),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_versions (
                dataset_version_id, dataset_id, organization_id, workspace_id,
                status, object_key, filename_binding, content_type,
                expected_bytes, expected_sha256, created_by
            ) VALUES
                (%s, %s, %s, %s, 'upload_pending', %s, %s, 'text/csv', 1024, %s, %s),
                (%s, %s, %s, %s, 'upload_pending', %s, %s, 'text/csv', 2048, %s, %s)
            """,
            (
                DATASET_VERSION_A,
                DATASET_A,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_A}/original.csv",
                filename_binding,
                checksum,
                ACTOR_A,
                DATASET_VERSION_B,
                DATASET_B,
                ORG_B,
                WORKSPACE_B,
                f"quarantine/{ORG_B}/{WORKSPACE_B}/{DATASET_B}/{DATASET_VERSION_B}/original.csv",
                filename_binding,
                checksum,
                ACTOR_B,
            ),
        )

    with psycopg.connect(migrated_database) as connection:
        _set_application_context(
            connection,
            actor_id=ACTOR_A,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        visible = connection.execute("SELECT dataset_version_id::text FROM pulseiq.dataset_versions").fetchall()
        connection.execute(
            """
            INSERT INTO pulseiq.import_jobs (
                job_id, organization_id, workspace_id, dataset_version_id,
                job_type, status, input_reference, idempotency_key
            ) VALUES (%s, %s, %s, %s, 'dataset.scan', 'queued', %s::jsonb, %s)
            """,
            (
                IMPORT_JOB_A,
                ORG_A,
                WORKSPACE_A,
                DATASET_VERSION_A,
                json.dumps({"dataset_version_id": DATASET_VERSION_A}),
                f"dataset.scan:{DATASET_VERSION_A}:{checksum.hex()}",
            ),
        )

    assert visible == [(DATASET_VERSION_A,)]
    with psycopg.connect(migrated_database) as connection:
        queued = connection.execute(
            "SELECT topic, aggregate_id::text FROM pulseiq.outbox_events WHERE aggregate_id = %s",
            (IMPORT_JOB_A,),
        ).fetchone()
    assert queued == ("job.queued", IMPORT_JOB_A)


def test_postgres_dataset_repository_completes_upload_and_replays_original_job(migrated_database: str) -> None:
    checksum = "6f8db599de986fab7a21625b7916589c94cc3107c10fcb27c01f9564a047f8f1"  # pragma: allowlist secret
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )

    scope = DatabaseScope(actor_id=ACTOR_E, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    storage = InMemoryQuarantineUploadSigner(base_url="https://quarantine.invalid")
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=3,
        configure=_configure_application_role,
    ) as pool:
        identity_repository = PostgresIdentityRepository(pool, scope)
        dataset_repository = PostgresDatasetUploadRepository(pool, scope)
        session = identity_repository.find_active_session(
            session_id=SESSION_E,
            actor_id=ACTOR_E,
            active_at=datetime.now(UTC),
        )
        assert session is not None
        actor = AuthenticatedActor(
            actor_id=ACTOR_E,
            session_id=SESSION_E,
            authenticated_at=session.authenticated_at,
            expires_at=session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        service = DatasetUploadService(
            dataset_repository,
            storage,
            AuthorizationService(identity_repository, identity_repository, clock=lambda: datetime.now(UTC)),
            filename_binding_key=b"integration-filename-binding-key-32-bytes",
            clock=lambda: datetime.now(UTC),
            dataset_version_id_factory=lambda: DATASET_VERSION_UPLOAD,
            audit_event_id_factory=iter((AUDIT_EVENT_UPLOAD_RESERVED, AUDIT_EVENT_UPLOAD_COMPLETED)).__next__,
            job_id_factory=lambda: IMPORT_JOB_UPLOAD,
        )
        reservation = service.begin_upload(
            BeginDatasetUpload(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                dataset_id=DATASET_A,
                source_filename="customers.csv",
                content_type="text/csv",
                content_length=1024,
                checksum_sha256=checksum,
                request_id=REQUEST_UPLOAD_RESERVED,
            )
        )
        storage.record_uploaded_object(
            object_key=reservation.version.object_key,
            content_type="text/csv",
            content_length=1024,
            checksum_sha256=checksum,
        )
        command = CompleteDatasetUpload(
            actor=actor,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
            dataset_version_id=DATASET_VERSION_UPLOAD,
            request_id=REQUEST_UPLOAD_COMPLETED,
        )
        completed = service.complete_upload(command)
        replay = service.complete_upload(command)

    assert replay.job == completed.job
    assert replay.audit_event is None
    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            "SELECT status, revision FROM pulseiq.dataset_versions WHERE dataset_version_id = %s",
            (DATASET_VERSION_UPLOAD,),
        ).fetchone()
        job = connection.execute(
            "SELECT status, idempotency_key FROM pulseiq.import_jobs WHERE job_id = %s",
            (IMPORT_JOB_UPLOAD,),
        ).fetchone()
        actions = connection.execute(
            """
            SELECT action FROM pulseiq.audit_events
            WHERE event_id IN (%s, %s)
            ORDER BY occurred_at
            """,
            (AUDIT_EVENT_UPLOAD_RESERVED, AUDIT_EVENT_UPLOAD_COMPLETED),
        ).fetchall()
    assert persisted == ("uploaded", 2)
    assert job == ("queued", f"dataset.scan:{DATASET_VERSION_UPLOAD}:{checksum}")
    assert actions == [("dataset.upload_reserved",), ("dataset.upload_completed",)]


def test_postgres_dataset_repository_persists_metadata_mismatch_quarantine(migrated_database: str) -> None:
    checksum = "6f8db599de986fab7a21625b7916589c94cc3107c10fcb27c01f9564a047f8f1"  # pragma: allowlist secret
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )

    scope = DatabaseScope(actor_id=ACTOR_E, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    storage = InMemoryQuarantineUploadSigner(base_url="https://quarantine.invalid")
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=3,
        configure=_configure_application_role,
    ) as pool:
        identity_repository = PostgresIdentityRepository(pool, scope)
        session = identity_repository.find_active_session(
            session_id=SESSION_E,
            actor_id=ACTOR_E,
            active_at=datetime.now(UTC),
        )
        assert session is not None
        actor = AuthenticatedActor(
            actor_id=ACTOR_E,
            session_id=SESSION_E,
            authenticated_at=session.authenticated_at,
            expires_at=session.expires_at,
            authentication_methods=("federated", "mfa"),
        )
        service = DatasetUploadService(
            PostgresDatasetUploadRepository(pool, scope),
            storage,
            AuthorizationService(identity_repository, identity_repository, clock=lambda: datetime.now(UTC)),
            filename_binding_key=b"integration-filename-binding-key-32-bytes",
            clock=lambda: datetime.now(UTC),
            dataset_version_id_factory=lambda: DATASET_VERSION_QUARANTINED,
            audit_event_id_factory=iter((AUDIT_EVENT_QUARANTINE_RESERVED, AUDIT_EVENT_QUARANTINED)).__next__,
            job_id_factory=lambda: pytest.fail("A mismatched upload must not enqueue a scan job."),
        )
        reservation = service.begin_upload(
            BeginDatasetUpload(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                dataset_id=DATASET_A,
                source_filename="customers.csv",
                content_type="text/csv",
                content_length=1024,
                checksum_sha256=checksum,
                request_id=REQUEST_QUARANTINE_RESERVED,
            )
        )
        storage.record_uploaded_object(
            object_key=reservation.version.object_key,
            content_type="text/csv",
            content_length=2048,
            checksum_sha256=checksum,
        )
        with pytest.raises(DatasetUploadError, match="Dataset upload could not be reserved") as error:
            service.complete_upload(
                CompleteDatasetUpload(
                    actor=actor,
                    organization_id=ORG_A,
                    workspace_id=WORKSPACE_A,
                    dataset_version_id=DATASET_VERSION_QUARANTINED,
                    request_id=REQUEST_QUARANTINED,
                )
            )

    assert error.value.code == "upload_metadata_mismatch"
    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            """
            SELECT status, revision, failure_code
            FROM pulseiq.dataset_versions
            WHERE dataset_version_id = %s
            """,
            (DATASET_VERSION_QUARANTINED,),
        ).fetchone()
        jobs = connection.execute(
            "SELECT count(*) FROM pulseiq.import_jobs WHERE dataset_version_id = %s",
            (DATASET_VERSION_QUARANTINED,),
        ).fetchone()
        outbox = connection.execute(
            "SELECT count(*) FROM pulseiq.outbox_events WHERE aggregate_id = %s",
            (DATASET_VERSION_QUARANTINED,),
        ).fetchone()
        actions = connection.execute(
            """
            SELECT action FROM pulseiq.audit_events
            WHERE event_id IN (%s, %s)
            ORDER BY occurred_at
            """,
            (AUDIT_EVENT_QUARANTINE_RESERVED, AUDIT_EVENT_QUARANTINED),
        ).fetchall()
    assert persisted == ("quarantined", 2, "upload_metadata_mismatch")
    assert jobs == (0,)
    assert outbox == (0,)
    assert actions == [("dataset.upload_reserved",), ("dataset.upload_quarantined",)]


def test_postgres_outbox_claims_are_exclusive_retryable_and_dead_lettered(migrated_database: str) -> None:
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.outbox_events (topic, aggregate_id, payload)
            VALUES
                ('job.queued', %s, %s::jsonb),
                ('job.queued', %s, %s::jsonb)
            """,
            (
                IMPORT_JOB_A,
                json.dumps({"job_id": IMPORT_JOB_A}),
                IMPORT_JOB_UPLOAD,
                json.dumps({"job_id": IMPORT_JOB_UPLOAD}),
            ),
        )

    now = datetime.now(UTC) + timedelta(seconds=1)
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=3,
        configure=_configure_worker_role,
    ) as pool:
        first_repository = PostgresOutboxRepository(
            pool,
            lease_token_factory=lambda: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        )
        second_repository = PostgresOutboxRepository(
            pool,
            lease_token_factory=lambda: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        )
        first = first_repository.claim_batch(limit=1, claimed_at=now, lease_for=timedelta(seconds=30))
        second = second_repository.claim_batch(limit=10, claimed_at=now, lease_for=timedelta(seconds=30))

        assert len(first) == 1
        assert len(second) == 1
        assert first[0].event.sequence != second[0].event.sequence
        assert first[0].event.attempts == 1
        assert second[0].event.attempts == 1

        first_repository.mark_published(
            sequence=first[0].event.sequence,
            lease_token=first[0].lease_token,
            published_at=now,
        )
        retry_at = now + timedelta(seconds=5)
        second_repository.record_failure(
            sequence=second[0].event.sequence,
            lease_token=second[0].lease_token,
            failed_at=now,
            error_code="broker_unavailable",
            retry_at=retry_at,
            dead_letter=False,
        )
        assert (
            second_repository.claim_batch(
                limit=10,
                claimed_at=now + timedelta(seconds=4),
                lease_for=timedelta(seconds=30),
            )
            == ()
        )
        retry = second_repository.claim_batch(
            limit=10,
            claimed_at=now + timedelta(seconds=6),
            lease_for=timedelta(seconds=30),
        )
        assert len(retry) == 1
        assert retry[0].event.sequence == second[0].event.sequence
        assert retry[0].event.attempts == 2
        second_repository.record_failure(
            sequence=retry[0].event.sequence,
            lease_token=retry[0].lease_token,
            failed_at=now + timedelta(seconds=6),
            error_code="invalid_topic",
            retry_at=None,
            dead_letter=True,
        )

    with psycopg.connect(migrated_database) as connection:
        rows = connection.execute(
            """
            SELECT published_at IS NOT NULL, dead_lettered_at IS NOT NULL,
                   attempts, last_error_code, lease_token
            FROM pulseiq.outbox_events
            ORDER BY outbox_sequence
            """
        ).fetchall()
    assert rows == [
        (True, False, 1, None, None),
        (False, True, 2, "invalid_topic", None),
    ]


def test_outbox_dispatcher_publishes_postgres_event_to_local_redis(migrated_database: str) -> None:
    if REDIS_URL is None:
        pytest.skip("Set PULSEIQ_TEST_REDIS_URL to run the Redis outbox integration test.")
    parsed = urlparse(REDIS_URL)
    if parsed.scheme != "redis" or parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.path != "/15":
        pytest.fail("The destructive Redis integration test is restricted to local database 15.")

    with psycopg.connect(migrated_database, autocommit=True) as connection:
        sequence = connection.execute(
            """
            INSERT INTO pulseiq.outbox_events (topic, aggregate_id, payload)
            VALUES ('job.queued', %s, %s::jsonb)
            RETURNING outbox_sequence
            """,
            (IMPORT_JOB_UPLOAD, json.dumps({"job_id": IMPORT_JOB_UPLOAD})),
        ).fetchone()
    assert sequence is not None

    redis_client = Redis.from_url(REDIS_URL, socket_connect_timeout=3, socket_timeout=3)
    redis_client.flushdb()
    now = datetime.now(UTC) + timedelta(seconds=1)
    try:
        with ConnectionPool(
            conninfo=migrated_database,
            min_size=1,
            max_size=3,
            configure=_configure_worker_role,
        ) as pool:
            dispatcher = OutboxDispatcher(
                PostgresOutboxRepository(
                    pool,
                    lease_token_factory=lambda: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                ),
                CeleryMessagePublisher(create_celery_app(REDIS_URL)),
                clock=lambda: now,
            )
            report = dispatcher.dispatch_once(limit=10)

        assert report.claimed == 1
        assert report.published == 1
        assert redis_client.llen("dataset-ingestion") == 1
        with psycopg.connect(migrated_database) as connection:
            persisted = connection.execute(
                """
                SELECT published_at IS NOT NULL, attempts, lease_token, dead_lettered_at
                FROM pulseiq.outbox_events
                WHERE outbox_sequence = %s
                """,
                (sequence[0],),
            ).fetchone()
        assert persisted == (True, 1, None, None)
    finally:
        redis_client.flushdb()
        redis_client.close()


def test_postgres_import_job_execution_lease_retry_heartbeat_and_success(migrated_database: str) -> None:
    checksum = hashlib.sha256(b"import-job").digest()
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_versions (
                dataset_version_id, dataset_id, organization_id, workspace_id,
                status, object_key, filename_binding, content_type,
                expected_bytes, expected_sha256, created_by, uploaded_at
            ) VALUES (%s, %s, %s, %s, 'uploaded', %s, %s, 'text/csv', %s, %s, %s, clock_timestamp())
            """,
            (
                DATASET_VERSION_UPLOAD,
                DATASET_A,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/original.csv",
                checksum,
                1024,
                checksum,
                ACTOR_E,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.import_jobs (
                job_id, organization_id, workspace_id, dataset_version_id,
                job_type, status, input_reference, idempotency_key
            ) VALUES (%s, %s, %s, %s, 'dataset.scan', 'queued', %s::jsonb, %s)
            """,
            (
                IMPORT_JOB_UPLOAD,
                ORG_A,
                WORKSPACE_A,
                DATASET_VERSION_UPLOAD,
                json.dumps({"dataset_version_id": DATASET_VERSION_UPLOAD}),
                f"dataset.scan:{DATASET_VERSION_UPLOAD}:{checksum.hex()}",
            ),
        )

    now = datetime.now(UTC) + timedelta(seconds=1)
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=3,
        configure=_configure_worker_role,
    ) as pool:
        repository = PostgresImportJobRepository(
            pool,
            execution_token_factory=iter(
                (
                    "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                    "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                    "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
                )
            ).__next__,
        )
        first = repository.claim_job(
            job_id=IMPORT_JOB_UPLOAD,
            claimed_at=now,
            lease_for=timedelta(minutes=5),
        )
        assert first is not None
        assert first.attempts == 1
        with psycopg.connect(migrated_database) as connection:
            assert connection.execute(
                "SELECT status, revision FROM pulseiq.dataset_versions WHERE dataset_version_id = %s",
                (DATASET_VERSION_UPLOAD,),
            ).fetchone() == ("scanning", 2)
        assert (
            repository.claim_job(
                job_id=IMPORT_JOB_UPLOAD,
                claimed_at=now,
                lease_for=timedelta(minutes=5),
            )
            is None
        )
        retry_at = now + timedelta(seconds=5)
        repository.record_failure(
            job_id=first.job_id,
            execution_token=first.execution_token,
            failed_at=now,
            error_code="scanner_unavailable",
            retry_at=retry_at,
            permanent=False,
        )
        with pytest.raises(RuntimeError, match="lease is no longer current"):
            repository.heartbeat(
                job_id=first.job_id,
                execution_token=first.execution_token,
                heartbeat_at=now + timedelta(seconds=1),
                lease_for=timedelta(minutes=5),
                progress_percent=25,
            )
        second = repository.claim_job(
            job_id=IMPORT_JOB_UPLOAD,
            claimed_at=now + timedelta(seconds=6),
            lease_for=timedelta(minutes=5),
        )
        assert second is not None
        assert second.attempts == 2
        repository.heartbeat(
            job_id=second.job_id,
            execution_token=second.execution_token,
            heartbeat_at=now + timedelta(seconds=7),
            lease_for=timedelta(minutes=5),
            progress_percent=50,
        )
        repository.mark_succeeded(
            job_id=second.job_id,
            execution_token=second.execution_token,
            completed_at=now + timedelta(seconds=8),
        )
        assert (
            repository.claim_job(
                job_id=IMPORT_JOB_UPLOAD,
                claimed_at=now + timedelta(minutes=10),
                lease_for=timedelta(minutes=5),
            )
            is None
        )

    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            """
            SELECT status, attempts, progress_percent, execution_token,
                   completed_at IS NOT NULL, error_code
            FROM pulseiq.import_jobs WHERE job_id = %s
            """,
            (IMPORT_JOB_UPLOAD,),
        ).fetchone()
        version = connection.execute(
            "SELECT status, revision, failure_code FROM pulseiq.dataset_versions WHERE dataset_version_id = %s",
            (DATASET_VERSION_UPLOAD,),
        ).fetchone()
    assert persisted == ("succeeded", 2, 100, None, True, None)
    assert version == ("mapping_required", 3, None)


def test_postgres_permanent_malware_failure_quarantines_dataset_atomically(migrated_database: str) -> None:
    checksum = hashlib.sha256(b"malware-job").digest()
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_versions (
                dataset_version_id, dataset_id, organization_id, workspace_id,
                status, object_key, filename_binding, content_type,
                expected_bytes, expected_sha256, created_by, uploaded_at
            ) VALUES (%s, %s, %s, %s, 'uploaded', %s, %s, 'text/csv', %s, %s, %s, clock_timestamp())
            """,
            (
                DATASET_VERSION_UPLOAD,
                DATASET_A,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/original.csv",
                checksum,
                1024,
                checksum,
                ACTOR_E,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.import_jobs (
                job_id, organization_id, workspace_id, dataset_version_id,
                job_type, status, input_reference, idempotency_key
            ) VALUES (%s, %s, %s, %s, 'dataset.scan', 'queued', %s::jsonb, %s)
            """,
            (
                IMPORT_JOB_UPLOAD,
                ORG_A,
                WORKSPACE_A,
                DATASET_VERSION_UPLOAD,
                json.dumps({"dataset_version_id": DATASET_VERSION_UPLOAD}),
                f"dataset.scan:{DATASET_VERSION_UPLOAD}:{checksum.hex()}",
            ),
        )

    now = datetime.now(UTC) + timedelta(seconds=1)
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_worker_role,
    ) as pool:
        repository = PostgresImportJobRepository(
            pool,
            execution_token_factory=lambda: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        )
        claim = repository.claim_job(
            job_id=IMPORT_JOB_UPLOAD,
            claimed_at=now,
            lease_for=timedelta(minutes=5),
        )
        assert claim is not None
        repository.record_failure(
            job_id=claim.job_id,
            execution_token=claim.execution_token,
            failed_at=now + timedelta(seconds=1),
            error_code="malware_detected",
            retry_at=None,
            permanent=True,
        )

    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            """
            SELECT job.status, job.error_code, version.status, version.failure_code, version.revision
            FROM pulseiq.import_jobs AS job
            JOIN pulseiq.dataset_versions AS version USING (dataset_version_id)
            WHERE job.job_id = %s
            """,
            (IMPORT_JOB_UPLOAD,),
        ).fetchone()
    assert persisted == ("permanently_failed", "malware_detected", "quarantined", "malware_detected", 3)


def test_postgres_normalized_artifact_lineage_is_idempotent_and_immutable(migrated_database: str) -> None:
    source_checksum = hashlib.sha256(b"source").hexdigest()
    artifact_checksum = hashlib.sha256(b"parquet").hexdigest()
    schema_fingerprint = hashlib.sha256(b"schema").hexdigest()
    created_at = datetime.now(UTC)
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_versions (
                dataset_version_id, dataset_id, organization_id, workspace_id,
                status, object_key, filename_binding, content_type,
                expected_bytes, expected_sha256, created_by
            ) VALUES (%s, %s, %s, %s, 'scanning', %s, %s, 'text/csv', %s, %s, %s)
            """,
            (
                DATASET_VERSION_UPLOAD,
                DATASET_A,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/original.csv",
                bytes.fromhex(source_checksum),
                1024,
                bytes.fromhex(source_checksum),
                ACTOR_E,
            ),
        )

    artifact = NormalizedDatasetArtifact(
        dataset_version_id=DATASET_VERSION_UPLOAD,
        organization_id=ORG_A,
        workspace_id=WORKSPACE_A,
        object_key=f"normalized/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/data.parquet",
        source_sha256=source_checksum,
        artifact_sha256=artifact_checksum,
        schema_fingerprint=schema_fingerprint,
        row_count=10,
        column_count=3,
        normalization_version="1",
        fields=(
            NormalizedArtifactField(1, "Customer ID", "customer_id", "string", False),
            NormalizedArtifactField(2, "Amount", "amount", "string", False),
            NormalizedArtifactField(3, "Currency", "currency", "string", False),
        ),
        created_at=created_at,
    )
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_worker_role,
    ) as pool:
        repository = PostgresNormalizedArtifactRepository(pool)
        repository.record_artifact(artifact)
        repository.record_artifact(artifact)
        conflicting = NormalizedDatasetArtifact(
            dataset_version_id=artifact.dataset_version_id,
            organization_id=artifact.organization_id,
            workspace_id=artifact.workspace_id,
            object_key=artifact.object_key,
            source_sha256=artifact.source_sha256,
            artifact_sha256="0" * 64,
            schema_fingerprint=artifact.schema_fingerprint,
            row_count=artifact.row_count,
            column_count=artifact.column_count,
            normalization_version=artifact.normalization_version,
            fields=artifact.fields,
            created_at=artifact.created_at,
        )
        with pytest.raises(RuntimeError, match="lineage conflicts"):
            repository.record_artifact(conflicting)

    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            """
            SELECT encode(artifact_sha256, 'hex'), encode(schema_fingerprint, 'hex'),
                   row_count, column_count
            FROM pulseiq.dataset_artifacts WHERE dataset_version_id = %s
            """,
            (DATASET_VERSION_UPLOAD,),
        ).fetchone()
        assert persisted == (artifact_checksum, schema_fingerprint, 10, 3)
        fields = connection.execute(
            """
            SELECT position, source_column, normalized_column, physical_type, nullable
            FROM pulseiq.dataset_artifact_fields
            WHERE dataset_version_id = %s ORDER BY position
            """,
            (DATASET_VERSION_UPLOAD,),
        ).fetchall()
        assert fields == [
            (1, "Customer ID", "customer_id", "string", False),
            (2, "Amount", "amount", "string", False),
            (3, "Currency", "currency", "string", False),
        ]
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            connection.execute(
                "UPDATE pulseiq.dataset_artifacts SET row_count = 11 WHERE dataset_version_id = %s",
                (DATASET_VERSION_UPLOAD,),
            )


def test_postgres_schema_mapping_confirmation_is_atomic_and_schema_bound(migrated_database: str) -> None:
    mapping_version_id = "77777777-cccc-4ccc-8ccc-777777777777"
    validation_job_id = "77777777-eeee-4eee-8eee-777777777777"
    audit_event_id = "77777777-6666-4666-8666-777777777777"
    request_id = "77777777-7777-4777-8777-777777777777"
    checksum = hashlib.sha256(b"mapping-source").digest()
    artifact_checksum = hashlib.sha256(b"mapping-parquet").digest()
    schema_fingerprint = hashlib.sha256(b"mapping-schema").hexdigest()
    now = datetime.now(UTC)
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_versions (
                dataset_version_id, dataset_id, organization_id, workspace_id,
                status, object_key, filename_binding, content_type,
                expected_bytes, expected_sha256, created_by
            ) VALUES (%s, %s, %s, %s, 'mapping_required', %s, %s, 'text/csv', %s, %s, %s)
            """,
            (
                DATASET_VERSION_UPLOAD,
                DATASET_A,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/original.csv",
                checksum,
                1024,
                checksum,
                ACTOR_E,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_artifacts (
                dataset_version_id, organization_id, workspace_id, object_key,
                source_sha256, artifact_sha256, schema_fingerprint,
                row_count, column_count, normalization_version, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, decode(%s, 'hex'), 10, 2, '1', %s)
            """,
            (
                DATASET_VERSION_UPLOAD,
                ORG_A,
                WORKSPACE_A,
                f"normalized/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/data.parquet",
                checksum,
                artifact_checksum,
                schema_fingerprint,
                now,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_artifact_fields (
                dataset_version_id, position, source_column, normalized_column, physical_type, nullable
            ) VALUES
                (%s, 1, 'Customer ID', 'customer_id', 'string', false),
                (%s, 2, 'Amount', 'amount', 'string', false)
            """,
            (DATASET_VERSION_UPLOAD, DATASET_VERSION_UPLOAD),
        )

    scope = DatabaseScope(actor_id=ACTOR_E, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    actor = AuthenticatedActor(
        actor_id=ACTOR_E,
        session_id=SESSION_E,
        authenticated_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(minutes=10),
        authentication_methods=("federated", "mfa"),
    )
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=3,
        configure=_configure_application_role,
    ) as pool:
        identity = PostgresIdentityRepository(pool, scope)
        repository = PostgresSchemaMappingRepository(pool, scope)
        context = repository.get_context(
            dataset_version_id=DATASET_VERSION_UPLOAD,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        assert context is not None
        assert [field.normalized_column for field in context.fields] == ["customer_id", "amount"]
        service = SchemaMappingService(
            repository,
            AuthorizationService(identity, identity, clock=lambda: now),
            clock=lambda: now,
            mapping_version_id_factory=lambda: mapping_version_id,
            validation_job_id_factory=lambda: validation_job_id,
            audit_event_id_factory=lambda: audit_event_id,
        )
        result = service.confirm(
            ConfirmSchemaMapping(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                dataset_version_id=DATASET_VERSION_UPLOAD,
                schema_fingerprint=schema_fingerprint,
                fields=(
                    ConfirmedFieldMapping.identifier(
                        source_column="Customer ID",
                        normalized_column="customer_id",
                        concept=GovernedConcept.CUSTOMER_ID,
                    ),
                    ConfirmedFieldMapping(
                        source_column="Amount",
                        normalized_column="amount",
                        concept=GovernedConcept.TRANSACTION_AMOUNT,
                        target_type=TargetType.DECIMAL,
                        nullable=False,
                        unit=UnitSemantics.MONEY,
                        currency_mode=CurrencyMode.FIXED,
                        currency_code="NGN",
                        period=PeriodSemantics.TRANSACTION,
                        amount_direction=AmountDirection.SIGNED,
                        time_semantics=TimeSemantics.NOT_APPLICABLE,
                    ),
                ),
                request_id=request_id,
                reason="Confirmed the customer identifier and signed NGN amount with the source owner.",
            )
        )
        assert result.dataset_status.value == "validating"

    with psycopg.connect(migrated_database) as connection:
        persisted = connection.execute(
            """
            SELECT version.status, version.revision, mapping.mapping_version_id::text,
                   job.status, event.action
            FROM pulseiq.dataset_versions AS version
            JOIN pulseiq.schema_mapping_versions AS mapping USING (dataset_version_id)
            JOIN pulseiq.import_jobs AS job USING (dataset_version_id)
            JOIN pulseiq.audit_events AS event ON event.target_id = mapping.mapping_version_id
            WHERE version.dataset_version_id = %s AND job.job_id = %s
            """,
            (DATASET_VERSION_UPLOAD, validation_job_id),
        ).fetchone()
        mapped_fields = connection.execute(
            """
            SELECT normalized_column, governed_concept, currency_mode, currency_code, amount_direction
            FROM pulseiq.schema_mapping_fields
            WHERE mapping_version_id = %s ORDER BY normalized_column
            """,
            (mapping_version_id,),
        ).fetchall()
        outbox = connection.execute(
            "SELECT topic FROM pulseiq.outbox_events WHERE aggregate_id = %s",
            (validation_job_id,),
        ).fetchall()
    assert persisted == ("validating", 2, mapping_version_id, "queued", "dataset.mapping_confirmed")
    assert mapped_fields == [
        ("amount", "transaction_amount", "fixed", "NGN", "signed"),
        ("customer_id", "customer_id", "not_applicable", None, "not_applicable"),
    ]
    assert outbox == [("job.queued",)]


def test_postgres_validation_persists_evidence_settles_and_replays_safely(migrated_database: str) -> None:
    mapping_version_id = "88888888-cccc-4ccc-8ccc-888888888888"
    validation_job_id = "88888888-eeee-4eee-8eee-888888888888"
    execution_token = "88888888-aaaa-4aaa-8aaa-888888888888"
    payload = b"Customer ID,Amount\nC-1,1000.50\nC-1,1000.50\n"
    artifact = normalize_csv_to_parquet(payload)
    now = datetime.now(UTC)
    object_key = f"normalized/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/data.parquet"
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO pulseiq.datasets (dataset_id, organization_id, workspace_id, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (DATASET_A, ORG_A, WORKSPACE_A, ACTOR_E),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_versions (
                dataset_version_id, dataset_id, organization_id, workspace_id,
                status, object_key, filename_binding, content_type,
                expected_bytes, expected_sha256, created_by
            ) VALUES (%s, %s, %s, %s, 'validating', %s, %s, 'text/csv', %s, %s, %s)
            """,
            (
                DATASET_VERSION_UPLOAD,
                DATASET_A,
                ORG_A,
                WORKSPACE_A,
                f"quarantine/{ORG_A}/{WORKSPACE_A}/{DATASET_A}/{DATASET_VERSION_UPLOAD}/original.csv",
                hashlib.sha256(b"binding").digest(),
                len(payload),
                bytes.fromhex(artifact.source_sha256),
                ACTOR_E,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_artifacts (
                dataset_version_id, organization_id, workspace_id, object_key,
                source_sha256, artifact_sha256, schema_fingerprint,
                row_count, column_count, normalization_version, created_at
            ) VALUES (%s, %s, %s, %s, decode(%s, 'hex'), decode(%s, 'hex'),
                      decode(%s, 'hex'), %s, %s, '1', %s)
            """,
            (
                DATASET_VERSION_UPLOAD,
                ORG_A,
                WORKSPACE_A,
                object_key,
                artifact.source_sha256,
                artifact.parquet_sha256,
                artifact.schema_fingerprint,
                artifact.rows,
                artifact.columns,
                now,
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.dataset_artifact_fields (
                dataset_version_id, position, source_column, normalized_column, physical_type, nullable
            ) VALUES
                (%s, 1, 'Customer ID', 'customer_id', 'string', false),
                (%s, 2, 'Amount', 'amount', 'string', false)
            """,
            (DATASET_VERSION_UPLOAD, DATASET_VERSION_UPLOAD),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.schema_mapping_versions (
                mapping_version_id, organization_id, workspace_id, dataset_id,
                dataset_version_id, schema_fingerprint, confirmed_by,
                confirmed_at, request_id, reason
            ) VALUES (%s, %s, %s, %s, %s, decode(%s, 'hex'), %s, %s, %s, %s)
            """,
            (
                mapping_version_id,
                ORG_A,
                WORKSPACE_A,
                DATASET_A,
                DATASET_VERSION_UPLOAD,
                artifact.schema_fingerprint,
                ACTOR_E,
                now,
                REQUEST_A,
                "Confirmed exact customer and monetary semantics for validation.",
            ),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.schema_mapping_fields (
                mapping_version_id, dataset_version_id, source_column, normalized_column,
                governed_concept, target_type, nullable, unit_semantics,
                currency_mode, currency_code, period_semantics, amount_direction, time_semantics
            ) VALUES
                (%s, %s, 'Customer ID', 'customer_id', 'customer_id', 'string', false,
                 'identifier', 'not_applicable', NULL, 'not_applicable', 'not_applicable', 'not_applicable'),
                (%s, %s, 'Amount', 'amount', 'transaction_amount', 'decimal', false,
                 'money', 'fixed', 'NGN', 'transaction', 'signed', 'not_applicable')
            """,
            (mapping_version_id, DATASET_VERSION_UPLOAD, mapping_version_id, DATASET_VERSION_UPLOAD),
        )
        connection.execute(
            """
            INSERT INTO pulseiq.import_jobs (
                job_id, organization_id, workspace_id, dataset_version_id,
                job_type, status, input_reference, idempotency_key, available_at, created_at
            ) VALUES (%s, %s, %s, %s, 'dataset.validate', 'queued', %s::jsonb, %s, %s, %s)
            """,
            (
                validation_job_id,
                ORG_A,
                WORKSPACE_A,
                DATASET_VERSION_UPLOAD,
                json.dumps(
                    {
                        "dataset_version_id": DATASET_VERSION_UPLOAD,
                        "mapping_version_id": mapping_version_id,
                        "schema_fingerprint": artifact.schema_fingerprint,
                    }
                ),
                f"dataset.validate:{DATASET_VERSION_UPLOAD}:{mapping_version_id}",
                now,
                now,
            ),
        )

    class ExactStorage:
        def read_normalized(self, *, object_key: str, expected_sha256: str) -> bytes:
            assert (object_key, expected_sha256) == (object_key_value, artifact.parquet_sha256)
            return artifact.payload

    object_key_value = object_key
    tokens = iter((execution_token, "99999999-aaaa-4aaa-8aaa-999999999999"))
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_worker_role,
    ) as pool:
        jobs = PostgresImportJobRepository(pool, execution_token_factory=lambda: next(tokens))
        validations = PostgresDatasetValidationRepository(pool)
        claim = jobs.claim_job(job_id=validation_job_id, claimed_at=now, lease_for=timedelta(minutes=5))
        assert claim is not None
        handler = DatasetValidationHandler(ExactStorage(), validations, clock=lambda: now + timedelta(seconds=1))
        handler.execute(claim)

        replay_context = validations.get_context(
            dataset_version_id=DATASET_VERSION_UPLOAD,
            mapping_version_id=mapping_version_id,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
        )
        assert replay_context is not None
        assert replay_context.status.value == "ready"
        assert replay_context.existing_validation_run_id == validation_job_id
        handler.execute(claim)
        jobs.mark_succeeded(
            job_id=claim.job_id,
            execution_token=claim.execution_token,
            completed_at=now + timedelta(seconds=2),
        )

    scope = DatabaseScope(actor_id=ACTOR_E, organization_id=ORG_A, workspace_id=WORKSPACE_A)
    actor = AuthenticatedActor(
        actor_id=ACTOR_E,
        session_id=SESSION_E,
        authenticated_at=now - timedelta(minutes=5),
        expires_at=now + timedelta(minutes=10),
        authentication_methods=("federated", "mfa"),
    )
    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=2,
        configure=_configure_application_role,
    ) as pool:
        identity = PostgresIdentityRepository(pool, scope)
        overrides = PostgresQualityWarningOverrideRepository(pool, scope)
        service = QualityWarningOverrideService(
            overrides,
            AuthorizationService(identity, identity, clock=lambda: now + timedelta(seconds=3)),
            clock=lambda: now + timedelta(seconds=3),
            override_id_factory=lambda: "88888888-bbbb-4bbb-8bbb-888888888888",
            audit_event_id_factory=lambda: "88888888-6666-4666-8666-888888888888",
        )
        command = OverrideQualityWarning(
            actor=actor,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
            validation_run_id=validation_job_id,
            issue_ordinal=1,
            expires_at=now + timedelta(days=30),
            request_id="88888888-7777-4777-8777-888888888888",
            reason="The source owner confirmed the bounded duplicate rows are expected for this period.",
        )
        override_result = service.override(command)
        assert service.override(command).audit_event is None
        assert override_result.audit_event is not None
        quality = ValidationQualityQueryService(
            overrides,
            AuthorizationService(identity, identity, clock=lambda: now + timedelta(seconds=4)),
            clock=lambda: now + timedelta(seconds=4),
        ).get(
            GetEffectiveValidationQuality(
                actor=actor,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
                validation_run_id=validation_job_id,
            )
        )
        assert quality.status is EffectiveQualityStatus.BLOCKED
        assert (
            quality.warning_issue_count,
            quality.active_override_count,
            quality.effective_warning_count,
        ) == (1, 1, 0)
        expired_quality = overrides.get_effective_quality(
            validation_run_id=validation_job_id,
            organization_id=ORG_A,
            workspace_id=WORKSPACE_A,
            evaluated_at=now + timedelta(days=31),
        )
        assert expired_quality is not None
        assert (expired_quality.active_override_count, expired_quality.effective_warning_count) == (0, 1)
        with pytest.raises(QualityWarningOverrideError) as overlap:
            service.override(
                replace(
                    command,
                    request_id="99999999-7777-4777-8777-999999999999",
                    reason="A second overlapping acknowledgement must not replace governed history.",
                )
            )
        assert overlap.value.code == "active_override_exists"

        evidence = ValidationEvidenceService(
            PostgresValidationEvidenceRepository(pool, scope),
            AuthorizationService(identity, identity, clock=lambda: now + timedelta(seconds=4)),
        )
        from pulseiq.workspaces_postgres import PostgresValidationRunDirectory

        run_directory = PostgresValidationRunDirectory(pool, scope)
        run_page = run_directory.list_runs(after=None, limit=1)
        assert len(run_page.entries) == 1 and run_page.entries[0].validation_run_id == validation_job_id
        assert run_page.entries[0].row_count == artifact.rows
        assert run_page.next_after is None
        position = f"{run_page.entries[0].completed_at.isoformat()}|{validation_job_id}"
        assert run_directory.list_runs(after=position, limit=1).entries == ()
        evidence_scope = EvidenceScope(ORG_A, WORKSPACE_A, validation_job_id)
        details = evidence.details(actor, evidence_scope)
        assert details.dataset_version_id == DATASET_VERSION_UPLOAD
        assert details.mapping_version_id == mapping_version_id
        assert details.artifact_sha256 == artifact.parquet_sha256
        assert details.schema_fingerprint == artifact.schema_fingerprint
        assert (details.row_count, details.column_count) == (artifact.rows, artifact.columns)
        assert len(details.dimensions) == len(details.capabilities) == 6
        assert any(item.blocking_issue_codes for item in details.capabilities)
        assert evidence.can_acknowledge(actor, evidence_scope)
        with pytest.raises(ValidationEvidenceError):
            evidence.details(actor, replace(evidence_scope, validation_run_id=REQUEST_A))
        first_page = evidence.issues(actor, evidence_scope, limit=2)
        assert [item.issue_ordinal for item in first_page.items] == [1, 2]
        assert first_page.next_after == 2
        second_page = evidence.issues(actor, evidence_scope, after=2, limit=2)
        assert [item.issue_ordinal for item in second_page.items] == [3, 4]
        last_page = evidence.issues(actor, evidence_scope, after=4, limit=2)
        assert [item.issue_ordinal for item in last_page.items] == [5, 6]
        assert last_page.next_after is None
        assert first_page.items[0].issue.code == "duplicate_rows"
        assert first_page.items[0].issue.override_allowed
        assert all(
            value.startswith("sha256:")
            for page in (first_page, second_page, last_page)
            for item in page.items
            for value in item.issue.masked_examples
        )
        history = evidence.overrides(actor, evidence_scope, issue_ordinal=1)
        assert history.items == (override_result.override,)
        assert history.next_after is None
        assert evidence.overrides(actor, evidence_scope, issue_ordinal=2).items == ()
        assert (
            evidence.overrides(actor, evidence_scope, issue_ordinal=1, after=override_result.override.override_id).items
            == ()
        )

        # Exercise the actual HTTP -> signed session -> current membership -> RLS path.
        def api_clock() -> datetime:
            return now + timedelta(seconds=4)

        origin = "https://app.pulseiq.africa"
        codec = BrowserSessionCodec(
            BrowserSessionKey("test", b"a" * 32, b"b" * 32),
            policy=BrowserSessionPolicy(frozenset({origin})),
        )
        envelope = codec.issue(actor, now=api_clock())
        api = create_quality_application(
            services=postgres_quality_services(pool, clock=api_clock),
            sessions=codec,
            cursors=EvidenceCursorCodec(b"c" * 32, clock=api_clock),
            limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"d" * 32, clock=api_clock),
            security=HttpSecurityPolicy(origin, frozenset({origin})),
            clock=api_clock,
            cases_enabled=True,
        )
        from pulseiq.workspace_api import create_workspace_application, postgres_workspace_services

        workspace_application = create_workspace_application(
            services=postgres_workspace_services(pool, clock=api_clock),
            sessions=codec,
            cursors=EvidenceCursorCodec(b"e" * 32, clock=api_clock),
            limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"f" * 32, clock=api_clock),
            security=HttpSecurityPolicy(origin, frozenset({origin})),
            clock=api_clock,
            cases_enabled=True,
            activation_enabled=True,
        )
        from pulseiq.case_api import create_case_application, postgres_case_services

        case_application = create_case_application(
            services=postgres_case_services(pool, clock=api_clock),
            sessions=codec,
            cursors=EvidenceCursorCodec(b"g" * 32, clock=api_clock),
            limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"h" * 32, clock=api_clock),
            security=HttpSecurityPolicy(origin, frozenset({origin})),
            clock=api_clock,
        )
        case_path = f"/api/v1/organizations/{ORG_A}/workspaces/{WORKSPACE_A}/cases"
        api_path = f"/api/v1/organizations/{ORG_A}/workspaces/{WORKSPACE_A}/validation-runs/{validation_job_id}"

        async def http_call(
            resource: str,
            *,
            mutation: bool = False,
            csrf: bool = True,
            data: dict | None = None,
            key: str | None = None,
        ) -> tuple[int, object]:
            messages: list[dict[str, object]] = []
            payload = json.dumps(
                data if data is not None else {"reason": command.reason, "expires_at": command.expires_at.isoformat()}
            ).encode()
            headers = [(b"cookie", envelope.set_cookie.split(";", 1)[0].encode())]
            if mutation:
                headers.extend(
                    [
                        (b"origin", origin.encode()),
                        (b"content-type", b"application/json"),
                        (b"idempotency-key", (key or command.request_id).encode()),
                    ]
                )
                if csrf:
                    headers.append((b"x-csrf-token", envelope.csrf_token.encode()))

            async def receive() -> dict[str, object]:
                return {"type": "http.request", "body": payload if mutation else b"", "more_body": False}

            async def send(message: dict[str, object]) -> None:
                messages.append(message)

            selected_application = (
                case_application
                if resource.startswith("/api/")
                else workspace_application
                if resource.startswith("/workspace")
                else api
            )
            path, _, query = (
                resource if resource.startswith(("/workspace", "/api/")) else api_path + resource
            ).partition("?")
            await selected_application(
                {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": "POST" if mutation else "GET",
                    "scheme": "https",
                    "server": ("app.pulseiq.africa", 443),
                    "client": ("127.0.0.1", 1234),
                    "path": path,
                    "raw_path": path.encode(),
                    "root_path": "",
                    "query_string": query.encode(),
                    "headers": headers,
                },
                receive,
                send,
            )
            response_headers = dict(messages[0]["headers"])
            payload = messages[1]["body"]
            content = (
                payload.decode()
                if response_headers.get(b"content-type", b"").startswith(b"text/html")
                else json.loads(payload)
            )
            return int(messages[0]["status"]), content

        status, directory_document = asyncio.run(http_call("/workspace"))
        assert status == 200 and "Open validation evidence" in directory_document
        status, runs_document = asyncio.run(http_call(f"/workspace/organizations/{ORG_A}/workspaces/{WORKSPACE_A}"))
        assert status == 200 and api_path + "/review" in runs_document
        assert "Blocking issues" in runs_document
        assert f"datasets/{DATASET_A}/activation/review?run={validation_job_id}" in runs_document
        assert asyncio.run(http_call(f"/workspace/organizations/{ORG_B}/workspaces/{WORKSPACE_B}"))[0] == 403
        status, document = asyncio.run(http_call("/review"))
        assert status == 200 and "Review the evidence." in document
        assert envelope.csrf_token in document
        foreign_evidence = PostgresValidationEvidenceRepository(pool, DatabaseScope(ACTOR_B, ORG_B, WORKSPACE_B))
        assert foreign_evidence.get_run(EvidenceScope(ORG_B, WORKSPACE_B, validation_job_id)) is None
        status, body = asyncio.run(http_call("/metadata"))
        assert status == 200 and body["can_acknowledge"] is True
        assert body["run"]["mapping_version_id"] == mapping_version_id
        assert body["run"]["artifact_sha256"] == artifact.parquet_sha256
        assert len(body["run"]["dimensions"]) == 6
        status, body = asyncio.run(http_call("/quality"))
        assert status == 200 and body["status"] == "blocked"
        assert body["effective_warning_count"] == 0
        status, body = asyncio.run(http_call("/issues?limit=2"))
        assert status == 200 and len(body["items"]) == 2 and body["next_cursor"]
        assert asyncio.run(http_call("/issues/1/overrides", mutation=True, csrf=False))[0] == 403
        status, body = asyncio.run(http_call("/issues/1/overrides", mutation=True))
        assert status == 200 and body["replayed"] is True
        assert asyncio.run(http_call("/metadata"))[1]["can_investigate"] is True
        creation = {
            "validation_run_id": validation_job_id,
            "issue_ordinal": 1,
            "reason": "Investigate the stored finding through authenticated HTTP.",
        }
        status, created_case = asyncio.run(http_call(case_path, mutation=True, data=creation, key=str(UUID(int=301))))
        assert status == 200 and created_case["revision"] == 1
        saved_case_id = created_case["case_id"]
        status, case_metadata = asyncio.run(http_call(case_path + "/" + saved_case_id))
        assert status == 200 and case_metadata["case"]["validation_run_id"] == validation_job_id
        assert "start" in case_metadata["actions"] and case_metadata["member_labels"][ACTOR_E] == "Team member"
        action = {
            "expected_revision": 1,
            "action": "start",
            "reason": "Started the source follow-up through protected HTTP.",
        }
        assert (
            asyncio.run(
                http_call(
                    case_path + "/" + saved_case_id + "/events", mutation=True, data=action, key=str(UUID(int=302))
                )
            )[1]["revision"]
            == 2
        )
        assert (
            asyncio.run(
                http_call(
                    case_path + "/" + saved_case_id + "/events", mutation=True, data=action, key=str(UUID(int=302))
                )
            )[1]["revision"]
            == 2
        )
        status, case_page = asyncio.run(http_call(case_path + "?limit=1"))
        assert status == 200 and case_page["items"][0]["case_id"] == saved_case_id
        assert case_page["items"][0]["finding"]
        status, case_document = asyncio.run(http_call(case_path + "/" + saved_case_id + "/review"))
        assert status == 200 and "Original evidence" in case_document and "Record action" in case_document
        assert asyncio.run(http_call(case_path + "/review?run=" + validation_job_id + "&issue=1"))[0] == 200
        status, events = asyncio.run(http_call(case_path + "/" + saved_case_id + "/events?limit=1"))
        assert status == 200 and len(events["items"]) == 1 and events["next_cursor"]

    with psycopg.connect(migrated_database) as connection:
        summary = connection.execute(
            """
            SELECT version.status, job.status, run.verdict, run.row_count,
                   run.block_count, count(issue.issue_ordinal)
            FROM pulseiq.dataset_versions AS version
            JOIN pulseiq.import_jobs AS job USING (dataset_version_id)
            JOIN pulseiq.validation_runs AS run USING (dataset_version_id)
            JOIN pulseiq.validation_issues AS issue USING (validation_run_id)
            WHERE version.dataset_version_id = %s AND job.job_id = %s
            GROUP BY version.status, job.status, run.verdict, run.row_count, run.block_count
            """,
            (DATASET_VERSION_UPLOAD, validation_job_id),
        ).fetchone()
        assert summary == ("ready", "succeeded", "passed", 2, 5, 6)
        persisted_override = connection.execute(
            """
            SELECT issue.rule_id, override.overridden_by::text, event.action
            FROM pulseiq.validation_issue_overrides AS override
            JOIN pulseiq.validation_issues AS issue USING (validation_run_id, issue_ordinal)
            JOIN pulseiq.audit_events AS event ON event.target_id = override.override_id
            WHERE override.validation_run_id = %s
            """,
            (validation_job_id,),
        ).fetchone()
        assert persisted_override == ("duplicate_rows", ACTOR_E, "quality.warning_overridden")
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            connection.execute(
                "UPDATE pulseiq.validation_runs SET verdict = 'blocked' WHERE validation_run_id = %s",
                (validation_job_id,),
            )
        connection.rollback()
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            connection.execute(
                "UPDATE pulseiq.validation_issue_overrides SET reason = 'Changed reason' WHERE validation_run_id = %s",
                (validation_job_id,),
            )

    with ConnectionPool(
        conninfo=migrated_database,
        min_size=1,
        max_size=1,
        configure=_configure_application_role,
    ) as pool:
        with pool.connection() as connection, connection.transaction():
            _set_application_context(
                connection,
                actor_id=ACTOR_E,
                organization_id=ORG_A,
                workspace_id=WORKSPACE_A,
            )
            assert connection.execute("SELECT count(*) FROM pulseiq.validation_runs").fetchone() == (1,)
            assert connection.execute("SELECT count(*) FROM pulseiq.validation_issue_overrides").fetchone() == (1,)
        with pool.connection() as connection, connection.transaction():
            _set_application_context(
                connection,
                actor_id=ACTOR_B,
                organization_id=ORG_B,
                workspace_id=WORKSPACE_B,
            )
            assert connection.execute("SELECT count(*) FROM pulseiq.validation_runs").fetchone() == (0,)
            assert connection.execute("SELECT count(*) FROM pulseiq.validation_issue_overrides").fetchone() == (0,)

    _assert_dataset_activation(migrated_database, validation_job_id)
    _assert_saved_case_workflow(migrated_database, validation_job_id, now)


def _assert_dataset_activation(admin_dsn: str, run_id: str) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    from pulseiq.activation_api import create_activation_application, postgres_activation_services
    from pulseiq.audit import AuditEvent
    from pulseiq.datasets.activation_postgres import PostgresActivationRepository
    from pulseiq.datasets.activation_service import (
        ActivateDataset,
        ActivationError,
        ActivationScope,
        DatasetActivationService,
    )
    from pulseiq.datasets.contracts import DatasetCapability

    scope = ActivationScope(ORG_A, WORKSPACE_A, DATASET_A)
    now = datetime.now(UTC)
    session_id = str(uuid4())
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO pulseiq.sessions(session_id,actor_id,authenticated_at,expires_at,status) "
            "VALUES(%s,%s,%s,%s,'active')",
            (session_id, ACTOR_E, now - timedelta(minutes=1), now + timedelta(minutes=10)),
        )
        lineage = connection.execute(
            """SELECT dataset_version_id::text,mapping_version_id::text,encode(artifact_sha256,'hex'),
                      encode(schema_fingerprint,'hex') FROM pulseiq.validation_runs WHERE validation_run_id=%s""",
            (run_id,),
        ).fetchone()
        acknowledgement_start = connection.execute(
            "SELECT overridden_at FROM pulseiq.validation_issue_overrides "
            "WHERE validation_run_id=%s AND issue_ordinal=1",
            (run_id,),
        ).fetchone()[0]
    actor = AuthenticatedActor(ACTOR_E, session_id, now - timedelta(minutes=1), now + timedelta(minutes=10), ("mfa",))
    capability = DatasetCapability.CUSTOMER_ANALYTICS
    with ConnectionPool(conninfo=admin_dsn, min_size=1, max_size=4, configure=_configure_application_role) as pool:
        database_scope = DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A)
        identity = PostgresIdentityRepository(pool, database_scope)
        authorization = AuthorizationService(identity, identity, clock=lambda: datetime.now(UTC))
        repository = PostgresActivationRepository(pool, database_scope)
        service = DatasetActivationService(repository, authorization, clock=lambda: datetime.now(UTC))
        command = ActivateDataset(
            actor,
            scope,
            run_id,
            *lineage,
            (capability,),
            0,
            str(uuid4()),
            "Reviewed customer analysis inputs and original warnings.",
        )
        codec = BrowserSessionCodec(
            BrowserSessionKey("activation", b"a" * 32, b"b" * 32),
            policy=BrowserSessionPolicy(frozenset({"https://app.pulseiq.africa"})),
        )
        envelope = codec.issue(actor, now=datetime.now(UTC))
        application = create_activation_application(
            services=postgres_activation_services(pool, clock=lambda: datetime.now(UTC)),
            sessions=codec,
            limits=RateLimitService(
                InMemoryRateLimitStore(), subject_pepper=b"c" * 32, clock=lambda: datetime.now(UTC)
            ),
            security=HttpSecurityPolicy("https://app.pulseiq.africa", frozenset({"https://app.pulseiq.africa"})),
            clock=lambda: datetime.now(UTC),
        )
        base = f"/api/v1/organizations/{ORG_A}/workspaces/{WORKSPACE_A}/datasets/{DATASET_A}/activation"

        async def http_call(suffix, method="GET", body=b""):
            path, _, query = (base + suffix).partition("?")
            sent = []
            headers = [("cookie", envelope.set_cookie.split(";", 1)[0])]
            if method == "POST":
                headers.extend(
                    [
                        ("origin", "https://app.pulseiq.africa"),
                        ("x-csrf-token", envelope.csrf_token),
                        ("content-type", "application/json"),
                        ("idempotency-key", command.request_id),
                    ]
                )

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(message):
                sent.append(message)

            await application(
                {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": method,
                    "scheme": "https",
                    "server": ("app.pulseiq.africa", 443),
                    "client": ("127.0.0.1", 1234),
                    "path": path,
                    "raw_path": path.encode(),
                    "root_path": "",
                    "query_string": query.encode(),
                    "headers": [(key.encode(), value.encode()) for key, value in headers],
                },
                receive,
                send,
            )
            response_headers = {key.decode(): value.decode() for key, value in sent[0]["headers"]}
            response_body = b"".join(message.get("body", b"") for message in sent[1:])
            return sent[0]["status"], response_body.decode() if response_headers.get("content-type", "").startswith(
                "text/html"
            ) else json.loads(response_body)

        status, preview = asyncio.run(http_call(f"/preview?run={run_id}&capability=customer_analytics"))
        assert status == 200 and preview["current"] is None and not preview["selection"]["rejection_codes"]
        assert len(preview["capability_options"]) == 5
        status, review = asyncio.run(http_call(f"/review?run={run_id}"))
        assert status == 200 and "Choose what feeds your analysis" in review
        status, access = asyncio.run(http_call("/session"))
        assert status == 200 and access["actor_id"] == ACTOR_E and access["csrf"]
        wire = {
            name: getattr(command, name)
            for name in (
                "validation_run_id",
                "dataset_version_id",
                "mapping_version_id",
                "artifact_sha256",
                "schema_fingerprint",
                "expected_revision",
                "reason",
            )
        }
        wire["capabilities"] = [capability.value]
        status, created = asyncio.run(http_call("", "POST", json.dumps(wire).encode()))
        assert status == 201 and created["decision"]["revision"] == 1 and not created["replayed"]
        status, replayed = asyncio.run(http_call("", "POST", json.dumps(wire).encode()))
        assert status == 200 and replayed["decision"] == created["decision"] and replayed["replayed"]
        assert asyncio.run(http_call("/current?capability=customer_analytics"))[0] == 200
        original = service.activate(command)
        assert original.decision.revision == 1 and original.replayed
        assert service.activate(command).decision == original.decision
        current = service.active(actor, scope, capability=capability)
        assert current.decision == original.decision
        assert current.eligibility.warning_issue_ordinals
        assert current.eligibility.acknowledged_warning_ordinals == (
            (1,) if acknowledgement_start <= current.eligibility.evaluated_at else ()
        )
        # The pre-existing quality fixture uses an injected acknowledgement
        # clock. Exercise its later effective state without a wall-clock sleep.
        effective_service = DatasetActivationService(
            repository, authorization, clock=lambda: max(datetime.now(UTC), acknowledgement_start)
        )
        assert effective_service.active(
            actor, scope, capability=capability
        ).eligibility.acknowledged_warning_ordinals == (1,)
        with pytest.raises(ActivationError) as error:
            service.active(actor, scope, capability=DatasetCapability.TRANSACTION_ANALYTICS)
        assert error.value.code == "capability_not_activated"

        def attempt(value):
            try:
                return service.activate(value)
            except ActivationError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    attempt,
                    (
                        replace(command, request_id=str(uuid4()), expected_revision=1),
                        replace(command, request_id=str(uuid4()), expected_revision=1),
                    ),
                )
            )
        assert results.count("activation_revision_conflict") == 1
        identical = replace(command, request_id=str(uuid4()), expected_revision=2)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(service.activate, (identical, identical)))
        assert sum(result.replayed for result in results) == 1
        assert results[0].decision == results[1].decision
        assert service.activate(command).decision == original.decision
        assert service.active(actor, scope, capability=capability).decision.revision == 3
        with pytest.raises(ActivationError) as error:
            service.activate(replace(command, reason="Changed original activation intent."))
        assert error.value.code == "activation_request_conflict"

        class FailingAudit(PostgresActivationRepository):
            def _insert_audit(self, connection, event):
                super()._insert_audit(connection, event)
                raise RuntimeError("injected activation audit failure")

        failing = DatasetActivationService(
            FailingAudit(pool, database_scope), authorization, clock=lambda: datetime.now(UTC)
        )
        with pytest.raises(RuntimeError, match="injected activation audit failure"):
            failing.activate(replace(command, request_id=str(uuid4()), expected_revision=3))
        assert service.active(actor, scope, capability=capability).decision.revision == 3

        # Bypass service checks to prove the database rejects an unfit capability
        # and rolls back the otherwise matching audit event in the same transaction.
        forged = replace(
            original.decision,
            activation_id=str(uuid4()),
            revision=4,
            request_id=str(uuid4()),
            audit_event_id=str(uuid4()),
            activated_at=datetime.now(UTC),
            eligibility=replace(original.decision.eligibility, capabilities=(DatasetCapability.MODEL_EXPLORATION,)),
        )
        audit = AuditEvent(
            forged.audit_event_id,
            forged.activated_at,
            ORG_A,
            WORKSPACE_A,
            ACTOR_E,
            "dataset.activated",
            "dataset_activation",
            forged.activation_id,
            forged.request_id,
            forged.reason,
            "sha256:" + "a" * 64,
            "sha256:" + "b" * 64,
        )
        with pytest.raises(psycopg.errors.CheckViolation), repository.transaction(actor, scope) as transaction:
            transaction.authorize(Permission.DATASET_MANAGE, at=datetime.now(UTC))
            transaction.current()
            transaction.append(forged, audit, expected_revision=3)

        with pool.connection() as connection, connection.transaction():
            _set_application_context(connection, actor_id=ACTOR_B, organization_id=ORG_B, workspace_id=WORKSPACE_B)
            assert connection.execute("SELECT count(*) FROM pulseiq.dataset_activations").fetchone() == (0,)
            assert connection.execute("SELECT count(*) FROM pulseiq.dataset_active_pointers").fetchone() == (0,)
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            pool.connection() as connection,
            connection.transaction(),
        ):
            _set_application_context(connection, actor_id=ACTOR_E, organization_id=ORG_A, workspace_id=WORKSPACE_A)
            connection.execute("UPDATE pulseiq.dataset_activations SET reason='Attempt to rewrite activation history.'")

        # Fresh signed credentials truncate to seconds just like browser cookies.
        fresh_session = str(uuid4())
        fresh_time = datetime.now(UTC)
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.sessions SET status='revoked',revoked_at=clock_timestamp() WHERE session_id=%s",
                (session_id,),
            )
            connection.execute(
                "INSERT INTO pulseiq.sessions(session_id,actor_id,authenticated_at,expires_at,status) "
                "VALUES(%s,%s,%s,%s,'active')",
                (fresh_session, ACTOR_E, fresh_time - timedelta(minutes=1), fresh_time + timedelta(minutes=10)),
            )
        fresh_actor = replace(
            actor,
            session_id=fresh_session,
            authenticated_at=(fresh_time - timedelta(minutes=1)).replace(microsecond=0),
            expires_at=(fresh_time + timedelta(minutes=10)).replace(microsecond=0),
        )
        assert service.activate(replace(command, actor=fresh_actor)).decision == original.decision
        with pytest.raises(ActivationError):
            service.activate(command)
        # Direct adapter use must enforce revocation too, before a replay read.
        with pytest.raises(ActivationError), repository.transaction(actor, scope) as transaction:
            transaction.authorize(Permission.DATASET_MANAGE, at=datetime.now(UTC))
            transaction.find_request(command.request_id)
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            assert connection.execute("SELECT count(*) FROM pulseiq.dataset_activations").fetchone() == (3,)
            assert connection.execute(
                """SELECT count(*) FROM pulseiq.dataset_activations newer
                   JOIN pulseiq.dataset_activations older ON older.dataset_id=newer.dataset_id
                       AND older.organization_id=newer.organization_id AND older.workspace_id=newer.workspace_id
                       AND older.revision=newer.revision-1
                   JOIN pulseiq.audit_events previous_event ON previous_event.event_id=older.audit_event_id
                   JOIN pulseiq.audit_events current_event ON current_event.event_id=newer.audit_event_id
                   WHERE current_event.before_hash=previous_event.after_hash"""
            ).fetchone() == (2,)
            assert connection.execute(
                "SELECT count(*) FROM pulseiq.audit_events WHERE action='dataset.activated'"
            ).fetchone() == (3,)
            connection.execute(
                "UPDATE pulseiq.dataset_versions SET status='quarantined',failure_code='test_quarantine' "
                "WHERE dataset_version_id=%s",
                (lineage[0],),
            )
        with pytest.raises(ActivationError) as error:
            service.active(fresh_actor, scope, capability=capability)
        assert error.value.code == "active_dataset_ineligible"
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.dataset_versions SET status='ready',failure_code=NULL WHERE dataset_version_id=%s",
                (lineage[0],),
            )


def _assert_saved_case_workflow(admin_dsn: str, run_id: str, now: datetime) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    from pulseiq.audit import AuditEvent
    from pulseiq.cases import (
        CaseAction,
        CaseDisposition,
        CaseError,
        CaseFilters,
        CaseScope,
        CaseStatus,
        ChangeSavedCase,
        CreateSavedCase,
        SavedCaseService,
    )
    from pulseiq.cases_postgres import PostgresCaseRepository

    session_c = str(uuid4())
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute("UPDATE pulseiq.memberships SET role='approver' WHERE membership_id=%s", (MEMBERSHIP_A,))
        connection.execute(
            "UPDATE pulseiq.memberships SET case_label='Source steward' WHERE membership_id=%s", (MEMBERSHIP_E,)
        )
        connection.execute(
            "UPDATE pulseiq.memberships SET case_label='Risk reviewer' WHERE membership_id=%s", (MEMBERSHIP_C,)
        )
        connection.execute(
            "UPDATE pulseiq.memberships SET role='risk_reviewer' WHERE membership_id=%s", (MEMBERSHIP_C,)
        )
        connection.execute(
            """INSERT INTO pulseiq.sessions(session_id,actor_id,authenticated_at,expires_at,status)
               VALUES(%s,%s,%s,%s,'active')""",
            (session_c, ACTOR_C, now - timedelta(minutes=5), now + timedelta(minutes=10)),
        )
    actors = {
        identifier: AuthenticatedActor(
            identifier, session, now - timedelta(minutes=5), now + timedelta(minutes=10), ("federated", "mfa")
        )
        for identifier, session in ((ACTOR_E, SESSION_E), (ACTOR_C, session_c), (ACTOR_A, SESSION_A))
    }
    scope = CaseScope(ORG_A, WORKSPACE_A)
    with ConnectionPool(conninfo=admin_dsn, min_size=1, max_size=4, configure=_configure_application_role) as pool:

        def service(identifier: str, repository: PostgresCaseRepository | None = None) -> SavedCaseService:
            database_scope = DatabaseScope(identifier, ORG_A, WORKSPACE_A)
            identity = PostgresIdentityRepository(pool, database_scope)
            authorization = AuthorizationService(identity, identity, clock=lambda: now + timedelta(seconds=8))
            repository = repository or PostgresCaseRepository(pool, database_scope)
            return SavedCaseService(
                repository,
                authorization,
                identity,
                ValidationEvidenceService(PostgresValidationEvidenceRepository(pool, database_scope), authorization),
                clock=lambda: now + timedelta(seconds=8),
                directory=repository,
                search_directory=repository,
            )

        command = CreateSavedCase(
            actors[ACTOR_E],
            scope,
            run_id,
            1,
            "Investigate the source duplicates without changing validation.",
            str(uuid4()),
        )
        created = service(ACTOR_E).create(command)
        assert service(ACTOR_E).create(command) == created
        assert service(ACTOR_E).get(actors[ACTOR_E], scope, created.case_id) == created
        page = service(ACTOR_E).list_cases(actors[ACTOR_E], scope, limit=1)
        assert len(page) == 1 and page[0].case_id == created.case_id and page[0].owner_label == "Source steward"
        assert page[0].finding
        for filters, expected in (
            (CaseFilters(query=created.case_id, owner="mine", status="open", due="undated"), True),
            (CaseFilters(query=created.case_id, due="overdue"), False),
            (CaseFilters(query="%' OR 1=1 --"), False),
            (CaseFilters(query=created.case_id, status="resolved"), False),
        ):
            found = service(ACTOR_E).search_cases(actors[ACTOR_E], scope, filters=filters)
            assert any(item.case_id == created.case_id for item in found) is expected
        assert not service(ACTOR_C).search_cases(
            actors[ACTOR_C], scope, filters=CaseFilters(query=created.case_id, owner="mine")
        )
        position = f"{page[0].created_at.isoformat()}|{page[0].case_id}"
        assert (
            service(ACTOR_E).list_cases(actors[ACTOR_E], scope, after=position, limit=1)[0].case_id != created.case_id
        )
        assignees = service(ACTOR_C).assignees(actors[ACTOR_C], scope, limit=1)
        assert len(assignees) == 1 and assignees[0].label == "Risk reviewer"
        next_assignee = service(ACTOR_C).assignees(actors[ACTOR_C], scope, after=assignees[0].actor_id, limit=1)
        assert len(next_assignee) == 1 and next_assignee[0].label == "Source steward"
        assert service(ACTOR_E).labels(actors[ACTOR_E], created)[ACTOR_E] == "Source steward"
        with (
            pool.connection() as connection,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            connection.transaction(),
        ):
            _set_application_context(connection, actor_id=ACTOR_E, organization_id=ORG_A, workspace_id=WORKSPACE_A)
            connection.execute(
                "UPDATE pulseiq.memberships SET case_label='Forged label' WHERE membership_id=%s", (MEMBERSHIP_E,)
            )
        assigned = service(ACTOR_C).change(
            ChangeSavedCase(
                actors[ACTOR_C],
                scope,
                created.case_id,
                1,
                CaseAction.ASSIGN,
                "Assign source follow-up to a current verified reviewer.",
                str(uuid4()),
                owner_actor_id=ACTOR_C,
                due_date=now.date(),
            )
        )
        started = service(ACTOR_C).change(
            ChangeSavedCase(
                actors[ACTOR_C],
                scope,
                created.case_id,
                2,
                CaseAction.START,
                "Started reviewing the immutable source evidence.",
                str(uuid4()),
            )
        )
        assert assigned.current.owner_actor_id == ACTOR_C
        for due in ("today", "week"):
            found = service(ACTOR_C).search_cases(
                actors[ACTOR_C], scope, filters=CaseFilters(query=created.case_id, owner="mine", due=due)
            )
            assert len(found) == 1 and found[0].case_id == created.case_id
        with pytest.raises(CaseError) as own:
            service(ACTOR_C).change(
                ChangeSavedCase(
                    actors[ACTOR_C],
                    scope,
                    created.case_id,
                    3,
                    CaseAction.RESOLVE,
                    "Attempted self-resolution must require independent review.",
                    str(uuid4()),
                    disposition=CaseDisposition.NO_ACTION_REQUIRED,
                )
            )
        assert own.value.code == "independent_case_review_required"
        note_commands = [
            ChangeSavedCase(
                actors[ACTOR_C],
                scope,
                created.case_id,
                3,
                CaseAction.NOTE,
                f"Concurrent source review note number {index}.",
                str(uuid4()),
            )
            for index in range(2)
        ]

        def write_note(command: ChangeSavedCase) -> str:
            try:
                service(ACTOR_C).change(command)
                return "committed"
            except CaseError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(write_note, note_commands))
        assert sorted(results) == ["case_revision_conflict", "committed"]
        current = service(ACTOR_E).get(actors[ACTOR_E], scope, created.case_id)
        assert current.current.revision == 4
        assert service(ACTOR_E).create(command) == created  # Exact original response after later actions.

        class FailAfterAudit(PostgresCaseRepository):
            def _insert_audit(self, connection: psycopg.Connection, event: AuditEvent) -> None:
                super()._insert_audit(connection, event)
                raise RuntimeError("Injected audit transaction failure")

        with pytest.raises(RuntimeError, match="Injected audit"):
            service(ACTOR_C, FailAfterAudit(pool, DatabaseScope(ACTOR_C, ORG_A, WORKSPACE_A))).change(
                ChangeSavedCase(
                    actors[ACTOR_C],
                    scope,
                    created.case_id,
                    4,
                    CaseAction.NOTE,
                    "This attempted action must roll back with its audit.",
                    str(uuid4()),
                )
            )
        assert service(ACTOR_E).get(actors[ACTOR_E], scope, created.case_id) == current
        resolved = service(ACTOR_A).change(
            ChangeSavedCase(
                actors[ACTOR_A],
                scope,
                created.case_id,
                4,
                CaseAction.RESOLVE,
                "Independent reviewer confirms that follow-up was recorded.",
                str(uuid4()),
                disposition=CaseDisposition.DATA_CORRECTION_REQUESTED,
            )
        )
        assert resolved.current.status is CaseStatus.RESOLVED
        reopened = service(ACTOR_E).change(
            ChangeSavedCase(
                actors[ACTOR_E],
                scope,
                created.case_id,
                5,
                CaseAction.REOPEN,
                "New source evidence requires another investigation.",
                str(uuid4()),
            )
        )
        assert reopened.evidence_json == created.evidence_json and reopened.current.revision == 6
        assert reopened.events[:3] == started.events
        other = PostgresCaseRepository(pool, DatabaseScope(ACTOR_B, ORG_B, WORKSPACE_B))
        assert other.get(CaseScope(ORG_B, WORKSPACE_B), created.case_id) is None
        with pytest.raises(ValueError, match="outside"):
            other.get(scope, created.case_id)
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.sessions SET status='revoked',revision=revision+1,revoked_at=clock_timestamp() "
                "WHERE session_id=%s",
                (SESSION_E,),
            )
            new_session = str(uuid4())
            connection.execute(
                """INSERT INTO pulseiq.sessions(session_id,actor_id,authenticated_at,expires_at,status)
                   VALUES(%s,%s,%s,%s,'active')""",
                (new_session, ACTOR_E, now, now + timedelta(minutes=10)),
            )
        with pytest.raises(CaseError) as revoked:
            service(ACTOR_E).get(actors[ACTOR_E], scope, created.case_id)
        assert revoked.value.code == "case_access_denied"
        fresh_actor = replace(actors[ACTOR_E], session_id=new_session, authenticated_at=now)
        assert service(ACTOR_E).get(fresh_actor, scope, created.case_id) == reopened
        with pytest.raises(CaseError) as stale_commit:
            service(ACTOR_E)._commit(reopened, actors[ACTOR_E], expected_revision=5)
        assert stale_commit.value.code == "case_access_denied"

    with psycopg.connect(admin_dsn) as connection:
        assert connection.execute(
            "SELECT count(*) FROM pulseiq.case_events WHERE case_id=%s", (created.case_id,)
        ).fetchone() == (6,)
        assert connection.execute(
            "SELECT count(*) FROM pulseiq.audit_events WHERE target_type='saved_case' AND target_id=%s",
            (created.case_id,),
        ).fetchone() == (6,)
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            connection.execute("DELETE FROM pulseiq.case_events WHERE case_id=%s", (created.case_id,))
        connection.rollback()
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            connection.execute("UPDATE pulseiq.saved_cases SET evidence_json='{}' WHERE case_id=%s", (created.case_id,))
        connection.rollback()
        with pytest.raises(psycopg.errors.CheckViolation), connection.transaction():
            connection.execute(
                """INSERT INTO pulseiq.saved_cases(case_id,organization_id,workspace_id,validation_run_id,
                       issue_ordinal,created_by,created_at,evidence_json,evidence_sha256)
                       VALUES(%s,%s,%s,%s,1,%s,%s,%s,decode(%s,'hex'))""",
                (
                    str(uuid4()),
                    ORG_A,
                    WORKSPACE_A,
                    run_id,
                    ACTOR_E,
                    now,
                    created.evidence_json,
                    created.evidence_sha256,
                ),
            )
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            connection.execute(
                """INSERT INTO pulseiq.saved_cases(case_id,organization_id,workspace_id,validation_run_id,
                   issue_ordinal,created_by,created_at,evidence_json,evidence_sha256)
                   VALUES(%s,%s,%s,%s,1,%s,%s,%s,decode(%s,'hex'))""",
                (
                    str(uuid4()),
                    ORG_B,
                    WORKSPACE_B,
                    run_id,
                    ACTOR_B,
                    now,
                    created.evidence_json,
                    created.evidence_sha256,
                ),
            )
