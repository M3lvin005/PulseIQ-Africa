"""Explicit, reproducible business definitions for de-identified tabular evidence.

These modules deliberately do not reinterpret a portfolio's transaction amount as
sales revenue, cash, or inventory. Users confirm each physical column's meaning.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import cast

import pandas as pd

from .exports import safe_csv_bytes
from .privacy import DEMO_PRIVACY_POLICY, assess_tabular_privacy

DEFINITION_VERSION = "business-observed-v1"


class BusinessModule(StrEnum):
    SALES = "sales"
    INVENTORY = "inventory"
    OPERATIONS = "operations"
    FINANCE = "finance"


@dataclass(frozen=True)
class BusinessDefinition:
    title: str
    required: tuple[str, ...]
    optional: tuple[str, ...]
    primary: str
    description: str
    grain: str


DEFINITIONS: Mapping[BusinessModule, BusinessDefinition] = MappingProxyType(
    {
        BusinessModule.SALES: BusinessDefinition(
            "Sales",
            ("date", "category", "revenue"),
            ("cost", "units"),
            "revenue",
            "Revenue is the supplied line revenue; cost is the corresponding line cost. "
            "Gross profit = revenue minus cost. Taxes, refunds and recognition follow your source definition.",
            "One sales line per row. Amounts must be nonnegative; net/refund ledgers need preparation first.",
        ),
        BusinessModule.INVENTORY: BusinessDefinition(
            "Inventory",
            ("date", "category", "item", "on_hand", "reorder_point"),
            ("location", "unit_cost"),
            "on_hand",
            "On-hand and reorder point are quantities in one confirmed unit. Reorder gap = max(reorder point "
            "minus on-hand, 0), calculated per item/location. Stock value = on-hand times unit cost.",
            "One item/location per snapshot date. Each day is a complete snapshot; only the latest selected "
            "snapshot is totaled. Duplicate item/location/date keys are rejected.",
        ),
        BusinessModule.OPERATIONS: BusinessDefinition(
            "Operations",
            ("date", "category", "planned", "completed"),
            ("duration_hours",),
            "completed",
            "Planned and completed are counts in one confirmed unit. Attainment = total completed / total "
            "planned times 100, not the mean of row percentages. Zero planned makes attainment unavailable.",
            "One additive work observation per row; planned/completed must describe the same population and unit.",
        ),
        BusinessModule.FINANCE: BusinessDefinition(
            "Finance",
            ("date", "category", "inflow", "outflow"),
            (),
            "net_flow",
            "Net flow = supplied inflow minus supplied outflow. This is observed movement, not a bank balance, "
            "profit, or a statutory financial statement; no opening balance is assumed.",
            "One cash movement line per row. Use separate nonnegative inflow/outflow columns.",
        ),
    }
)

FIELD_LABELS = {
    "date": "Date (YYYY-MM-DD)",
    "category": "Category / team / product group",
    "revenue": "Revenue",
    "cost": "Corresponding cost",
    "units": "Units sold",
    "item": "Item key",
    "on_hand": "On-hand quantity",
    "reorder_point": "Reorder point",
    "location": "Location key",
    "unit_cost": "Unit cost",
    "planned": "Planned units",
    "completed": "Completed units",
    "duration_hours": "Observed work hours",
    "inflow": "Cash inflow",
    "outflow": "Cash outflow",
}
_TEXT_FIELDS = frozenset({"category", "item", "location"})
_COUNT_FIELDS = frozenset({"units", "planned", "completed"})


@dataclass(frozen=True)
class BusinessEvidence:
    module: BusinessModule
    source_reference: str
    currency: str | None
    quantity_unit: str
    mappings: tuple[tuple[str, str], ...]
    records: pd.DataFrame


@dataclass(frozen=True)
class BusinessSnapshot:
    evidence: BusinessEvidence
    records: pd.DataFrame
    monthly: pd.DataFrame
    categories: pd.DataFrame
    metrics: Mapping[str, float | None]
    selected_months: tuple[str, ...]
    selected_categories: tuple[str, ...]


def prepare_business(
    dataframe: pd.DataFrame,
    *,
    module: BusinessModule,
    mappings: Mapping[str, str],
    currency: str | None = None,
    quantity_unit: str = "units",
) -> BusinessEvidence:
    """Fail before calculating if a confirmed field has unusable observations."""
    definition = DEFINITIONS[module]
    if dataframe.empty or len(dataframe) > 100_000 or len(dataframe.columns) > 200:
        raise ValueError("Use between 1 and 100,000 rows and no more than 200 columns.")
    if not dataframe.columns.is_unique or not all(isinstance(value, str) for value in dataframe.columns):
        raise ValueError("Source column names must be unique strings.")
    if assess_tabular_privacy(dataframe, policy=DEMO_PRIVACY_POLICY).restricted:
        raise ValueError("Remove personal identifiers and contact/account information before analyzing this source.")
    if not set(definition.required).issubset(mappings):
        raise ValueError("Map every required field before analyzing this module.")
    if set(mappings) - set((*definition.required, *definition.optional)):
        raise ValueError("A mapping uses a field outside this module's definition.")
    if len(set(mappings.values())) != len(mappings) or not set(mappings.values()).issubset(dataframe.columns):
        raise ValueError("Each mapped field must use a distinct existing source column.")
    if currency is not None and not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Confirm a three-letter currency code or leave currency unconfirmed.")
    if not quantity_unit.strip() or len(quantity_unit) > 40 or any(ord(char) < 32 for char in quantity_unit):
        raise ValueError("Confirm a short, non-empty quantity unit.")
    records = pd.DataFrame(index=range(len(dataframe)))
    records["source_row"] = range(2, len(dataframe) + 2)
    for field, column in mappings.items():
        values = dataframe[column].reset_index(drop=True)
        if field == "date":
            lexical = values.astype("string")
            if not lexical.str.fullmatch(r"\d{4}-\d{2}-\d{2}").fillna(False).all():
                raise ValueError("Dates must be complete ISO calendar dates (YYYY-MM-DD), without ambiguous formats.")
            converted = pd.to_datetime(lexical, format="%Y-%m-%d", errors="coerce")
            if converted.isna().any():
                raise ValueError("The mapped date field contains invalid calendar dates.")
            records[field] = converted
        elif field in _TEXT_FIELDS:
            text = values.astype("string").str.strip()
            if text.isna().any() or text.eq("").any() or text.str.len().gt(120).any():
                raise ValueError("Category/item/location values must be non-empty and no longer than 120 characters.")
            records[field] = text
        else:
            if values.map(lambda value: isinstance(value, bool)).any():
                raise ValueError("Mapped measures must contain finite, nonnegative numbers, not boolean flags.")
            numbers = pd.to_numeric(values, errors="coerce").astype(float)
            if numbers.isna().any() or not numbers.map(math.isfinite).all() or numbers.lt(0).any():
                raise ValueError("Mapped measures must contain finite, nonnegative numbers in every row.")
            if field in _COUNT_FIELDS and numbers.mod(1).ne(0).any():
                raise ValueError("Sales/operations count fields must contain whole units.")
            records[field] = numbers
    if records["category"].nunique() > 500:
        raise ValueError("Use at most 500 categories; map a business grouping rather than a unique record ID.")
    records["month"] = records["date"].dt.strftime("%Y-%m")
    if module is BusinessModule.INVENTORY:
        if "location" not in records:
            records["location"] = "Single location"
        if records.duplicated(["date", "item", "location"]).any():
            raise ValueError("Inventory contains duplicate item/location/date snapshot keys; reconcile them first.")
        records["reorder_gap"] = (records["reorder_point"] - records["on_hand"]).clip(lower=0)
        if "unit_cost" in records:
            records["stock_value"] = records["on_hand"] * records["unit_cost"]
    elif module is BusinessModule.SALES and "cost" in records:
        records["gross_profit"] = records["revenue"] - records["cost"]
    elif module is BusinessModule.FINANCE:
        records["net_flow"] = records["inflow"] - records["outflow"]
    numeric = records.select_dtypes(include="number")
    if not numeric.map(math.isfinite).all().all():
        raise ValueError("Derived measures exceed the supported numeric range; scale the source values.")
    digest = hashlib.sha256()
    digest.update(records.to_csv(index=False).encode("utf-8"))
    digest.update(repr((module.value, sorted(mappings.items()), currency, quantity_unit, DEFINITION_VERSION)).encode())
    return BusinessEvidence(
        module, digest.hexdigest(), currency, quantity_unit.strip(), tuple(sorted(mappings.items())), records
    )


def _measure_columns(records: pd.DataFrame) -> list[str]:
    return [
        column
        for column in records.select_dtypes(include="number").columns
        if column not in {"source_row", "unit_cost"}
    ]


def _aggregate(records: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    result = records.groupby(by, observed=True, sort=True)[_measure_columns(records)].sum(min_count=1).reset_index()
    if not result.select_dtypes(include="number").map(math.isfinite).all().all():
        raise ValueError("Aggregated measures exceed the supported numeric range; scale the source values.")
    return result


def business_snapshot(
    evidence: BusinessEvidence,
    *,
    months: tuple[str, ...] | None = None,
    categories: tuple[str, ...] | None = None,
) -> BusinessSnapshot:
    """Filter exact evidence; inventory quantities never sum across snapshot dates."""
    records = evidence.records.copy(deep=True)
    selected_months = tuple(sorted(records["month"].unique())) if months is None else months
    selected_categories = tuple(sorted(records["category"].unique())) if categories is None else categories
    records = records[records["month"].isin(selected_months)].copy()
    if evidence.module is BusinessModule.INVENTORY and not records.empty:
        latest_date = records["date"].max()
        latest_monthly_dates = records.groupby("month")["date"].transform("max")
        monthly_records = records[records["date"].eq(latest_monthly_dates)].copy()
        monthly_records = monthly_records[monthly_records["category"].isin(selected_categories)]
        records = records[records["date"].eq(latest_date) & records["category"].isin(selected_categories)].copy()
    else:
        records = records[records["category"].isin(selected_categories)].copy()
    if records.empty:
        raise ValueError("No observations match these filters. Widen the period or category selection.")
    if evidence.module is BusinessModule.INVENTORY:
        monthly = _aggregate(monthly_records, ["month"])
    else:
        monthly = _aggregate(records, ["month"])
    grouped = _aggregate(records, ["category"])
    measures = _measure_columns(records)
    metrics: dict[str, float | None] = {column: float(records[column].sum()) for column in measures}
    if any(value is not None and not math.isfinite(value) for value in metrics.values()):
        raise ValueError("Aggregated measures exceed the supported numeric range; scale the source values.")
    if evidence.module is BusinessModule.SALES:
        metrics.setdefault("gross_profit", None)
        metrics["gross_margin_pct"] = (
            100 * float(metrics["gross_profit"]) / float(metrics["revenue"])
            if metrics["gross_profit"] is not None and metrics["revenue"]
            else None
        )
    elif evidence.module is BusinessModule.OPERATIONS:
        metrics["attainment_pct"] = (
            100 * float(metrics["completed"] or 0) / float(metrics["planned"]) if metrics["planned"] else None
        )
    elif evidence.module is BusinessModule.INVENTORY:
        metrics["below_reorder_items"] = float(records["reorder_gap"].gt(0).sum())
        metrics.setdefault("stock_value", None)
    if any(value is not None and not math.isfinite(value) for value in metrics.values()):
        raise ValueError("Derived ratios exceed the supported numeric range; scale the source values.")
    calendar = pd.period_range(monthly["month"].min(), monthly["month"].max(), freq="M").astype(str)
    monthly = monthly.set_index("month").reindex(calendar).rename_axis("month").reset_index()
    return BusinessSnapshot(
        evidence, records, monthly, grouped, MappingProxyType(metrics), selected_months, selected_categories
    )


def compare_business_months(snapshot: BusinessSnapshot, *, baseline: str, comparison: str) -> pd.DataFrame:
    """Compare observed totals only; absent months remain unavailable."""
    if baseline == comparison:
        raise ValueError("Choose two different observed months.")
    primary = DEFINITIONS[snapshot.evidence.module].primary
    monthly = snapshot.monthly.set_index("month")
    if baseline not in monthly.index or comparison not in monthly.index:
        raise ValueError("Both months must be in the selected scope.")
    previous = float(cast(float, monthly.at[baseline, primary]))
    current = float(cast(float, monthly.at[comparison, primary]))
    if math.isnan(previous) or math.isnan(current):
        raise ValueError("A month without observations cannot be compared as zero activity.")
    return pd.DataFrame(
        [
            {
                "measure": primary,
                "baseline_month": baseline,
                "comparison_month": comparison,
                "baseline": float(previous),
                "comparison": float(current),
                "change": float(current - previous),
                "change_pct": float(100 * (current - previous) / abs(previous)) if previous != 0 else None,
            }
        ]
    )


def business_export(snapshot: BusinessSnapshot, *, kind: str = "evidence") -> bytes:
    tables = {"evidence": snapshot.records, "monthly": snapshot.monthly, "categories": snapshot.categories}
    if kind not in tables:
        raise ValueError("Choose evidence, monthly or categories for export.")
    frame = tables[kind].copy()
    frame["source_reference"] = snapshot.evidence.source_reference
    frame["definition_version"] = DEFINITION_VERSION
    frame["module"] = snapshot.evidence.module.value
    frame["currency"] = snapshot.evidence.currency or "Unconfirmed"
    frame["quantity_unit"] = snapshot.evidence.quantity_unit
    frame["selected_months"] = ",".join(snapshot.selected_months)
    frame["selected_categories"] = ",".join(snapshot.selected_categories)
    return safe_csv_bytes(frame, privacy_policy=DEMO_PRIVACY_POLICY)


def sample_business_data(module: BusinessModule) -> pd.DataFrame:
    """Return deterministic, de-identified sample observations for one business module."""

    if module is BusinessModule.SALES:
        return pd.DataFrame(
            [
                {"date": "2026-06-15", "category": "Retail", "revenue": 420000, "cost": 265000, "units": 140},
                {"date": "2026-06-20", "category": "Wholesale", "revenue": 610000, "cost": 430000, "units": 95},
                {"date": "2026-07-14", "category": "Retail", "revenue": 455000, "cost": 280000, "units": 152},
                {"date": "2026-07-22", "category": "Wholesale", "revenue": 640000, "cost": 445000, "units": 100},
                {"date": "2026-08-10", "category": "Retail", "revenue": 490000, "cost": 298000, "units": 165},
                {"date": "2026-08-19", "category": "Online", "revenue": 310000, "cost": 185000, "units": 110},
                {"date": "2026-09-12", "category": "Retail", "revenue": 360000, "cost": 235000, "units": 120},
                {"date": "2026-09-21", "category": "Wholesale", "revenue": 520000, "cost": 380000, "units": 82},
                {"date": "2026-10-15", "category": "Retail", "revenue": 410000, "cost": 252000, "units": 135},
                {"date": "2026-10-25", "category": "Online", "revenue": 345000, "cost": 202000, "units": 124},
            ]
        )
    if module is BusinessModule.INVENTORY:
        return pd.DataFrame(
            [
                {
                    "date": "2026-09-30",
                    "category": "Staples",
                    "item": "SKU-101",
                    "location": "Lagos-Hub",
                    "on_hand": 120,
                    "reorder_point": 80,
                    "unit_cost": 1800,
                },
                {
                    "date": "2026-09-30",
                    "category": "Beverages",
                    "item": "SKU-204",
                    "location": "Abuja-Hub",
                    "on_hand": 45,
                    "reorder_point": 60,
                    "unit_cost": 1200,
                },
                {
                    "date": "2026-10-31",
                    "category": "Staples",
                    "item": "SKU-101",
                    "location": "Lagos-Hub",
                    "on_hand": 95,
                    "reorder_point": 80,
                    "unit_cost": 1850,
                },
                {
                    "date": "2026-10-31",
                    "category": "Beverages",
                    "item": "SKU-204",
                    "location": "Abuja-Hub",
                    "on_hand": 30,
                    "reorder_point": 60,
                    "unit_cost": 1250,
                },
                {
                    "date": "2026-10-31",
                    "category": "Packaging",
                    "item": "SKU-309",
                    "location": "Kano-Hub",
                    "on_hand": 210,
                    "reorder_point": 150,
                    "unit_cost": 420,
                },
            ]
        )
    if module is BusinessModule.OPERATIONS:
        return pd.DataFrame(
            [
                {
                    "date": "2026-07-15",
                    "category": "Fulfillment",
                    "planned": 500,
                    "completed": 470,
                    "duration_hours": 160,
                },
                {"date": "2026-07-15", "category": "Support", "planned": 300, "completed": 285, "duration_hours": 110},
                {
                    "date": "2026-08-15",
                    "category": "Fulfillment",
                    "planned": 520,
                    "completed": 495,
                    "duration_hours": 168,
                },
                {"date": "2026-08-15", "category": "Support", "planned": 320, "completed": 290, "duration_hours": 120},
                {
                    "date": "2026-09-15",
                    "category": "Fulfillment",
                    "planned": 550,
                    "completed": 480,
                    "duration_hours": 175,
                },
                {"date": "2026-09-15", "category": "Support", "planned": 340, "completed": 325, "duration_hours": 124},
            ]
        )
    return pd.DataFrame(
        [
            {"date": "2026-07-10", "category": "Collections", "inflow": 950000, "outflow": 120000},
            {"date": "2026-07-24", "category": "Operations", "inflow": 180000, "outflow": 540000},
            {"date": "2026-08-12", "category": "Collections", "inflow": 1080000, "outflow": 140000},
            {"date": "2026-08-26", "category": "Operations", "inflow": 210000, "outflow": 610000},
            {"date": "2026-09-14", "category": "Collections", "inflow": 890000, "outflow": 150000},
            {"date": "2026-09-28", "category": "Operations", "inflow": 195000, "outflow": 660000},
        ]
    )


def business_report_html(snapshot: BusinessSnapshot) -> str:
    """Build a standalone, accessible HTML report for a business module snapshot."""

    from html import escape

    definition = DEFINITIONS[snapshot.evidence.module]
    metric_rows = "".join(
        f"<tr><th scope='row'>{escape(key.replace('_', ' ').title())}</th>"
        f"<td>{escape('Unavailable' if value is None else f'{value:,.2f}')}</td></tr>"
        for key, value in snapshot.metrics.items()
    )
    month_headers = "".join(f"<th scope='col'>{escape(str(col))}</th>" for col in snapshot.monthly.columns)

    def _fmt_cell(val: object) -> str:
        if pd.isna(val):  # type: ignore[call-overload]
            return "Unavailable"
        return str(round(val, 2) if isinstance(val, float) else val)

    month_rows = "".join(
        "<tr>" + "".join(f"<td>{escape(_fmt_cell(val))}</td>" for val in row) + "</tr>"
        for row in snapshot.monthly.itertuples(index=False, name=None)
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(definition.title)} report · PulseIQ Africa</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:56rem;margin:2rem auto;padding:0 1rem;color:#1b2b28}"
        "table{border-collapse:collapse;width:100%;margin:1rem 0}th,td{border:1px solid #d5e2de;padding:.5rem .7rem;"
        "text-align:left}thead th{background:#eaf5f1}</style></head><body><main>"
        f"<h1>PulseIQ {escape(definition.title)} Report</h1>"
        f"<p>{escape(definition.description)}</p>"
        f"<p><strong>Source:</strong> {escape(snapshot.evidence.source_reference)} · "
        f"<strong>Currency:</strong> {escape(snapshot.evidence.currency or 'Unconfirmed')} · "
        f"<strong>Unit:</strong> {escape(snapshot.evidence.quantity_unit)} · "
        f"<strong>Definition:</strong> {escape(DEFINITION_VERSION)}</p>"
        "<h2>Summary metrics</h2><table><tbody>"
        + metric_rows
        + "</tbody></table>"
        + f"<h2>Monthly observations</h2><table><thead><tr>{month_headers}</tr></thead>"
        + f"<tbody>{month_rows}</tbody></table>"
        + "</main></body></html>"
    )
