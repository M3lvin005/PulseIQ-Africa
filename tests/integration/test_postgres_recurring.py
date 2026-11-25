"""Real RLS scheduler, duplicate protection, recovery and existing scan-job bridge."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import ACTOR_A, ACTOR_E, ORG_A, WORKSPACE_A, _configure_application_role
from test_postgres_identity_rls import migrated_database as migrated_database

from pulseiq.postgres import DatabaseScope
from pulseiq.recurring import ConnectionError, SourceDefinition, snapshot
from pulseiq.recurring_postgres import PostgresRecurringRepository


class Storage:
    def __init__(self):
        self.objects = {}

    def write(self, key, value):
        self.objects[key] = value.csv_bytes


def test_durable_recurring_enqueue_unchanged_fencing_recovery_and_revocation(migrated_database):
    now = datetime.now(UTC)
    source = SourceDefinition(
        str(uuid4()),
        ORG_A,
        WORKSPACE_A,
        ACTOR_E,
        str(uuid4()),
        "Sales feed",
        "https_json",
        60,
        ("id",),
        "PULSEIQ_SOURCE_TOKEN",
        {"url": "https://example.com/data", "columns": ["id", "value"]},
    )
    payload = snapshot(["id", "value"], [["a", 1]], ("id",))
    store = Storage()
    with ConnectionPool(migrated_database, min_size=1, max_size=2, configure=_configure_application_role) as pool:
        repository = PostgresRecurringRepository(pool, DatabaseScope(ACTOR_E, ORG_A, WORKSPACE_A))
        repository.register(source, now)
        repository.register(source, now)
        with pytest.raises(ConnectionError):
            repository.register(replace(source, label="Changed"), now)
        claim = repository.claim(source, now)
        assert claim is not None and repository.claim(source, now) is None
        assert repository.complete(claim, payload, store, now) == "import_queued"
        assert len(store.objects) == 1
        with pytest.raises(ConnectionError):
            repository.complete(claim, payload, store, now)
        status = repository.status(now)
        assert status["history"][0]["summary"]["rows"] == 1
        version = status["history"][0]["dataset_version_id"]
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            assert admin.execute(
                "SELECT status FROM pulseiq.dataset_versions WHERE dataset_version_id=%s", (version,)
            ).fetchone() == ("uploaded",)
            assert admin.execute(
                "SELECT job_type FROM pulseiq.import_jobs WHERE dataset_version_id=%s", (version,)
            ).fetchone() == ("dataset.scan",)
        later = now + timedelta(hours=1)
        claim = repository.claim(source, later)
        assert repository.complete(claim, payload, store, later) == "unchanged"
        assert len(store.objects) == 1
        repository.control(source.connection_id, "retry", later)
        claim = repository.claim(source, later)
        repository.fail(claim, ConnectionError("source_credentials_revoked"), later)
        assert repository.status(later)["sources"][0]["enabled"] is False
        repository.control(source.connection_id, "resume", later)
        claim = repository.claim(source, later)
        repository.control(source.connection_id, "pause", later)
        with pytest.raises(ConnectionError):
            repository.complete(claim, payload, store, later)
        other = PostgresRecurringRepository(pool, DatabaseScope(ACTOR_A, ORG_A, WORKSPACE_A))
        assert len(other.status(later)["sources"]) == 1
        with pytest.raises(ConnectionError):
            other.control(source.connection_id, "retry", later)
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute(
                """UPDATE pulseiq.memberships SET status='revoked',revoked_at=clock_timestamp(),
                          revision=revision+1 WHERE actor_id=%s""",
                (ACTOR_E,),
            )
        with pytest.raises(ConnectionError):
            repository.status(later)
