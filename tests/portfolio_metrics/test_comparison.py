from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pulseiq.portfolio_metrics.comparison import compare_months, comparison_records, prepare_comparison


def source() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": ["2026-01-01", "2026-01-02", "2026-03-01", "2026-03-02", "bad", "2026-03-03"],
            "transaction_amount": [100, 20, 180, -10, 999, np.inf],
            "segment": ["A", "B", "A", "C", "A", "A"],
        },
        index=[7, 7, 3, 3, 1, 1],
    )


def test_bridge_reconciles_signed_values_and_category_entries_and_exits() -> None:
    data = source()
    original = data.copy(deep=True)
    evidence = prepare_comparison(data, group_column="segment")
    changes = compare_months(evidence, current="2026-03", previous="2026-01").set_index("category")
    assert evidence.excluded_records == 2
    assert changes.loc["A", "change"] == 80
    assert changes.loc["B", "change"] == -20
    assert changes.loc["C", "change"] == -10
    assert changes["previous_value"].sum() + changes["change"].sum() == changes["current_value"].sum() == 170
    pd.testing.assert_frame_equal(data, original)


def test_unobserved_month_is_a_gap_and_cannot_be_used_as_zero_baseline() -> None:
    evidence = prepare_comparison(source(), group_column="segment")
    gap = evidence.monthly.set_index("month").loc["2026-02"]
    assert pd.isna(gap["transaction_value"])
    assert pd.isna(gap["records"])
    with pytest.raises(ValueError, match="observations"):
        compare_months(evidence, current="2026-03", previous="2026-02")


def test_drilldown_uses_positions_even_with_duplicate_source_indices() -> None:
    data = source()
    evidence = prepare_comparison(data, group_column="segment")
    actual = comparison_records(data, evidence, months=("2026-01", "2026-03"), category="A")
    pd.testing.assert_frame_equal(actual, data.iloc[[0, 2]])
    assert comparison_records(data, evidence, months=("2026-03",), category="B").empty


def test_missing_categories_are_distinct_from_real_labels_and_zero_is_observed() -> None:
    data = pd.DataFrame(
        {
            "date": ["2026-01-01", "2026-02-01", "2026-02-02"],
            "transaction_amount": [0, 5, 8],
            "segment": [None, None, "Unspecified category"],
        }
    )
    evidence = prepare_comparison(data, group_column="segment")
    assert len(evidence.categories) == 2
    assert evidence.missing_category_label != "Unspecified category"
    assert evidence.monthly.iloc[0]["transaction_value"] == 0
    changes = compare_months(evidence, current="2026-02", previous="2026-01")
    assert changes["change"].sum() == 13


def test_month_boundary_is_explicitly_utc() -> None:
    data = pd.DataFrame({"date": ["2026-02-01T00:30:00+01:00", "2026-02-01T00:00:00Z"], "transaction_amount": [1, 2]})
    evidence = prepare_comparison(data, group_column=None)
    assert evidence.records["month"].tolist() == ["2026-01", "2026-02"]


def test_empty_and_unusable_evidence_have_no_invented_values() -> None:
    data = pd.DataFrame({"date": ["bad"], "transaction_amount": ["bad"]})
    evidence = prepare_comparison(data, group_column=None)
    assert evidence.records.empty and evidence.monthly.empty
    assert evidence.excluded_records == 1


def test_large_category_and_calendar_ranges_are_bounded() -> None:
    data = pd.DataFrame(
        {"date": ["2026-01-01"] * 41, "transaction_amount": [1] * 41, "segment": [str(index) for index in range(41)]}
    )
    with pytest.raises(ValueError, match="40 categories"):
        prepare_comparison(data, group_column="segment")
    data = pd.DataFrame({"date": ["2000-01-01", "2026-01-01"], "transaction_amount": [1, 1]})
    with pytest.raises(ValueError, match="120 calendar months"):
        prepare_comparison(data, group_column=None)


def test_same_month_is_not_a_comparison() -> None:
    evidence = prepare_comparison(source(), group_column=None)
    with pytest.raises(ValueError, match="different"):
        compare_months(evidence, current="2026-01", previous="2026-01")
