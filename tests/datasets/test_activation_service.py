from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Lock
from uuid import uuid4

import pytest

from pulseiq.datasets.activation_service import (
    ActivateDataset,
    ActivationError,
    ActivationScope,
    ActivationSource,
    DatasetActivationService,
)
from pulseiq.datasets.contracts import AssessmentStatus, CapabilityAssessment, DatasetAssessment, DatasetCapability
from pulseiq.datasets.upload_contracts import DatasetVersionStatus
from pulseiq.datasets.validation import VALIDATION_POLICY_VERSION, ValidationRun, ValidationVerdict
from pulseiq.identity import (
    AuthenticatedActor,
    AuthorizationService,
    InMemoryMembershipRepository,
    InMemorySessionRepository,
    Membership,
    MembershipStatus,
    Role,
    SessionRecord,
    SessionStatus,
)

NOW = datetime(2026, 11, 3, tzinfo=UTC)
SCOPE = ActivationScope(str(uuid4()), str(uuid4()), str(uuid4()))
CAPABILITY = DatasetCapability.TRANSACTION_ANALYTICS


class TransactionFixture:
    """Test-only atomic store; not a durable adapter or database-isolation proof."""

    def __init__(self, source):
        self.source_value = source
        self.pointer = None
        self.decisions = []
        self.audits = []
        self.lock = Lock()
        self.entered = 0
        self.deny = False
        self.fail_audit = False
        self.after_source = lambda: None

    @contextmanager
    def transaction(self, actor, scope):
        with self.lock:
            self.entered += 1
            before = self.pointer, self.decisions[:], self.audits[:]
            try:
                yield self
            except BaseException:
                self.pointer, self.decisions, self.audits = before
                raise

    def authorize(self, permission, *, at):
        if self.deny:
            raise ActivationError("membership_required")

    def find_request(self, request_id):
        return next((item for item in self.decisions if item.request_id == request_id), None)

    def current(self):
        return self.pointer

    def source(self, validation_run_id):
        self.after_source()
        return self.source_value

    def overrides(self, validation_run_id):
        return ()

    def append(self, decision, audit, *, expected_revision):
        assert (self.pointer.revision if self.pointer else 0) == expected_revision
        self.pointer = decision
        self.decisions.append(decision)
        if self.fail_audit:
            raise RuntimeError("audit failure")
        self.audits.append(audit)


def setup(role=Role.DATA_STEWARD):
    actor = AuthenticatedActor(
        str(uuid4()), str(uuid4()), NOW - timedelta(minutes=5), NOW + timedelta(minutes=5), ("mfa", "federated")
    )
    memberships = InMemoryMembershipRepository(
        [
            Membership(
                str(uuid4()), actor.actor_id, SCOPE.organization_id, SCOPE.workspace_id, role, MembershipStatus.ACTIVE
            )
        ]
    )
    sessions = InMemorySessionRepository(
        [
            SessionRecord(
                actor.session_id, actor.actor_id, actor.authenticated_at, actor.expires_at, SessionStatus.ACTIVE
            )
        ]
    )
    authorization = AuthorizationService(memberships, sessions, clock=lambda: NOW)
    source = ActivationSource(
        SCOPE.dataset_id,
        ValidationRun(
            validation_run_id=str(uuid4()),
            organization_id=SCOPE.organization_id,
            workspace_id=SCOPE.workspace_id,
            dataset_version_id=str(uuid4()),
            mapping_version_id=str(uuid4()),
            validation_policy_version=VALIDATION_POLICY_VERSION,
            artifact_sha256="a" * 64,
            schema_fingerprint="b" * 64,
            verdict=ValidationVerdict.PASSED,
            dataset_status=DatasetVersionStatus.READY,
            completed_at=NOW - timedelta(hours=1),
            assessment=DatasetAssessment(
                10,
                3,
                100,
                (),
                (),
                (
                    CapabilityAssessment(DatasetCapability.QUALITY_REVIEW, AssessmentStatus.READY),
                    CapabilityAssessment(CAPABILITY, AssessmentStatus.READY),
                ),
                "quality/1",
            ),
        ),
        DatasetVersionStatus.READY,
    )
    store = TransactionFixture(source)
    store.memberships = memberships
    service = DatasetActivationService(store, authorization, clock=lambda: NOW)
    command = ActivateDataset(
        actor,
        SCOPE,
        source.run.validation_run_id,
        source.run.dataset_version_id,
        source.run.mapping_version_id,
        source.run.artifact_sha256,
        source.run.schema_fingerprint,
        (CAPABILITY,),
        0,
        str(uuid4()),
        "Reviewed the source and selected analysis.",
    )
    return actor, store, service, command


