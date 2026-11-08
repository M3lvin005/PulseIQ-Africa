"""Persistence invariants; source-row correctness is tested at the reader boundary."""

import hashlib
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from test_postgres_identity_rls import (
    ACTOR_C,
    ORG_A,
    ORG_B,
    WORKSPACE_A,
    WORKSPACE_B,
    _configure_application_role,
    _set_application_context,
)
from test_postgres_identity_rls import (
    migrated_database as migrated_database,
)
from test_postgres_identity_rls import (
    test_postgres_validation_persists_evidence_settles_and_replays_safely as seed_validated_cases,
)

from pulseiq.audit import AuditEvent
from pulseiq.cases import CaseScope, case_json
from pulseiq.identity import AuthenticatedActor
from pulseiq.postgres import DatabaseScope
from pulseiq.saved_outcomes import OutcomeError, SavedOutcome, outcome_digest
from pulseiq.saved_outcomes_postgres import PostgresSavedOutcomeRepository


def test_saved_outcome_atomic_replay_immutability_tenant_and_revocation(migrated_database: str) -> None:
    seed_validated_cases(migrated_database)
    now = datetime.now(UTC) + timedelta(seconds=30)
    session_id = str(uuid4())
    scope = CaseScope(ORG_A, WORKSPACE_A)
    with psycopg.connect(migrated_database, autocommit=True) as connection:
        row = connection.execute(
            """SELECT c.case_id::text,c.validation_run_id::text,e.revision,r.dataset_version_id::text,
               r.mapping_version_id::text,encode(r.artifact_sha256,'hex') FROM pulseiq.saved_cases c
               JOIN pulseiq.case_events e ON e.case_id=c.case_id AND e.action='start' AND e.actor_id=%s
               JOIN pulseiq.validation_runs r USING(validation_run_id) LIMIT 1""",
            (ACTOR_C,),
        ).fetchone()
        assert row is not None
        connection.execute(
            "UPDATE pulseiq.memberships SET role='risk_reviewer',status='active' WHERE actor_id=%s", (ACTOR_C,)
        )
        connection.execute(
            """INSERT INTO pulseiq.sessions(session_id,actor_id,authenticated_at,expires_at,status)
            VALUES(%s,%s,%s,%s,'active')""",
            (session_id, ACTOR_C, now - timedelta(minutes=1), now + timedelta(hours=1)),
        )
    actor = AuthenticatedActor(
        ACTOR_C, session_id, now - timedelta(minutes=1), now + timedelta(hours=1), ("federated", "mfa")
    )
    source = {
        "validation_run_id": row[1],
        "dataset_version_id": row[3],
        "mapping_version_id": row[4],
        "artifact_sha256": row[5],
        "defaulted": 1,
    }
    evidence = case_json(
        {
            "definition_version": "canonical-defaulted/1",
            "comparability_confirmed": True,
            "transaction_key_sha256": "f" * 64,
            "causal_claim": False,
            "observation_date_source": "reviewer_attestation",
            "baseline": source,
            "follow_up": source,
        }
    )
    value = SavedOutcome(
        str(uuid4()),
        scope,
        row[0],
        row[2],
        ACTOR_C,
        now,
        now.date(),
        0,
        "Same canonical binary outcome definition.",
        "Observed a comparable matched source record.",
        row[1],
        row[1],
        1,
        1,
        evidence,
        hashlib.sha256(evidence.encode()).hexdigest(),
        str(uuid4()),
        "a" * 64,
        str(uuid4()),
    )
    audit = AuditEvent(
        value.audit_event_id,
        now,
        ORG_A,
        WORKSPACE_A,
        ACTOR_C,
        "case.outcome_observed",
        "saved_outcome",
        value.observation_id,
        value.request_id,
        "Matched source observation without causal claims.",
        "sha256:" + "0" * 64,
        "sha256:" + outcome_digest(asdict(value)),
    )
    with ConnectionPool(
        conninfo=migrated_database, min_size=1, max_size=2, configure=_configure_application_role
    ) as pool:
        repository = PostgresSavedOutcomeRepository(pool, DatabaseScope(ACTOR_C, ORG_A, WORKSPACE_A))
        assert repository.commit(value, audit, actor=actor) == value
        assert repository.commit(value, audit, actor=actor) == value
        assert repository.list(scope, value.case_id) == (value,)
        with pool.connection() as connection, connection.transaction():
            _set_application_context(connection, actor_id=ACTOR_C, organization_id=ORG_B, workspace_id=WORKSPACE_B)
            assert connection.execute("SELECT count(*) FROM pulseiq.saved_outcomes").fetchone() == (0,)
        with pytest.raises(OutcomeError):
            repository.commit(replace(value, command_sha256="b" * 64), audit, actor=actor)
        with pool.connection() as connection:
            for statement in (
                "UPDATE pulseiq.saved_outcomes SET action_revision=1",
                "DELETE FROM pulseiq.saved_outcomes",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                    _set_application_context(
                        connection, actor_id=ACTOR_C, organization_id=ORG_A, workspace_id=WORKSPACE_A
                    )
                    connection.execute(statement)
        # A missing audit record rolls the entire append back, not just the observation.
        bad = replace(value, observation_id=str(uuid4()), request_id=str(uuid4()), audit_event_id=str(uuid4()))
        with pytest.raises(psycopg.Error):
            repository.commit(
                bad,
                replace(audit, event_id=bad.audit_event_id, target_id=str(uuid4()), request_id=bad.request_id),
                actor=actor,
            )
        assert repository.list(scope, value.case_id) == (value,)
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            assert connection.execute(
                "SELECT count(*) FROM pulseiq.audit_events WHERE event_id=%s", (bad.audit_event_id,)
            ).fetchone() == (0,)
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.sessions SET status='revoked',revision=revision+1,revoked_at=%s WHERE session_id=%s",
                (now, session_id),
            )
        with pytest.raises(OutcomeError):
            repository.commit(value, audit, actor=actor)
