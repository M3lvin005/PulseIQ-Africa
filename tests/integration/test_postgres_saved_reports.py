"""Report persistence invariants; aggregates themselves use service unit tests."""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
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
from test_postgres_identity_rls import migrated_database as migrated_database
from test_postgres_identity_rls import (
    test_postgres_validation_persists_evidence_settles_and_replays_safely as seed_validated_sources,
)

from pulseiq.audit import AuditEvent
from pulseiq.datasets.activation_service import ActivationScope
from pulseiq.http_security import create_csp_nonce
from pulseiq.identity import AuthenticatedActor
from pulseiq.postgres import DatabaseScope
from pulseiq.saved_analysis import AnalysisLineage, SavedPortfolioSnapshot, snapshot_json
from pulseiq.saved_analysis_view import saved_analysis_html
from pulseiq.saved_reports import SavedReport, SavedReportError, report_artifact_digest, report_command_digest
from pulseiq.saved_reports_postgres import PostgresSavedReportRepository


def test_saved_report_atomic_history_replay_reader_roles_and_immutability(migrated_database: str) -> None:
    seed_validated_sources(migrated_database)
    now = datetime.now(UTC) + timedelta(seconds=30)
    session_id = str(uuid4())
    with psycopg.connect(migrated_database, autocommit=True, row_factory=dict_row) as connection:
        row = connection.execute(
            """SELECT a.*,r.completed_at FROM pulseiq.dataset_active_pointers p
            JOIN pulseiq.dataset_activations a USING(activation_id)
            JOIN pulseiq.validation_runs r USING(validation_run_id)
            JOIN pulseiq.dataset_versions v ON v.dataset_version_id=a.dataset_version_id
            WHERE a.organization_id=%s AND a.workspace_id=%s AND v.status IN ('ready','active') LIMIT 1""",
            (ORG_A, WORKSPACE_A),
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
    scope = ActivationScope(ORG_A, WORKSPACE_A, str(row["dataset_id"]))
    actor = AuthenticatedActor(ACTOR_C, session_id, now - timedelta(minutes=1), now + timedelta(hours=1), ("mfa",))
    # This synthetic aggregate isolates database lineage/audit rules. The
    # service tests separately establish real one-read calculation semantics.
    lineage = AnalysisLineage(
        organization_id=ORG_A,
        workspace_id=WORKSPACE_A,
        dataset_id=scope.dataset_id,
        activation_id=str(row["activation_id"]),
        activation_revision=row["revision"],
        validation_run_id=str(row["validation_run_id"]),
        dataset_version_id=str(row["dataset_version_id"]),
        mapping_version_id=str(row["mapping_version_id"]),
        artifact_sha256=bytes(row["artifact_sha256"]).hex(),
        schema_fingerprint=bytes(row["schema_fingerprint"]).hex(),
        validation_policy_version=row["validation_policy_version"],
        quality_definition_version=row["definition_version"],
        activation_policy_version=row["activation_policy_version"],
        activated_capabilities=tuple(row["capabilities"]),
        activated_at=row["activated_at"],
        validated_at=row["completed_at"],
        eligibility_evaluated_at=now,
        mapped_frame_reference="sha256:" + "d" * 64,
    )
    snapshot = SavedPortfolioSnapshot(
        "saved-portfolio-analysis/1",
        now,
        row["capabilities"][0],
        lineage,
        (),
        (),
        None,
        "Persistence invariant fixture; aggregates are not calculated here.",
        (),
        "No aggregate data in this fixture.",
        0,
        "comparison/1",
        ("Synthetic persistence fixture.",),
    )
    nonce = create_csp_nonce()
    serialized = snapshot_json(snapshot)
    document = saved_analysis_html(snapshot, api_base="", nonce=nonce, report=True)
    value = SavedReport(
        str(uuid4()),
        scope,
        lineage.activation_id,
        lineage.activation_revision,
        ACTOR_C,
        now,
        str(uuid4()),
        report_command_digest(
            ACTOR_C, scope, snapshot.selected_capability, lineage.activation_id, lineage.activation_revision
        ),
        str(uuid4()),
        serialized,
        hashlib.sha256(serialized.encode()).hexdigest(),
        document,
        hashlib.sha256(document.encode()).hexdigest(),
        nonce,
    )
    audit = AuditEvent(
        value.audit_event_id,
        now,
        ORG_A,
        WORKSPACE_A,
        ACTOR_C,
        "report.saved",
        "saved_report",
        value.report_id,
        value.request_id,
        "Retained exact aggregate test evidence.",
        "sha256:" + "0" * 64,
        "sha256:" + report_artifact_digest(value),
    )
    with ConnectionPool(migrated_database, min_size=1, max_size=2, configure=_configure_application_role) as pool:
        repository = PostgresSavedReportRepository(pool, DatabaseScope(ACTOR_C, ORG_A, WORKSPACE_A))
        assert repository.commit(value, audit, actor=actor) == value
        assert repository.commit(value, audit, actor=actor) == value
        assert repository.get(scope, value.report_id) == value
        assert repository.list(scope, after=None, limit=25) == (value,)
        assert repository.list(scope, after=value.report_id, limit=25) == ()
        assert repository.list_workspace(scope, after=None, limit=25) == (value,)
        with pytest.raises(SavedReportError):
            repository.commit(replace(value, command_sha256="b" * 64), audit, actor=actor)
        with pool.connection() as connection, connection.transaction():
            _set_application_context(connection, actor_id=ACTOR_C, organization_id=ORG_B, workspace_id=WORKSPACE_B)
            assert connection.execute("SELECT count(*) FROM pulseiq.saved_reports").fetchone() == (0,)
        with pool.connection() as connection:
            for statement in (
                "UPDATE pulseiq.saved_reports SET activation_revision=1",
                "DELETE FROM pulseiq.saved_reports",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                    _set_application_context(
                        connection, actor_id=ACTOR_C, organization_id=ORG_A, workspace_id=WORKSPACE_A
                    )
                    connection.execute(statement)
        bad = replace(value, report_id=str(uuid4()), request_id=str(uuid4()), audit_event_id=str(uuid4()))
        with pytest.raises(psycopg.Error):
            repository.commit(
                bad,
                replace(audit, event_id=bad.audit_event_id, target_id=str(uuid4()), request_id=bad.request_id),
                actor=actor,
            )
        assert repository.list(scope, after=None, limit=25) == (value,)
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute("UPDATE pulseiq.memberships SET role='auditor' WHERE actor_id=%s", (ACTOR_C,))
        # Report readers do not receive dataset access just to download an
        # already retained aggregate artifact.
        assert repository.get(scope, value.report_id) == value
        assert repository.list_workspace(scope, after=None, limit=25) == (value,)
        with pytest.raises(SavedReportError):
            repository.commit(bad, audit, actor=actor)
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "UPDATE pulseiq.memberships SET status='revoked',revoked_at=clock_timestamp() WHERE actor_id=%s",
                (ACTOR_C,),
            )
        assert repository.get(scope, value.report_id) is None
