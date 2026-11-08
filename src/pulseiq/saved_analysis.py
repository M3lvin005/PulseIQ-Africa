"""Aggregate-only saved analysis bound to one exact active source decision."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, cast
from uuid import UUID

import pandas as pd

from .datasets.activation_service import ActivationScope
from .datasets.active_analysis import ActiveAnalysis, ActiveAnalysisService
from .datasets.contracts import DatasetCapability, IssueSeverity
from .datasets.mapping import CurrencyMode, PeriodSemantics
from .identity import AuthenticatedActor, Permission
from .ingestion import GovernedConcept
from .portfolio_metrics import MetricId, MetricQualityStatus, MetricStatus, MetricValue, calculate_portfolio_metrics
from .portfolio_metrics.comparison import COMPARISON_VERSION, prepare_comparison

SAVED_ANALYSIS_VERSION = "saved-portfolio-analysis/1"
SUPPORTED_CAPABILITIES = (
    DatasetCapability.TRANSACTION_ANALYTICS,
    DatasetCapability.CUSTOMER_ANALYTICS,
    DatasetCapability.REPAYMENT_ANALYTICS,
)


class SavedAnalysisError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__("Saved portfolio analysis could not be prepared.")


@dataclass(frozen=True, slots=True)
class AnalysisLineage:
    organization_id: str
    workspace_id: str
    dataset_id: str
    activation_id: str
    activation_revision: int
    validation_run_id: str
    dataset_version_id: str
    mapping_version_id: str
    artifact_sha256: str
    schema_fingerprint: str
    validation_policy_version: str
    quality_definition_version: str
    activation_policy_version: str
    activated_capabilities: tuple[str, ...]
    activated_at: datetime
    validated_at: datetime
    eligibility_evaluated_at: datetime
    mapped_frame_reference: str


@dataclass(frozen=True, slots=True)
class AnalysisWarning:
    issue_ordinal: int
    rule_id: str
    message: str
    recovery: str
    acknowledged_at_evaluation: bool


@dataclass(frozen=True, slots=True)
class MonthlyObservation:
    month: str
    transaction_value: float | None
    records: int | None


@dataclass(frozen=True, slots=True)
class SavedPortfolioSnapshot:
    analysis_version: str
    generated_at: datetime
    selected_capability: str
    lineage: AnalysisLineage
    metrics: tuple[MetricValue, ...]
    warnings: tuple[AnalysisWarning, ...]
    monetary_currency: str | None
    monetary_semantics: str
    monthly: tuple[MonthlyObservation, ...]
    trend_unavailable_reason: str | None
    trend_excluded_records: int
    comparison_version: str
    disclosures: tuple[str, ...]

    @property
    def snapshot_sha256(self) -> str:
        return hashlib.sha256(snapshot_json(self).encode("utf-8")).hexdigest()


def snapshot_json(snapshot: SavedPortfolioSnapshot) -> str:
    """Stable representation excludes the digest itself and never includes source rows."""

    def encode(value: Any) -> str:
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat()
        if isinstance(value, date):
            return value.isoformat()
        raise TypeError("Unsupported saved analysis value.")

    return json.dumps(asdict(snapshot), default=encode, allow_nan=False, sort_keys=True, separators=(",", ":"))


class SavedAnalysisService:
    def __init__(self, sources: ActiveAnalysisService, *, clock: Callable[[], datetime]) -> None:
        self._sources, self._clock = sources, clock

    def snapshot(
        self,
        actor: AuthenticatedActor,
        scope: ActivationScope,
        *,
        capability: DatasetCapability,
        permission: Permission = Permission.PORTFOLIO_ANALYZE,
        expected_activation: str | None = None,
        expected_revision: int | None = None,
    ) -> SavedPortfolioSnapshot:
        if capability not in SUPPORTED_CAPABILITIES:
            raise SavedAnalysisError("analysis_capability_unsupported")
        if (expected_activation is None) != (expected_revision is None):
            raise ValueError("Select both an expected activation and revision.")
        if expected_activation is not None and (
            str(UUID(expected_activation)) != expected_activation
            or type(expected_revision) is not int
            or expected_revision is None
            or not 1 <= expected_revision < 2**63
        ):
            raise ValueError("Invalid expected activation selection.")
        loaded = self._sources.load(actor, scope, capability=capability, permission=permission)
        active, frame = loaded.active, loaded.dataframe
        decision, run = active.decision, active.source.run
        if expected_activation is not None and (
            decision.activation_id != expected_activation or decision.revision != expected_revision
        ):
            raise SavedAnalysisError("analysis_activation_changed")
        generated = self._clock()
        if generated.tzinfo is None or generated.utcoffset() is None:
            raise ValueError("Analysis clock must be timezone-aware.")
        currency, monetary_reason, monetary_semantics = _monetary_context(loaded)
        # The calculator only receives an empty currency column if a confirmed
        # currency interpretation is unavailable. It cannot infer one from a
        # partial set of rows and accidentally turn an incomplete source into a total.
        calculation_frame = frame.copy(deep=True)
        if monetary_reason and "currency" in calculation_frame:
            calculation_frame["currency"] = pd.Series(pd.NA, index=frame.index, dtype="string")
        calculated = calculate_portfolio_metrics(calculation_frame, currency=currency, generated_at=generated)
        reference = (
            f"dataset:{scope.dataset_id}/version:{run.dataset_version_id}/run:{run.validation_run_id}"
            f"/activation:{decision.activation_id}@{decision.revision}"
        )
        required = {
            MetricId.TRANSACTION_VALUE: DatasetCapability.TRANSACTION_ANALYTICS,
            MetricId.AVERAGE_TRANSACTION_VALUE: DatasetCapability.TRANSACTION_ANALYTICS,
            MetricId.UNIQUE_CUSTOMERS: DatasetCapability.CUSTOMER_ANALYTICS,
            MetricId.NON_DEFAULT_OUTCOME_SHARE: DatasetCapability.REPAYMENT_ANALYTICS,
            MetricId.SUSPICIOUS_RECORDS: DatasetCapability.RISK_RULE_EVALUATION,
            MetricId.HIGH_RISK_RECORDS: DatasetCapability.RISK_RULE_EVALUATION,
        }
        metrics: list[MetricValue] = []
        for metric in calculated.metrics:
            metric = replace(metric, source_reference=reference)
            needed = required.get(metric.metric_id)
            if needed is not None and needed not in decision.eligibility.capabilities:
                metric = _unavailable(
                    metric,
                    "This capability is not selected in the active source decision.",
                    "Ask a data steward to review and activate the required capability.",
                )
            elif (
                metric.metric_id in (MetricId.TRANSACTION_VALUE, MetricId.AVERAGE_TRANSACTION_VALUE) and monetary_reason
            ):
                metric = _unavailable(
                    metric,
                    monetary_reason,
                    "Confirm complete, consistent currency and transaction-period semantics in mapping.",
                )
            if metric.metric_id is MetricId.DATA_QUALITY_SCORE:
                metric = replace(
                    metric,
                    label="Original validation quality score",
                    value=run.assessment.composite_score,
                    definition_version=run.assessment.definition_version,
                    quality_status=MetricQualityStatus.WARN
                    if active.eligibility.warning_issue_ordinals
                    else MetricQualityStatus.HEALTHY,
                )
            if metric.value is not None and not math.isfinite(float(metric.value)):
                raise SavedAnalysisError("analysis_numeric_range")
            metrics.append(metric)
        monthly: tuple[MonthlyObservation, ...] = ()
        trend_reason = monetary_reason
        excluded = 0
        if DatasetCapability.TRANSACTION_ANALYTICS not in decision.eligibility.capabilities:
            trend_reason = "Transaction analysis is not selected in the active source decision."
        if trend_reason is None:
            try:
                evidence = prepare_comparison(frame, group_column=None)
                monthly = tuple(
                    MonthlyObservation(
                        str(row.month),
                        None if pd.isna(row.transaction_value) else float(cast(Any, row.transaction_value)),
                        None if pd.isna(row.records) else int(cast(Any, row.records)),
                    )
                    for row in evidence.monthly.itertuples(index=False)
                )
                excluded = evidence.excluded_records
                if not monthly:
                    trend_reason = "No usable transaction dates and amounts are available for a monthly trend."
            except ValueError:
                trend_reason = "This source cannot provide a bounded monthly comparison with its confirmed fields."
        warnings = tuple(
            AnalysisWarning(
                ordinal,
                issue.code,
                issue.message,
                issue.recovery,
                ordinal in active.eligibility.acknowledged_warning_ordinals,
            )
            for ordinal, issue in enumerate(run.assessment.issues, start=1)
            if issue.severity is IssueSeverity.WARN and ordinal in active.eligibility.warning_issue_ordinals
        )
        self._sources.confirm(actor, scope, active, capability=capability, permission=permission)
        return SavedPortfolioSnapshot(
            SAVED_ANALYSIS_VERSION,
            generated,
            capability.value,
            AnalysisLineage(
                scope.organization_id,
                scope.workspace_id,
                scope.dataset_id,
                decision.activation_id,
                decision.revision,
                run.validation_run_id,
                run.dataset_version_id,
                run.mapping_version_id,
                run.artifact_sha256,
                run.schema_fingerprint,
                run.validation_policy_version,
                run.assessment.definition_version,
                active.eligibility.policy_version,
                tuple(item.value for item in decision.eligibility.capabilities),
                decision.activated_at,
                run.completed_at,
                active.eligibility.evaluated_at,
                calculated.dataset_reference,
            ),
            tuple(metrics),
            warnings,
            currency,
            monetary_semantics,
            monthly,
            trend_reason,
            excluded,
            COMPARISON_VERSION,
            (
                "Observed records and transaction values do not establish complete portfolio coverage or revenue.",
                "Missing calendar months remain unavailable; no zero values or annualized estimates are invented.",
                "Amounts retain the confirmed direction and period; no exchange conversion is performed.",
                "Warning acknowledgements retain the original findings and quality score.",
                "Downloads are generated on demand; this view does not yet save report history.",
            ),
        )


def _unavailable(metric: MetricValue, reason: str, recovery: str) -> MetricValue:
    return replace(
        metric,
        status=MetricStatus.UNAVAILABLE,
        value=None,
        numerator=None,
        denominator=None,
        quality_status=MetricQualityStatus.BLOCKED,
        unavailable_reason=reason,
        recovery=recovery,
    )


def _monetary_context(loaded: ActiveAnalysis) -> tuple[str | None, str | None, str]:
    amounts = tuple(field for field in loaded.mapping.fields if field.concept is GovernedConcept.TRANSACTION_AMOUNT)
    if len(amounts) != 1:
        return (
            None,
            "A confirmed transaction amount mapping is unavailable.",
            "No confirmed transaction amount semantics.",
        )
    amount = amounts[0]
    semantics = (
        f"Period: {amount.period.value}; direction: {amount.amount_direction.value}; "
        f"currency: {amount.currency_mode.value}."
    )
    if amount.period is not PeriodSemantics.TRANSACTION:
        return None, "The mapped amount period is not a transaction observation.", semantics
    currencies = loaded.dataframe.get("currency")
    if amount.currency_mode is CurrencyMode.FIXED:
        if currencies is not None:
            supplied = currencies.dropna().astype("string").str.strip().str.upper()
            if any(value and value != amount.currency_code for value in supplied):
                return None, "Mapped currency values conflict with the confirmed fixed currency.", semantics
        return amount.currency_code, None, semantics
    if amount.currency_mode is not CurrencyMode.COLUMN or currencies is None:
        return None, "A complete confirmed transaction currency source is unavailable.", semantics
    values = currencies.astype("string").str.strip().str.upper()
    if values.isna().any() or values.eq("").any():
        return None, "Transaction currency is missing for one or more records.", semantics
    distinct = values.unique().tolist()
    if len(distinct) != 1 or re.fullmatch(r"[A-Z]{3}", str(distinct[0])) is None:
        return None, "Transactions contain mixed or invalid currency codes.", semantics
    return str(distinct[0]), None, semantics