def test_activation_records_exact_lineage_revision_and_atomic_audit():
    actor, store, service, command = setup()
    result = service.activate(command)
    assert not result.replayed
    assert result.decision == store.pointer
    assert result.decision.revision == 1
    assert result.decision.mapping_version_id == command.mapping_version_id
    assert result.decision.command_sha256 == command.command_sha256
    assert result.decision.eligibility.evaluated_at == result.decision.activated_at == NOW
    assert len(store.audits) == len(store.decisions) == 1
    assert store.audits[0].after_hash.startswith("sha256:")
    assert store.audits[0].event_id == result.decision.audit_event_id
    assert service.active(actor, SCOPE, capability=CAPABILITY).source == store.source_value


def test_preview_explains_all_capabilities_without_writing_or_reserving_a_revision():
    actor, store, service, command = setup()
    preview = service.preview(actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=(CAPABILITY,))
    assert preview.expected_revision == 0 and preview.current is None
    assert preview.selection.eligible and preview.source == store.source_value
    options = {item.capabilities[0]: item for item in preview.capability_options}
    assert len(options) == 5
    assert options[CAPABILITY].eligible
    assert not options[DatasetCapability.MODEL_EXPLORATION].eligible
    assert options[DatasetCapability.MODEL_EXPLORATION].rejection_codes == ("capability_not_ready:model_exploration",)
    assert all(item.evaluated_at == preview.selection.evaluated_at for item in options.values())
    assert not store.decisions and not store.audits and store.pointer is None
    # Another valid command can win after the preview. The preview does not
    # reserve that revision or let a stale client overwrite the new selection.
    committed = service.activate(command)
    later_preview = service.preview(
        actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=(DatasetCapability.MODEL_EXPLORATION,)
    )
    assert later_preview.expected_revision == 1 and later_preview.current == committed.decision
    assert not later_preview.selection.eligible
    assert len(store.decisions) == len(store.audits) == 1
    with pytest.raises(ActivationError) as error:
        service.activate(replace(command, request_id=str(uuid4()), expected_revision=preview.expected_revision))
    assert error.value.code == "activation_revision_conflict"


def test_preview_denies_non_stewards_before_repository_access():
    actor, store, service, command = setup(Role.ANALYST)
    with pytest.raises(ActivationError) as error:
        service.preview(actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=(CAPABILITY,))
    assert error.value.code == "permission_required" and store.entered == 0


def test_preview_rechecks_access_and_scope_and_explains_quarantined_sources():
    actor, store, service, command = setup()
    store.source_value = replace(store.source_value, current_status=DatasetVersionStatus.QUARANTINED)
    preview = service.preview(actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=(CAPABILITY,))
    assert not preview.selection.eligible and "dataset_not_ready" in preview.selection.rejection_codes
    assert all(not item.eligible for item in preview.capability_options)
    store.after_source = lambda: setattr(store, "deny", True)
    with pytest.raises(ActivationError):
        service.preview(actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=(CAPABILITY,))
    store.deny = False
    store.after_source = lambda: None
    store.source_value = replace(store.source_value, dataset_id=str(uuid4()))
    with pytest.raises(ActivationError) as error:
        service.preview(actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=(CAPABILITY,))
    assert error.value.code == "activation_source_not_found"
    assert not store.decisions and not store.audits


