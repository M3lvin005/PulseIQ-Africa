from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pulseiq.datasets.activation_service import ActivationError, ActivationScope, ActivationSource
from pulseiq.datasets.active_analysis import ActiveAnalysisError, ActiveAnalysisService, ValidatedAnalysisReader
from pulseiq.datasets.contracts import AssessmentStatus, CapabilityAssessment, DatasetAssessment, DatasetCapability
from pulseiq.datasets.mapping import ConfirmedFieldMapping, SchemaMappingVersion, TargetType, UnitSemantics
from pulseiq.datasets.upload_contracts import DatasetVersionStatus
from pulseiq.datasets.validation import VALIDATION_POLICY_VERSION, ValidationContext, ValidationRun, ValidationVerdict
from pulseiq.identity import (
    AuthenticatedActor,
    AuthorizationService,
    InMemoryMembershipRepository,
    InMemorySessionRepository,
    Membership,
    MembershipStatus,
    Permission,
    Role,
    SessionRecord,
    SessionStatus,
)
from pulseiq.ingestion import GovernedConcept, normalize_csv_to_parquet

NOW = datetime.now(UTC)
CAPABILITY = DatasetCapability.REPAYMENT_ANALYTICS


def fixture(role=Role.ANALYST):
    scope = ActivationScope(str(uuid4()), str(uuid4()), str(uuid4()))
    actor = AuthenticatedActor(
        str(uuid4()), str(uuid4()), NOW - timedelta(minutes=2), NOW + timedelta(hours=1), ("mfa",)
    )
    memberships = InMemoryMembershipRepository(
        [
            Membership(
                str(uuid4()), actor.actor_id, scope.organization_id, scope.workspace_id, role, MembershipStatus.ACTIVE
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
    artifact = normalize_csv_to_parquet(b"Transaction ID,Defaulted,Region\n0001,true,West\n0002,false,East\n")
    version, mapping_id, run_id = (str(uuid4()) for _ in range(3))
    mapping = SchemaMappingVersion(
        mapping_id,
        version,
        scope.dataset_id,
        scope.organization_id,
        scope.workspace_id,
        artifact.schema_fingerprint,
        (
            ConfirmedFieldMapping.identifier(
                source_column="Transaction ID",
                normalized_column="transaction_id",
                concept=GovernedConcept.TRANSACTION_ID,
            ),
            ConfirmedFieldMapping(
                "Defaulted", "defaulted", GovernedConcept.DEFAULTED, TargetType.BOOLEAN, False, UnitSemantics.OUTCOME
            ),
        ),
        actor.actor_id,
        NOW - timedelta(hours=1),
        "Confirmed source semantics for exact reads.",
    )
    run = ValidationRun(
        run_id,
        scope.organization_id,
        scope.workspace_id,
        version,
        mapping_id,
        VALIDATION_POLICY_VERSION,
        artifact.parquet_sha256,
        artifact.schema_fingerprint,
        ValidationVerdict.PASSED,
        DatasetVersionStatus.READY,
        DatasetAssessment(
            2,
            2,
            100,
            (),
            (),
            (
                CapabilityAssessment(DatasetCapability.QUALITY_REVIEW, AssessmentStatus.READY),
                CapabilityAssessment(CAPABILITY, AssessmentStatus.READY),
            ),
            "quality/1",
        ),
        NOW - timedelta(minutes=1),
    )
    context = ValidationContext(
        version,
        scope.organization_id,
        scope.workspace_id,
        3,
        DatasetVersionStatus.READY,
        "normalized/test/data.parquet",
        artifact.parquet_sha256,
        artifact.schema_fingerprint,
        artifact.rows,
        artifact.columns,
        mapping,
        run_id,
    )

    class Contexts:
        value = context
        calls = 0

        def get_context(self, current_actor, current_scope, **identifiers):
            assert current_actor == actor and current_scope == scope
            assert identifiers == {"dataset_version_id": version, "mapping_version_id": mapping_id}
            self.calls += 1
            return self.value

    class Storage:
        payload = artifact.payload
        reads = 0

        def after_read(self):
            pass

        def read_normalized(self, **kwargs):
            assert kwargs == {"object_key": context.artifact_object_key, "expected_sha256": context.artifact_sha256}
            self.reads += 1
            self.after_read()
            return self.payload

    contexts, storage = Contexts(), Storage()
    reader = ValidatedAnalysisReader(contexts, storage, authorization, clock=lambda: NOW)
    return SimpleNamespace(**locals())


def test_exact_mapping_excludes_unmapped_columns_and_preserves_identifier_zeros():
    f = fixture()
    result = f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
    assert result.run == f.run and result.mapping == f.mapping
    assert result.dataframe.to_dict("list") == {"transaction_id": ["0001", "0002"], "defaulted": [1, 0]}
    result.dataframe.loc[0, "transaction_id"] = "changed"
    assert f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY).dataframe.iloc[0, 0] == "0001"


@pytest.mark.parametrize("role", [Role.DATA_STEWARD, Role.ADMIN, Role.AUDITOR, Role.READ_ONLY])
def test_dataset_view_alone_does_not_authorize_analysis(role):
    f = fixture(role)
    with pytest.raises(ActiveAnalysisError):
        f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
    assert f.storage.reads == 0


@pytest.mark.parametrize(
    "change",
    [
        {"existing_validation_run_id": str(uuid4())},
        {"artifact_sha256": "a" * 64},
        {"status": DatasetVersionStatus.FAILED},
        {"artifact_row_count": 100_001},
    ],
)
def test_stale_failed_or_unbounded_context_cannot_read(change):
    f = fixture()
    f.contexts.value = replace(f.context, **change)
    with pytest.raises(ActiveAnalysisError):
        f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
    assert f.storage.reads == 0


def test_cross_tenant_run_and_unready_capability_rejected_before_storage():
    f = fixture()
    for run, capability in [
        (replace(f.run, organization_id=str(uuid4())), CAPABILITY),
        (f.run, DatasetCapability.MODEL_EXPLORATION),
    ]:
        with pytest.raises(ActiveAnalysisError):
            f.reader.read(f.actor, f.scope, run, capability=capability)
    assert f.storage.reads == 0


def test_forged_bytes_rejected_even_if_storage_claims_verified():
    f = fixture()
    f.storage.payload = b"forged-data"
    with pytest.raises(ActiveAnalysisError, match="selected saved dataset") as error:
        f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
    assert error.value.code == "analysis_checksum_mismatch"
    assert "forged" not in str(error.value)


@pytest.mark.parametrize(
    "source",
    [
        b"Transaction ID,Defaulted,Region\ncontact@example.com,true,West\n0002,false,East\n",
        b"Email,Defaulted,Region\nopaque-identifier,true,West\nother-identifier,false,East\n",
    ],
)
def test_confirming_a_mapping_does_not_bypass_privacy_restrictions(source):
    f = fixture()
    artifact = normalize_csv_to_parquet(source)
    first = f.mapping.fields[0]
    if source.startswith(b"Email,"):
        first = replace(first, source_column="Email", normalized_column="email")
    mapping = replace(f.mapping, fields=(first, f.mapping.fields[1]), schema_fingerprint=artifact.schema_fingerprint)
    context = replace(
        f.context,
        mapping=mapping,
        artifact_sha256=artifact.parquet_sha256,
        schema_fingerprint=artifact.schema_fingerprint,
    )
    f.contexts.value = context
    f.storage.payload = artifact.payload

    # Bind the exact new artifact rather than relying on the old checksum fixture.
    class Storage:
        def read_normalized(self, **kwargs):
            assert kwargs["expected_sha256"] == artifact.parquet_sha256
            return artifact.payload

    reader = ValidatedAnalysisReader(f.contexts, Storage(), f.authorization, clock=lambda: NOW)
    run = replace(f.run, artifact_sha256=artifact.parquet_sha256, schema_fingerprint=artifact.schema_fingerprint)
    with pytest.raises(ActiveAnalysisError) as error:
        reader.read(f.actor, f.scope, run, capability=CAPABILITY)
    assert error.value.code == "analysis_privacy_restricted"
    assert "example.com" not in str(error.value)


def test_context_changed_during_io_rejected():
    f = fixture()
    f.storage.after_read = lambda: setattr(f.contexts, "value", replace(f.context, status=DatasetVersionStatus.FAILED))
    with pytest.raises(ActiveAnalysisError) as error:
        f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
    assert error.value.code == "analysis_lineage_changed"


def test_current_authorization_rechecked_after_io():
    f = fixture()
    original = f.authorization.authorize
    calls = []

    def authorize(request):
        calls.append(request)
        if len(calls) > 1:
            return SimpleNamespace(allowed=False, reason_code="membership_revoked")
        return original(request)

    f.authorization.authorize = authorize
    with pytest.raises(ActiveAnalysisError) as error:
        f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
    assert error.value.code == "membership_revoked" and f.storage.reads == 1


def test_operation_permission_cannot_be_replaced_with_dataset_view():
    f = fixture()
    with pytest.raises(ActiveAnalysisError):
        f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY, permission=Permission.DATASET_VIEW)
    assert f.storage.reads == 0


def test_active_reader_never_falls_back_when_source_not_active():
    f = fixture()

    class Activation:
        def active(self, *args, **kwargs):
            raise ActivationError("active_dataset_not_found")

    service = ActiveAnalysisService(Activation(), f.contexts, f.storage, f.authorization)
    with pytest.raises(ActivationError):
        service.load(f.actor, f.scope, capability=CAPABILITY)
    assert f.storage.reads == 0


def test_historical_ready_and_current_active_sources_read_with_same_lineage():
    f = fixture()
    for status in (DatasetVersionStatus.READY, DatasetVersionStatus.ACTIVE):
        f.contexts.value = replace(f.context, status=status)
        result = f.reader.read(f.actor, f.scope, f.run, capability=CAPABILITY)
        assert result.run.validation_run_id == f.run.validation_run_id
        assert result.dataframe["defaulted"].tolist() == [1, 0]


def test_active_reader_returns_selected_mapping_and_source_without_fallback():
    f = fixture()
    active = SimpleNamespace(
        decision=SimpleNamespace(activation_id=str(uuid4())),
        source=ActivationSource(f.scope.dataset_id, f.run, DatasetVersionStatus.ACTIVE),
    )

    class Activation:
        def active(self, *args, **kwargs):
            return active

    result = ActiveAnalysisService(Activation(), f.contexts, f.storage, f.authorization).load(
        f.actor, f.scope, capability=CAPABILITY
    )
    assert result.active == active and result.mapping == f.mapping
    assert result.dataframe["transaction_id"].tolist() == ["0001", "0002"]


def test_active_pointer_changed_during_io_is_not_silently_substituted():
    f = fixture()
    decision = SimpleNamespace(activation_id=str(uuid4()))
    active = SimpleNamespace(
        decision=decision, source=ActivationSource(f.scope.dataset_id, f.run, DatasetVersionStatus.ACTIVE)
    )

    class Activation:
        calls = 0

        def active(self, *args, **kwargs):
            self.calls += 1
            return active if self.calls == 1 else SimpleNamespace(decision=None)

    service = ActiveAnalysisService(Activation(), f.contexts, f.storage, f.authorization)
    with pytest.raises(ActiveAnalysisError) as error:
        service.load(f.actor, f.scope, capability=CAPABILITY)
    assert error.value.code == "analysis_activation_changed"
