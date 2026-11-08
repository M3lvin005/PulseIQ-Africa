"""Observed calendar-month comparisons with reconciled category contributions."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

COMPARISON_VERSION = "portfolio.month-comparison/1.0.0"


@dataclass(frozen=True, slots=True)
class ComparisonEvidence:
    records: pd.DataFrame
    monthly: pd.DataFrame
    categories: tuple[str, ...]
    excluded_records: int
    missing_category_label: str


def prepare_comparison(dataframe: pd.DataFrame, *, group_column: str | None) -> ComparisonEvidence:
    """Preserve source positions and exclude unusable dates/amounts without imputation.

    Callers must separately establish confirmed currency and transaction readiness.
    Month boundaries are UTC; values are observed transaction amounts, not revenue.
    """
    if not {"date", "transaction_amount"}.issubset(dataframe.columns):
        raise ValueError("Comparison requires mapped dates and transaction amounts.")
    if group_column is not None and group_column not in {"segment", "region", "business_type"}:
        raise ValueError("Unsupported comparison grouping.")
    if group_column is not None and group_column not in dataframe.columns:
        raise ValueError("The comparison grouping is unavailable.")
    dates = pd.to_datetime(dataframe["date"], errors="coerce", utc=True, format="mixed")
    amounts = pd.to_numeric(dataframe["transaction_amount"], errors="coerce")
    valid = dates.notna() & amounts.notna() & np.isfinite(amounts)
    groups = (
        dataframe[group_column].astype("string") if group_column else pd.Series("All records", index=dataframe.index)
    )
    missing_label = "Unspecified category"
    names = set(groups.dropna().tolist())
    while missing_label in names:
        missing_label += " (missing)"
    records = (
        pd.DataFrame(
            {
                "source_position": np.arange(len(dataframe)),
                "month": dates.dt.strftime("%Y-%m").to_numpy(),
                "category": groups.fillna(missing_label).to_numpy(),
                "transaction_value": amounts.to_numpy(),
            }
        )
        .loc[valid.to_numpy()]
        .reset_index(drop=True)
    )
    categories = tuple(sorted(str(value) for value in records["category"].unique()))
    if len(categories) > 40:
        raise ValueError("Comparison supports at most 40 categories; narrow the portfolio scope first.")
    if records.empty:
        monthly = pd.DataFrame(columns=["month", "transaction_value", "records"])
    else:
        grouped_values = records.groupby(["category", "month"])["transaction_value"].sum()
        if not np.isfinite(grouped_values).all():
            raise ValueError("Observed category totals exceed the supported numeric range.")
        first = pd.Period(records["month"].min(), freq="M")
        last = pd.Period(records["month"].max(), freq="M")
        if last.ordinal - first.ordinal >= 120:
            raise ValueError("Comparison supports at most 120 calendar months; narrow the source period first.")
        months = pd.period_range(first, last, freq="M").astype(str)
        monthly = (
            records.groupby("month")
            .agg(transaction_value=("transaction_value", "sum"), records=("month", "size"))
            .reindex(months)
            .rename_axis("month")
            .reset_index()
        )
        if not np.isfinite(monthly["transaction_value"].dropna()).all():
            raise ValueError("Observed transaction totals exceed the supported numeric range.")
    return ComparisonEvidence(records, monthly, categories, int((~valid).sum()), missing_label)


def compare_months(evidence: ComparisonEvidence, *, current: str, previous: str) -> pd.DataFrame:
    """Reconcile category deltas to the two observed month totals.

    Within two observed months, absent categories contribute zero observed value.
    This does not assert that source extraction or either month is complete.
    """
    if current == previous:
        raise ValueError("Choose two different calendar months.")
    observed = set(evidence.records["month"].tolist())
    if current not in observed or previous not in observed:
        raise ValueError("Both comparison months require usable observations; missing months are unavailable.")
    scoped = evidence.records[evidence.records["month"].isin([current, previous])]
    categories = sorted(scoped["category"].unique())
    totals = scoped.groupby(["category", "month"])["transaction_value"].sum().unstack("month")
    result = pd.DataFrame({"category": categories})
    result["previous_value"] = totals.reindex(categories)[previous].fillna(0).to_numpy()
    result["current_value"] = totals.reindex(categories)[current].fillna(0).to_numpy()
    result["change"] = result["current_value"] - result["previous_value"]
    if not np.isfinite(result[["previous_value", "current_value", "change"]].to_numpy()).all():
        raise ValueError("Observed changes exceed the supported numeric range.")
    return result.sort_values("change", ascending=False, kind="stable").reset_index(drop=True)


def comparison_records(
    dataframe: pd.DataFrame, evidence: ComparisonEvidence, *, months: tuple[str, ...], category: str | None = None
) -> pd.DataFrame:
    """Return the exact usable source rows underlying the requested chart subset."""
    selected = evidence.records[evidence.records["month"].isin(months)]
    if category is not None:
        selected = selected[selected["category"] == category]
    return dataframe.iloc[selected["source_position"].astype(int).tolist()].copy()