def test_preview_rejects_invalid_run_and_capability_selections():
    actor, store, service, command = setup()
    with pytest.raises(ValueError):
        service.preview(actor, SCOPE, validation_run_id="invalid", capabilities=(CAPABILITY,))
    assert store.entered == 0
    for capabilities in ((), (CAPABILITY, CAPABILITY), (DatasetCapability.QUALITY_REVIEW,)):
        with pytest.raises(ValueError):
            service.preview(actor, SCOPE, validation_run_id=command.validation_run_id, capabilities=capabilities)
    assert not store.decisions


def test_replay_returns_original_revision_after_later_switch_and_fresh_session():
    _, store, service, command = setup()
    original = service.activate(command)
    later = service.activate(replace(command, request_id=str(uuid4()), expected_revision=1))
    assert later.decision.revision == 2
    # Verified actor equality, not browser session identity, binds the command hash.
    new_actor = replace(command.actor, session_id=str(uuid4()))
    assert replace(command, actor=new_actor).command_sha256 == command.command_sha256
    fresh_authorization = AuthorizationService(
        store.memberships,
        InMemorySessionRepository(
            [
                SessionRecord(
                    new_actor.session_id,
                    new_actor.actor_id,
                    new_actor.authenticated_at,
                    new_actor.expires_at,
                    SessionStatus.ACTIVE,
                )
            ]
        ),
        clock=lambda: NOW,
    )
    fresh_service = DatasetActivationService(store, fresh_authorization, clock=lambda: NOW)
    replay = fresh_service.activate(replace(command, actor=new_actor))
    assert replay.replayed and replay.decision == original.decision
    assert store.pointer == later.decision and len(store.audits) == 2
    with pytest.raises(ActivationError) as error:
        fresh_service.activate(command)
    assert error.value.code == "session_inactive"
    with pytest.raises(ActivationError, match="Dataset activation") as error:
        service.activate(replace(command, reason="Different activation reason."))
    assert error.value.code == "activation_request_conflict"


@pytest.mark.parametrize("role", [role for role in Role if role is not Role.DATA_STEWARD])
def test_only_data_steward_can_activate_and_denial_precedes_repository_access(role):
    _, store, service, command = setup(role)
    with pytest.raises(ActivationError) as error:
        service.activate(command)
    assert error.value.code == "permission_required"
    assert store.entered == 0


def test_transaction_access_loss_denies_new_commands_and_replays():
    _, store, service, command = setup()
    service.activate(command)
    store.deny = True
    with pytest.raises(ActivationError) as error:
        service.activate(command)
    assert error.value.code == "membership_required"
    assert len(store.decisions) == 1


def test_access_loss_during_evidence_loading_prevents_commit():
    _, store, service, command = setup()
    store.after_source = lambda: setattr(store, "deny", True)
    with pytest.raises(ActivationError):
        service.activate(command)
    assert not store.decisions


def test_audit_failure_rolls_back_pointer_and_all_evidence():
    _, store, service, command = setup()
    store.fail_audit = True
    with pytest.raises(RuntimeError, match="audit failure"):
        service.activate(command)
    assert store.pointer is None and not store.decisions and not store.audits
    store.fail_audit = False
    assert service.activate(command).decision.revision == 1


def test_competing_replacements_have_one_winner_and_one_stale_revision():
    _, store, service, command = setup()

    def attempt(command):
        try:
            return service.activate(command)
        except ActivationError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (command, replace(command, request_id=str(uuid4())))))
    assert results.count("activation_revision_conflict") == 1
    assert store.pointer.revision == 1 and len(store.audits) == 1


def test_simultaneous_identical_retries_have_one_commit_and_original_result():
    _, store, service, command = setup()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(service.activate, (command, command)))
    assert sum(item.replayed for item in results) == 1
    assert results[0].decision == results[1].decision
    assert len(store.decisions) == len(store.audits) == 1


