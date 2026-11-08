"""Actual login identities for retained-host startup guards, never SET ROLE."""

from __future__ import annotations

import secrets

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import migrated_database as migrated_database

from pulseiq.saved_host import SavedHostStartupError, verify_runtime_role


def test_saved_host_verifies_real_runtime_logins_and_rejects_privilege_drift(migrated_database: str) -> None:
    credentials = {role: secrets.token_urlsafe(32) for role in ("pulseiq_app", "pulseiq_auth")}
    with psycopg.connect(migrated_database, autocommit=True) as admin:
        for role, password in credentials.items():
            admin.execute(
                sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
            )
    try:
        for role, password in credentials.items():
            direct = make_conninfo(migrated_database, user=role, password=password)
            with ConnectionPool(direct, min_size=1, max_size=1, timeout=5, kwargs={"connect_timeout": 5}) as pool:
                pool.wait(timeout=10)
                verify_runtime_role(pool, role)
                with pytest.raises(SavedHostStartupError):
                    verify_runtime_role(pool, "pulseiq_auth" if role == "pulseiq_app" else "pulseiq_app")
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute("ALTER ROLE pulseiq_app BYPASSRLS")
        with ConnectionPool(
            make_conninfo(migrated_database, user="pulseiq_app", password=credentials["pulseiq_app"]),
            min_size=1,
            max_size=1,
        ) as pool:
            pool.wait(timeout=10)
            with pytest.raises(SavedHostStartupError):
                verify_runtime_role(pool, "pulseiq_app")
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute("ALTER ROLE pulseiq_app NOBYPASSRLS")
            admin.execute("ALTER TABLE pulseiq.dataset_active_pointers NO FORCE ROW LEVEL SECURITY")
        with ConnectionPool(
            make_conninfo(migrated_database, user="pulseiq_app", password=credentials["pulseiq_app"]),
            min_size=1,
            max_size=1,
        ) as pool:
            pool.wait(timeout=10)
            with pytest.raises(SavedHostStartupError):
                verify_runtime_role(pool, "pulseiq_app")
        with ConnectionPool(migrated_database, min_size=1, max_size=1) as pool:
            pool.wait(timeout=10)
            with pytest.raises(SavedHostStartupError):
                verify_runtime_role(pool, "pulseiq_app")
    finally:
        with psycopg.connect(migrated_database, autocommit=True) as admin:
            admin.execute("ALTER ROLE pulseiq_app NOLOGIN NOBYPASSRLS PASSWORD NULL")
            admin.execute("ALTER ROLE pulseiq_auth NOLOGIN PASSWORD NULL")
            admin.execute("ALTER TABLE pulseiq.dataset_active_pointers FORCE ROW LEVEL SECURITY")
