from io import BytesIO

import pandas as pd
import pytest

from pulseiq.business import (
    DEFINITIONS,
    BusinessModule,
    business_export,
    business_snapshot,
    compare_business_months,
    prepare_business,
)
from pulseiq.ingestion import ingest_csv


def evidence(module: BusinessModule, data: dict[str, list[object]]):
    frame = pd.DataFrame(data)
    return prepare_business(frame, module=module, mappings={column: column for column in frame.columns}, currency="NGN")


def test_sales_mapping_missing_cost_and_exact_filtered_export() -> None:
    frame = pd.DataFrame({"when": ["2026-01-01", "2026-03-01"], "product": ["A", "B"], "value": [100, 250]})
    original = frame.copy(deep=True)
    prepared = prepare_business(
        frame, module=BusinessModule.SALES, mappings={"date": "when", "category": "product", "revenue": "value"}
    )
    snapshot = business_snapshot(prepared)
    assert snapshot.metrics["revenue"] == 350
    assert snapshot.metrics["gross_profit"] is None
    assert snapshot.metrics["gross_margin_pct"] is None
    assert pd.isna(snapshot.monthly.loc[1, "revenue"])
    changes = compare_business_months(snapshot, baseline="2026-01", comparison="2026-03")
    assert changes.iloc[0]["change"] == 150
    with pytest.raises(ValueError, match="without observations"):
        compare_business_months(snapshot, baseline="2026-01", comparison="2026-02")
    filtered = business_snapshot(prepared, categories=("B",))
    exported = pd.read_csv(BytesIO(business_export(filtered)))
    assert exported["source_row"].tolist() == [3]
    assert exported["source_reference"].tolist() == [prepared.source_reference]
    assert exported["selected_categories"].tolist() == ["B"]
    pd.testing.assert_frame_equal(frame, original)


def test_sales_margin_and_negative_profit_are_not_clipped() -> None:
    prepared = evidence(
        BusinessModule.SALES,
        {"date": ["2026-01-01", "2026-01-02"], "category": ["A", "B"], "revenue": [100, 50], "cost": [120, 60]},
    )
    result = business_snapshot(prepared)
    assert result.metrics["gross_profit"] == -30
    assert result.metrics["gross_margin_pct"] == -20


def test_finance_never_invents_opening_balance() -> None:
    prepared = evidence(
        BusinessModule.FINANCE,
        {"date": ["2026-01-01", "2026-02-01"], "category": ["A", "B"], "inflow": [100, 0], "outflow": [40, 80]},
    )
    snapshot = business_snapshot(prepared)
    assert snapshot.metrics["net_flow"] == -20
    assert "balance" not in snapshot.metrics
    assert compare_business_months(snapshot, baseline="2026-01", comparison="2026-02").iloc[0]["change"] == -140


def test_operations_weighted_attainment_and_zero_plan() -> None:
    prepared = evidence(
        BusinessModule.OPERATIONS,
        {"date": ["2026-01-01", "2026-01-02"], "category": ["A", "B"], "planned": [100, 10], "completed": [50, 10]},
    )
    snapshot = business_snapshot(prepared)
    assert snapshot.metrics["attainment_pct"] == pytest.approx(60 / 110 * 100)
    zero = evidence(
        BusinessModule.OPERATIONS, {"date": ["2026-01-01"], "category": ["A"], "planned": [0], "completed": [2]}
    )
    assert business_snapshot(zero).metrics["attainment_pct"] is None


def test_inventory_uses_latest_complete_snapshot_and_no_unit_cost_sum() -> None:
    prepared = evidence(
        BusinessModule.INVENTORY,
        {
            "date": ["2026-01-01", "2026-01-31", "2026-02-28"],
            "category": ["A", "A", "A"],
            "item": ["sku-a", "sku-a", "sku-a"],
            "on_hand": [100, 5, 3],
            "reorder_point": [10, 10, 10],
            "unit_cost": [2, 2, 3],
        },
    )
    snapshot = business_snapshot(prepared)
    assert snapshot.metrics["on_hand"] == 3
    assert snapshot.metrics["stock_value"] == 9
    assert snapshot.metrics["reorder_gap"] == 7
    assert snapshot.monthly["on_hand"].tolist() == [5, 3]
    assert "unit_cost" not in snapshot.categories
    assert "unit_cost" in snapshot.records
    january = business_snapshot(prepared, months=("2026-01",))
    assert january.metrics["on_hand"] == 5


def test_inventory_category_filter_does_not_resurrect_older_balances() -> None:
    prepared = evidence(
        BusinessModule.INVENTORY,
        {
            "date": ["2026-01-01", "2026-01-31"],
            "category": ["Old", "Current"],
            "item": ["a", "b"],
            "on_hand": [100, 5],
            "reorder_point": [10, 10],
        },
    )
    with pytest.raises(ValueError, match="No observations"):
        business_snapshot(prepared, categories=("Old",))