def test_changed_actor_or_dataset_cannot_reuse_an_existing_request_key():
    _, store, service, command = setup()
    service.activate(command)
    store.decisions[0] = replace(store.decisions[0], actor_id=str(uuid4()))
    with pytest.raises(ActivationError) as error:
        service.activate(command)
    assert error.value.code == "activation_request_conflict"
    store.decisions[0] = replace(
        store.decisions[0], actor_id=command.actor.actor_id, scope=replace(SCOPE, dataset_id=str(uuid4()))
    )
    with pytest.raises(ActivationError) as error:
        service.activate(command)
    assert error.value.code == "activation_request_conflict"


@pytest.mark.parametrize("field", ["dataset_version_id", "mapping_version_id", "artifact_sha256", "schema_fingerprint"])
def test_forged_command_lineage_never_activates(field):
    _, store, service, command = setup()
    value = "c" * 64 if field in ("artifact_sha256", "schema_fingerprint") else str(uuid4())
    with pytest.raises(ActivationError) as error:
        service.activate(replace(command, **{field: value}))
    assert error.value.code == "activation_lineage_conflict"
    assert not store.decisions


@pytest.mark.parametrize("field", ["organization_id", "workspace_id", "validation_run_id"])
def test_cross_scope_repository_evidence_is_rejected(field):
    _, store, service, command = setup()
    store.source_value = replace(store.source_value, run=replace(store.source_value.run, **{field: str(uuid4())}))
    with pytest.raises(ActivationError) as error:
        service.activate(command)
    assert error.value.code == "activation_source_not_found"


def test_active_read_rechecks_status_lineage_scope_and_selected_capability():
    actor, store, service, command = setup()
    service.activate(command)
    original = store.source_value
    with pytest.raises(ActivationError) as error:
        service.active(actor, SCOPE, capability=DatasetCapability.MODEL_EXPLORATION)
    assert error.value.code == "capability_not_activated"
    store.source_value = replace(original, current_status=DatasetVersionStatus.QUARANTINED)
    with pytest.raises(ActivationError) as error:
        service.active(actor, SCOPE, capability=CAPABILITY)
    assert error.value.code == "active_dataset_ineligible"
    store.source_value = replace(original, run=replace(original.run, artifact_sha256="c" * 64))
    with pytest.raises(ActivationError) as error:
        service.active(actor, SCOPE, capability=CAPABILITY)
    assert error.value.code == "active_lineage_conflict"
    store.source_value = original
    store.pointer = replace(store.pointer, scope=replace(SCOPE, dataset_id=str(uuid4())))
    with pytest.raises(ActivationError) as error:
        service.active(actor, SCOPE, capability=CAPABILITY)
    assert error.value.code == "activation_scope_conflict"


def test_command_input_limits_and_canonical_capability_order():
    _, _, _, command = setup()
    for changes in (
        {"expected_revision": True},
        {"expected_revision": -1},
        {"expected_revision": 2**63},
        {"reason": "short"},
        {"reason": "line one\nline two"},
        {"reason": "x" * 1001},
        {"artifact_sha256": "invalid"},
        {"request_id": "invalid"},
        {"capabilities": ()},
        {"capabilities": (CAPABILITY, CAPABILITY)},
        {"capabilities": (DatasetCapability.QUALITY_REVIEW,)},
    ):
        with pytest.raises(ValueError):
            replace(command, **changes)
    two = replace(command, capabilities=(CAPABILITY, DatasetCapability.CUSTOMER_ANALYTICS))
    assert two.command_sha256 == replace(two, capabilities=two.capabilities[::-1]).command_sha256


def test_no_active_source_is_explicit_and_expiry_during_loading_denies_write():
    actor, store, service, command = setup()
    with pytest.raises(ActivationError) as error:
        service.active(actor, SCOPE, capability=CAPABILITY)
    assert error.value.code == "active_dataset_not_found"
    times = iter((NOW, actor.expires_at))
    service._clock = lambda: next(times)
    with pytest.raises(ActivationError) as error:
        service.activate(command)
    assert error.value.code == "session_inactive"
    assert not store.decisions
