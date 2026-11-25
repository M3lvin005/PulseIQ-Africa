"""Worker startup accepts narrow lifecycle grants and rejects role drift."""

import secrets
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import migrated_database as migrated_database

from pulseiq.saved_worker import SavedWorkerError, candidate_jobs, verify_worker_role


def test_worker_direct_login_accepts_column_scoped_grants(migrated_database: str) -> None:
    password = secrets.token_urlsafe(32)
    with psycopg.connect(migrated_database, autocommit=True) as admin:
        admin.execute(sql.SQL("ALTER ROLE pulseiq_worker LOGIN PASSWORD {}").format(sql.Literal(password)))
    try:
        with ConnectionPool(
            make_conninfo(migrated_database, user="pulseiq_worker", password=password),
            min_size=1,
            max_size=1,
            timeout=5,
        ) as pool:
            pool.wait(timeout=10)
            verify_worker_role(pool)
            assert candidate_jobs(pool, at=datetime.now(UTC)) == ()
            with pool.connection() as connection:
                assert connection.execute(
                    "SELECT has_table_privilege(current_user,'pulseiq.dataset_versions','UPDATE')"
                ).fetchone() == (False,)
            with psycopg.connect(migrated_database, autocommit=True) as admin:
                admin.execute("ALTER ROLE pulseiq_worker BYPASSRLS")
            with pytest.raises(SavedWorkerError):
                verify_worker_role(pool)
    finally:
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute("ALTER ROLE pulseiq_worker NOLOGIN NOBYPASSRLS PASSWORD NULL")
