"""Saved snapshots keep exact lineage, unavailable states and observed-month gaps."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pandas as pd
import pytest

from pulseiq.datasets.activation_service import ActivationScope
from pulseiq.datasets.active_analysis import ActiveAnalysisError
from pulseiq.datasets.contracts import DatasetCapability, IssueSeverity
from pulseiq.datasets.mapping import (
    AmountDirection,
    ConfirmedFieldMapping,
    CurrencyMode,
    PeriodSemantics,
    TargetType,
    UnitSemantics,
)
from pulseiq.identity import AuthenticatedActor, Permission
from pulseiq.ingestion import GovernedConcept
from pulseiq.portfolio_metrics import MetricId, MetricStatus
from pulseiq.saved_analysis import SavedAnalysisError, SavedAnalysisService, snapshot_json
from pulseiq.saved_analysis_view import saved_analysis_html

NOW = datetime(2026, 11, 13, 12, tzinfo=UTC)
SCOPE = ActivationScope(*(str(UUID(int=i)) for i in (1, 2, 3)))
ACTIVATION = str(UUID(int=4))
CAPABILITY = DatasetCapability.TRANSACTION_ANALYTICS


def fixture():
    actor = AuthenticatedActor(
        str(UUID(int=8)), str(UUID(int=9)), NOW - timedelta(minutes=1), NOW + timedelta(minutes=10), ("mfa",)
    )
    amount = ConfirmedFieldMapping(
        "Amount",
        "amount",
        GovernedConcept.TRANSACTION_AMOUNT,
        TargetType.DECIMAL,
        False,
        UnitSemantics.MONEY,
        CurrencyMode.FIXED,
        "NGN",
        PeriodSemantics.TRANSACTION,
        AmountDirection.SIGNED,
    )
    eligibility = SimpleNamespace(
        capabilities=(CAPABILITY,),
        warning_issue_ordinals=(1,),
        acknowledged_warning_ordinals=(),
        evaluated_at=NOW,
        policy_version="activation/1",
    )
    decision = SimpleNamespace(
        activation_id=ACTIVATION,
        revision=1,
        eligibility=eligibility,
        activated_at=NOW - timedelta(minutes=2),
    )
    run = SimpleNamespace(
        dataset_version_id=str(UUID(int=5)),
        validation_run_id=str(UUID(int=6)),
        mapping_version_id=str(UUID(int=7)),
        artifact_sha256="a" * 64,
        schema_fingerprint="b" * 64,
        validation_policy_version="validation/1",
        completed_at=NOW - timedelta(minutes=3),
        assessment=SimpleNamespace(
            composite_score=91,
            definition_version="quality/1",
            issues=(
                SimpleNamespace(
                    severity=IssueSeverity.WARN,
                    code="observed_source_warning",
                    message="Original warning.",
                    recovery="Review source.",
                ),
            ),
        ),
    )
    loaded = SimpleNamespace(
        active=SimpleNamespace(decision=decision, source=SimpleNamespace(run=run), eligibility=eligibility),
        mapping=SimpleNamespace(fields=(amount,)),
        dataframe=pd.DataFrame(
            {"date": ["2026-01-01", "2026-03-01"], "transaction_amount": ["10", "30"], "customer_id": ["0001", "0002"]}
        ),
    )

    class Sources:
        loads = 0
        confirmations = 0
        permission = None
        fail_confirmation = False

        def load(self, current_actor, scope, **kwargs):
            assert current_actor == actor and scope == SCOPE
            self.loads += 1
            self.permission = kwargs["permission"]
            return loaded

        def confirm(self, current_actor, scope, active, **kwargs):
            self.confirmations += 1
            if self.fail_confirmation:
                raise ActiveAnalysisError("analysis_activation_changed")

    sources = Sources()
    service = SavedAnalysisService(sources, clock=lambda: NOW)
    return SimpleNamespace(**locals())


def test_snapshot_aggregates_one_source_preserves_gaps_and_hides_unactivated_metrics():
    f = fixture()
    snapshot = f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY)
    assert f.sources.loads == f.sources.confirmations == 1
    assert snapshot.lineage.activation_id == ACTIVATION and snapshot.lineage.artifact_sha256 == "a" * 64
    assert [(point.month, point.transaction_value, point.records) for point in snapshot.monthly] == [
        ("2026-01", 10, 1),
        ("2026-02", None, None),
        ("2026-03", 30, 1),
    ]
    metrics = {item.metric_id: item for item in snapshot.metrics}
    assert metrics[MetricId.TRANSACTION_VALUE].value == 40
    assert metrics[MetricId.UNIQUE_CUSTOMERS].status is MetricStatus.UNAVAILABLE
    assert metrics[MetricId.DATA_QUALITY_SCORE].value == 91
    assert snapshot.warnings[0].message == "Original warning."
    serialized = snapshot_json(snapshot)
    assert '"0001"' not in serialized and '"dataframe":' not in serialized
    assert snapshot.snapshot_sha256 == snapshot.snapshot_sha256


@pytest.mark.parametrize("currencies", [["NGN", None], ["NGN", "USD"], ["NGN", "bad"]])
def test_partial_or_conflicting_currency_cannot_feed_totals_or_charts(currencies):
    f = fixture()
    f.loaded.mapping.fields = (replace(f.amount, currency_mode=CurrencyMode.COLUMN, currency_code=None),)
    f.loaded.dataframe["currency"] = currencies
    result = f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY)
    value = next(item for item in result.metrics if item.metric_id is MetricId.TRANSACTION_VALUE)
    assert value.status is MetricStatus.UNAVAILABLE
    assert result.monthly == () and result.trend_unavailable_reason


def test_fixed_currency_conflict_is_unavailable():
    f = fixture()
    f.loaded.dataframe["currency"] = ["NGN", "USD"]
    assert f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY).trend_unavailable_reason


def test_source_recheck_or_changed_expected_pointer_never_returns_another_source():
    f = fixture()
    with pytest.raises(SavedAnalysisError, match="Saved portfolio"):
        f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY, expected_activation=ACTIVATION, expected_revision=2)
    assert f.sources.confirmations == 0
    f.sources.fail_confirmation = True
    with pytest.raises(ActiveAnalysisError):
        f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY)


@pytest.mark.parametrize(
    "selection",
    [
        {"expected_activation": ACTIVATION},
        {"expected_revision": 1},
        {"expected_activation": ACTIVATION, "expected_revision": True},
    ],
)
def test_malformed_expected_selection_is_rejected_before_read(selection):
    f = fixture()
    with pytest.raises(ValueError):
        f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY, **selection)
    assert f.sources.loads == 0


def test_report_one_load_uses_report_permission_and_standalone_escaped_tables():
    f = fixture()
    result = f.service.snapshot(
        f.actor,
        SCOPE,
        capability=CAPABILITY,
        permission=Permission.REPORT_GENERATE,
        expected_activation=ACTIVATION,
        expected_revision=1,
    )
    result = replace(result, monetary_semantics="<script>unsafe</script>")
    html = saved_analysis_html(result, api_base="/analysis", nonce="testnonce", report=True)
    assert "&lt;script&gt;unsafe&lt;/script&gt;" in html
    assert "<script" not in html and "Exact monthly observations" in html
    assert '<svg viewBox="0 0 800 300"' in html and "<polyline" not in html
    assert f.sources.loads == 1 and f.sources.permission is Permission.REPORT_GENERATE
    assert result.snapshot_sha256 in html


def test_unavailable_missing_amount_mapping_and_unsupported_capability():
    f = fixture()
    f.loaded.mapping.fields = ()
    assert f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY).trend_unavailable_reason
    with pytest.raises(SavedAnalysisError):
        f.service.snapshot(f.actor, SCOPE, capability=DatasetCapability.MODEL_EXPLORATION)


def test_empty_or_excessively_wide_time_range_has_explicit_unavailable_trend():
    f = fixture()
    f.loaded.dataframe["date"] = ["bad", "also bad"]
    result = f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY)
    assert result.monthly == () and result.trend_unavailable_reason
    f.loaded.dataframe["date"] = ["2000-01-01", "2026-01-01"]
    result = f.service.snapshot(f.actor, SCOPE, capability=CAPABILITY)
    assert result.monthly == () and "bounded monthly" in result.trend_unavailable_reason
