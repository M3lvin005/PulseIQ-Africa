"""Interactive, evidence-linked calendar comparisons for the demonstration workspace."""

from __future__ import annotations

import hashlib

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from pulseiq.exports import safe_csv_bytes
from pulseiq.portfolio_metrics.comparison import (
    COMPARISON_VERSION,
    compare_months,
    comparison_records,
    prepare_comparison,
)
from pulseiq.privacy import DEMO_PRIVACY_POLICY
from pulseiq.ui import render_chart_data_table, render_evidence_inspector, render_semantic_table


def render_portfolio_explorer(dataframe: pd.DataFrame, *, currency: str, source_reference: str) -> None:
    st.header("Explore portfolio changes")
    st.caption(
        "Compare observed calendar-month transaction value, then inspect the records behind a contribution. "
        "This view inherits Segment, Region and Business type filters above."
    )
    group_options = [column for column in ("segment", "region", "business_type") if column in dataframe.columns]
    group = st.selectbox(
        "Compare contributions by",
        [*group_options, "All records"],
        format_func=lambda value: value.replace("_", " ").title(),
        key="comparison_group",
    )
    try:
        evidence = prepare_comparison(dataframe, group_column=None if group == "All records" else group)
    except ValueError as error:
        st.info(str(error))
        return
    if len(evidence.monthly) < 2:
        st.info("Period comparison needs observations across at least two calendar months.")
        return
    st.caption(
        f"Calendar boundaries: UTC. Excluded {evidence.excluded_records:,} records with unusable dates or amounts. "
        "Only observed values are compared; partial months and incomplete source coverage are not annualized."
    )
    token = hashlib.sha256(f"{source_reference}:{group}".encode()).hexdigest()[:16]
    months = evidence.monthly["month"].tolist()
    left, right = st.columns(2)
    current = left.selectbox("Comparison month", months, index=len(months) - 1, key=f"comparison_current_{token}")
    previous = right.selectbox("Baseline month", months, index=len(months) - 2, key=f"comparison_previous_{token}")
    try:
        changes = compare_months(evidence, current=current, previous=previous)
    except ValueError as error:
        st.info(str(error))
        return
    current_value = float(changes["current_value"].sum())
    previous_value = float(changes["previous_value"].sum())
    change = current_value - previous_value
    with st.container(key="comparison_metrics"):
        a, b, c = st.columns(3)
        a.metric(f"Observed value · {previous}", f"{currency} {previous_value:,.2f}")
        b.metric(f"Observed value · {current}", f"{currency} {current_value:,.2f}")
        c.metric("Observed change", f"{currency} {change:+,.2f}")
    st.caption("Change describes the observed amounts. An increase is not automatically a better business outcome.")

    chart_token = f"{token}_{previous}_{current}"
    drill_key = f"comparison_drill_{chart_token}"
    chart_key = f"comparison_drivers_{chart_token}"
    categories = changes["category"].tolist()

    def select_contribution() -> None:
        event = st.session_state.get(chart_key, {})
        points = event.get("selection", {}).get("points", [])
        if points:
            custom = points[-1].get("customdata", [])
            if custom and custom[0] in categories:
                st.session_state[drill_key] = custom[0]

    drivers, bridge, pattern = st.tabs(["Contribution drivers", "Value bridge", "Monthly pattern"])
    export_changes = changes.assign(
        baseline_month=previous,
        comparison_month=current,
        currency=currency,
        source_reference=source_reference,
        definition_version=COMPARISON_VERSION,
    )
    with drivers:
        st.caption("Select a bar to inspect its records below, or use the equivalent contribution selector.")
        fig = px.bar(
            changes.sort_values("change"),
            x="change",
            y="category",
            orientation="h",
            custom_data=["category"],
            title="Contributions to observed change",
            color_discrete_sequence=["#3154F5"],
        )
        fig.update_layout(
            xaxis_title=f"Change in transaction value ({currency})",
            yaxis_title=group.replace("_", " ").title(),
            height=min(900, max(320, len(changes) * 30)),
            showlegend=False,
        )
        st.plotly_chart(fig, width="stretch", key=chart_key, on_select=select_contribution, selection_mode="points")
        render_chart_data_table("Contributions to observed change", export_changes)
    with bridge:
        fig = go.Figure(
            go.Waterfall(
                orientation="v",
                measure=["absolute", *(["relative"] * len(changes)), "total"],
                x=[f"Baseline {previous}", *categories, f"Compared {current}"],
                y=[previous_value, *changes["change"].tolist(), 0],
                increasing={"marker": {"color": "#3154F5"}},
                decreasing={"marker": {"color": "#976000"}},
                totals={"marker": {"color": "#087A5B"}},
            )
        )
        fig.update_layout(
            title="From baseline to comparison month",
            yaxis_title=f"Transaction value ({currency})",
            showlegend=False,
            height=400,
        )
        st.plotly_chart(fig, width="stretch")
        st.caption(
            f"Baseline {currency} {previous_value:,.2f} plus category changes {currency} {change:+,.2f} "
            f"reconciles to {currency} {current_value:,.2f}. Colors indicate direction, not approval or risk."
        )
        render_chart_data_table("Value bridge contributions", export_changes)
    with pattern:
        grid = evidence.records.groupby(["category", "month"])["transaction_value"].sum().unstack("month")
        grid = grid.reindex(index=evidence.categories, columns=months)
        fig = go.Figure(
            go.Heatmap(
                x=months,
                y=list(evidence.categories),
                z=grid.to_numpy(dtype=float),
                colorscale="Blues",
                colorbar={"title": currency},
                hoverongaps=False,
                hovertemplate="Month: %{x}<br>Category: %{y}<br>Observed value: %{z:,.2f}<extra></extra>",
            )
        )
        fig.update_layout(
            title="Observed transaction value by month and category",
            xaxis_title="UTC calendar month",
            yaxis_title=group.replace("_", " ").title(),
            height=min(900, max(320, len(evidence.categories) * 30)),
        )
        st.plotly_chart(fig, width="stretch")
        st.caption(
            "Blank cells mean no usable observations, not zero activity. Use the selectors below for exact evidence."
        )
        heatmap_export = (
            grid.rename_axis(index="category", columns="month")
            .reset_index()
            .melt(id_vars="category", var_name="month", value_name="transaction_value")
            .assign(currency=currency, source_reference=source_reference, definition_version=COMPARISON_VERSION)
        )
        render_chart_data_table("Monthly category pattern", heatmap_export)

    selected = st.selectbox(
        "Inspect contribution",
        [None, *categories],
        format_func=lambda value: "All contributions" if value is None else value,
        key=drill_key,
    )
    period = st.radio(
        "Inspect period", ["Both months", current, previous], horizontal=True, key=f"comparison_period_{chart_token}"
    )
    scoped_months = (current, previous) if period == "Both months" else (period,)
    records = comparison_records(
        dataframe,
        evidence,
        months=scoped_months,
        category=selected,
    )
    st.caption(
        f"Comparison detail: {len(records):,} usable records · {selected or 'All contributions'} · {period}. "
        "Detail selection narrows the inspector and its export; comparison totals remain visible above."
    )
    with st.expander("Data table: Comparison supporting records"):
        st.caption(
            f"Showing the first {min(250, len(records)):,} of {len(records):,} matching records. Export includes all."
        )
        render_semantic_table("Comparison supporting records", records.head(250))
        st.download_button(
            "Download Comparison supporting records data",
            data=safe_csv_bytes(
                records.assign(
                    comparison_source_reference=source_reference,
                    comparison_definition_version=COMPARISON_VERSION,
                    comparison_baseline_month=previous,
                    comparison_month=current,
                    comparison_currency=currency,
                ),
                privacy_policy=DEMO_PRIVACY_POLICY,
            ),
            file_name="comparison_supporting_records.csv",
            mime="text/csv",
            key="comparison_supporting_export",
        )
    if not records.empty:
        render_evidence_inspector(
            "Comparison record",
            records,
            key=f"comparison_inspector_{chart_token}",
            id_column="transaction_id" if "transaction_id" in records else "customer_id",
            label_columns=("date", "segment", "region"),
            detail_columns=("date", "transaction_amount", "segment", "region", "business_type"),
        )
    with st.expander("Comparison definitions and provenance"):
        st.write(f"Source scope: {source_reference}")
        st.write(f"Definition: {COMPARISON_VERSION}; currency: {currency}; month boundaries: UTC.")
        st.write(
            "Totals include usable observations in each selected month. A category absent within an observed month "
            "has zero observed contribution. A month without observations cannot be compared. Source completeness, "
            "business-day exposure and causal explanations are not inferred."
        )
