"""Saved outcomes require trusted versioned sources, exact identity and current access."""

from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pandas as pd
import pytest

from pulseiq.audit import AuditEvent
from pulseiq.cases import CaseAction
from pulseiq.identity import AuthenticatedActor, Role, SessionStatus
from pulseiq.saved_outcomes import (
    OutcomeError,
    OutcomeSource,
    RecordSavedOutcome,
    SavedOutcome,
    SavedOutcomeService,
)
from test_saved_cases import NOW, RUN, SCOPE, Harness

FOLLOW_UP = str(UUID(int=90))


class Store:
    def __init__(self) -> None:
        self.items: list[SavedOutcome] = []
        self.audit: list[AuditEvent] = []

    def replay(self, scope: object, request_id: str, actor_id: str, digest: str) -> SavedOutcome | None:
        for item in self.items:
            if item.scope == scope and item.request_id == request_id:
                if item.actor_id != actor_id or item.command_sha256 != digest:
                    raise OutcomeError("outcome_request_conflict")
                return item
        return None

    def list(self, scope: object, case_id: str) -> tuple[SavedOutcome, ...]:
        return tuple(item for item in self.items if item.scope == scope and item.case_id == case_id)

    def commit(self, value: SavedOutcome, audit: AuditEvent, *, actor: AuthenticatedActor) -> SavedOutcome:
        self.items.append(value)
        self.audit.append(audit)
        return value


class Sources:
    def __init__(self) -> None:
        self.baseline = OutcomeSource(
            SCOPE,
            RUN,
            str(UUID(int=4)),
            str(UUID(int=5)),
            "a" * 64,
            NOW - timedelta(minutes=1),
            pd.DataFrame({"transaction_id": ["T-1"], "defaulted": [1]}),
        )
        self.follow_up = replace(
            self.baseline,
            validation_run_id=FOLLOW_UP,
            dataset_version_id=str(UUID(int=91)),
            frame=pd.DataFrame({"transaction_id": ["T-1"], "defaulted": [0]}),
        )
        self.reads = 0

    def read(self, actor: AuthenticatedActor, scope: object, validation_run_id: str) -> OutcomeSource:
        self.reads += 1
        return self.baseline if validation_run_id == RUN else self.follow_up


def setup() -> tuple[Harness, Store, Sources, SavedOutcomeService, RecordSavedOutcome]:
    harness, store, sources = Harness(), Store(), Sources()
    case = harness.change(harness.create(), CaseAction.START, Role.ANALYST)
    service = SavedOutcomeService(store, harness.service, sources, harness.auth, clock=lambda: NOW)
    command = RecordSavedOutcome(
        harness.actors[Role.ANALYST],
        SCOPE,
        case.case_id,
        2,
        FOLLOW_UP,
        "T-1",
        NOW.date(),
        0,
        "Same canonical defaulted definition.",
        "Observed the matched follow-up record.",
        True,
        str(uuid4()),
    )
    return harness, store, sources, service, command


def test_saved_outcome_anchors_exact_action_sources_and_audit_without_mutating_case() -> None:
    harness, store, _, service, command = setup()
    original = harness.store.cases[command.case_id]
    value = service.record(command)
    assert value.baseline_value == 1 and value.follow_up_value == 0
    assert value.action_revision == 2 and value.baseline_run_id == RUN
    assert "T-1" not in value.evidence_json
    assert '"causal_claim":false' in value.evidence_json
    assert harness.store.cases[command.case_id] == original
    assert store.audit[0].target_id == value.observation_id
    assert service.list(harness.actors[Role.AUDITOR], SCOPE, command.case_id) == (value,)


def test_outcome_retry_same_actor_returns_original_without_reread() -> None:
    _, store, sources, service, command = setup()
    first = service.record(command)
    assert service.record(command) == first
    assert len(store.audit) == 1 and sources.reads == 2
    with pytest.raises(OutcomeError, match="Saved outcome") as error:
        service.record(replace(command, reason="A materially different follow-up reason."))
    assert error.value.code == "outcome_request_conflict"