def test_inventory_rejects_ambiguous_snapshot_keys() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        evidence(
            BusinessModule.INVENTORY,
            {
                "date": ["2026-01-01"] * 2,
                "category": ["A", "A"],
                "item": ["sku", "sku"],
                "on_hand": [3, 4],
                "reorder_point": [2, 2],
            },
        )


@pytest.mark.parametrize("bad", [None, "", "abc", "1,000", -1, float("nan"), float("inf"), True])
def test_bad_measures_fail_before_partial_totals(bad: object) -> None:
    with pytest.raises(ValueError, match="finite, nonnegative"):
        evidence(
            BusinessModule.SALES, {"date": ["2026-01-01", "2026-01-02"], "category": ["A", "B"], "revenue": [10, bad]}
        )


@pytest.mark.parametrize("bad", ["01/02/2026", "2026-02-30", "2026-01-01T00:00:00Z", None])
def test_bad_dates_fail_without_silent_exclusion(bad: object) -> None:
    with pytest.raises(ValueError, match="dates"):
        evidence(BusinessModule.SALES, {"date": [bad], "category": ["A"], "revenue": [10]})


def test_counts_require_whole_units_and_personal_data_rejected() -> None:
    with pytest.raises(ValueError, match="whole units"):
        evidence(
            BusinessModule.OPERATIONS, {"date": ["2026-01-01"], "category": ["A"], "planned": [1.5], "completed": [1]}
        )
    with pytest.raises(ValueError, match="personal identifiers"):
        evidence(BusinessModule.SALES, {"date": ["2026-01-01"], "category": ["person@example.com"], "revenue": [10]})


def test_source_definition_fingerprint_and_formula_safe_exports() -> None:
    frame = pd.DataFrame({"date": ["2026-01-01"], "category": ["=SUM(1+1)"], "revenue": [10]})
    mappings = {column: column for column in frame.columns}
    first = prepare_business(frame, module=BusinessModule.SALES, mappings=mappings, currency="NGN")
    same = prepare_business(frame.copy(), module=BusinessModule.SALES, mappings=mappings, currency="NGN")
    different = prepare_business(frame, module=BusinessModule.SALES, mappings=mappings, currency="USD")
    assert first.source_reference == same.source_reference != different.source_reference
    exported = business_export(business_snapshot(first)).decode("utf-8-sig")
    assert "'=SUM(1+1)" in exported
    # Spreadsheet escaping must never collapse distinct original observations
    # into the same provenance fingerprint.
    escaped_source = prepare_business(
        frame.assign(category="'=SUM(1+1)"), module=BusinessModule.SALES, mappings=mappings, currency="NGN"
    )
    assert escaped_source.source_reference != first.source_reference


def test_generic_bounded_upload_does_not_require_portfolio_fields() -> None:
    payload = b"date,category,inflow,outflow\n2026-01-01,Shop,100,20\n"
    uploaded = ingest_csv(payload, filename="cash.csv", preserve_lexical_values=True)
    snapshot = business_snapshot(
        prepare_business(
            uploaded.dataframe,
            module=BusinessModule.FINANCE,
            mappings={field: field for field in DEFINITIONS[BusinessModule.FINANCE].required},
        )
    )
    assert snapshot.metrics["net_flow"] == 80


def test_mapping_filters_and_export_fail_closed() -> None:
    frame = pd.DataFrame({"date": ["2026-01-01"], "category": ["A"], "revenue": [10]})
    with pytest.raises(ValueError, match="required"):
        prepare_business(frame, module=BusinessModule.SALES, mappings={})
    with pytest.raises(ValueError, match="distinct"):
        prepare_business(
            frame, module=BusinessModule.SALES, mappings={"date": "date", "category": "category", "revenue": "category"}
        )
    with pytest.raises(ValueError, match="currency"):
        prepare_business(
            frame, module=BusinessModule.SALES, mappings={field: field for field in frame}, currency="Naira"
        )
    prepared = prepare_business(frame, module=BusinessModule.SALES, mappings={field: field for field in frame})
    with pytest.raises(ValueError, match="No observations"):
        business_snapshot(prepared, months=())
    snapshot = business_snapshot(prepared)
    with pytest.raises(ValueError, match="different"):
        compare_business_months(snapshot, baseline="2026-01", comparison="2026-01")
    with pytest.raises(ValueError, match="selected scope"):
        compare_business_months(snapshot, baseline="2025-01", comparison="2026-01")
    with pytest.raises(ValueError, match="export"):
        business_export(snapshot, kind="arbitrary")