@pytest.mark.parametrize(
    "changes",
    [
        {"comparability_confirmed": False},
        {"minimum_follow_up_days": True},
        {"minimum_follow_up_days": 3651},
        {"observed_on": NOW.date() + timedelta(days=1)},
        {"minimum_follow_up_days": 1},
        {"action_revision": 1},
        {"transaction_id": ""},
        {"reason": "contact user@example.com for their details"},
    ],
)
def test_outcome_rejects_invalid_attestation_window_action_and_sensitive_notes(changes: dict[str, object]) -> None:
    _, store, _, service, command = setup()
    with pytest.raises(OutcomeError):
        service.record(replace(command, **changes))  # type: ignore[arg-type]
    assert not store.items and not store.audit


@pytest.mark.parametrize(
    "frame",
    [
        pd.DataFrame({"transaction_id": ["T-1", "T-1"], "defaulted": [1, 0]}),
        pd.DataFrame({"transaction_id": ["other"], "defaulted": [0]}),
        pd.DataFrame({"transaction_id": ["T-1"], "defaulted": [None]}),
        pd.DataFrame({"transaction_id": ["T-1"], "defaulted": ["0"]}),
        pd.DataFrame({"transaction_id": ["T-1"], "defaulted": [2]}),
        pd.DataFrame({"transaction_id": ["T-1"]}),
    ],
)
def test_outcome_never_imputes_or_arbitrarily_matches_rows(frame: pd.DataFrame) -> None:
    _, store, sources, service, command = setup()
    sources.follow_up = replace(sources.follow_up, frame=frame)
    with pytest.raises(OutcomeError):
        service.record(command)
    assert not store.items


def test_baseline_metadata_cannot_drift_from_case_original_evidence() -> None:
    _, _, sources, service, command = setup()
    sources.baseline = replace(sources.baseline, artifact_sha256="f" * 64)
    with pytest.raises(OutcomeError) as error:
        service.record(command)
    assert error.value.code == "outcome_source_mismatch"


def test_outcome_author_must_participate_before_observing_preserving_independent_review() -> None:
    harness, _, sources, service, command = setup()
    with pytest.raises(OutcomeError) as error:
        service.record(replace(command, actor=harness.actors[Role.RISK_REVIEWER]))
    assert error.value.code == "outcome_participation_required" and sources.reads == 0


def test_outcome_trusted_reader_scope_mismatch_is_rejected() -> None:
    _, _, sources, service, command = setup()
    sources.follow_up = replace(sources.follow_up, validation_run_id=RUN)
    with pytest.raises(OutcomeError) as error:
        service.record(command)
    assert error.value.code == "outcome_source_mismatch"


@pytest.mark.parametrize("role", [Role.ADMIN, Role.READ_ONLY, Role.AUDITOR, Role.APPROVER, Role.DATA_STEWARD])
def test_outcome_write_requires_both_current_case_action_and_analytical_access(role: Role) -> None:
    harness, _, sources, service, command = setup()
    with pytest.raises(OutcomeError) as error:
        service.record(replace(command, actor=harness.actors[role]))
    assert error.value.code == "outcome_access_denied" and sources.reads == 0


def test_revocation_prevents_replay_even_when_original_write_succeeded() -> None:
    harness, store, _, service, command = setup()
    service.record(command)
    session = harness.sessions.find_active_session(
        session_id=command.actor.session_id, actor_id=command.actor.actor_id, active_at=NOW
    )
    assert session is not None
    harness.sessions.save_session_revocation(
        replace(session, status=SessionStatus.REVOKED, revision=2, revoked_at=NOW),
        replace(store.audit[0], target_id=command.actor.session_id),
        expected_revision=1,
    )
    with pytest.raises(OutcomeError):
        service.record(command)
